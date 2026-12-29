//! 個人聯想詞：從使用者打過的字學「這個字後面常接什麼」。
//!
//! 打過「今天好」後，下次打「今」就提示「天好」「天」。只學輸入法自己送出的
//! 中文字：每個字記下後面接的 1 個字和 2 個字。連續打的一串字（run）遇到標點、
//! 空白、Enter、方向鍵、切換視窗或停頓太久就結束；Backspace 刪掉 run 最後一個字。
//! 為了讓 Backspace 刪掉的錯字不被學進去，學習晚一個字：字 j 進來時才學以字
//! j-1 結尾的組合，run 結束時再學最後一段。
//!
//! 大易、酷倉共用一份資料，存在 %APPDATA%\PIME\cinbase\learned.json，只在本機。

use crate::env;
use serde_json::{json, Map, Value};
use std::cell::RefCell;
use std::collections::HashMap;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::rc::Rc;

/// 一個字最多記幾個下文
const MAX_PER_LEAD: usize = 12;
/// 最多記幾個字的下文；超過時淘汰最久沒用到的字
const MAX_LEADS: usize = 30_000;
/// 兩個字之間停頓超過這麼久，就當成不同的一串
pub const RUN_IDLE_SECONDS: f64 = 15.0;
/// 一串最多記幾個字（只用到最後三個）
const MAX_RUN: usize = 8;
/// 存檔間隔（Deactivate、清除時強制存）
const SAVE_INTERVAL_SECONDS: f64 = 5.0;
const FILE_VERSION: i64 = 1;

#[derive(Debug, Clone, PartialEq)]
pub struct Continuation {
    pub text: String,
    pub count: u32,
    pub last: f64,
}

#[derive(Debug, Default)]
pub struct Learned {
    entries: HashMap<String, Vec<Continuation>>,
    path: Option<PathBuf>,
    loaded: bool,
    dirty: bool,
    last_save: f64,
    /// the file could not be read: it is read again, and merged, before it is written
    unread: bool,
    last_read: f64,
    /// the restore stamp when the file was read (restore_stamp.rs)
    restored: Option<std::time::SystemTime>,
}

/// 中文字（含擴充區、相容字）才學；標點、全形符號、英數都是一串的分界。
pub fn is_han(c: char) -> bool {
    matches!(c as u32,
        0x3400..=0x4DBF | 0x4E00..=0x9FFF | 0xF900..=0xFAFF |
        0x20000..=0x2A6DF | 0x2A700..=0x2EBEF | 0x2F800..=0x2FA1F |
        0x30000..=0x323AF | 0x3007)
}

impl Learned {
    pub fn with_path(path: PathBuf) -> Learned {
        Learned {
            path: Some(path),
            ..Learned::default()
        }
    }

    /// 測試用：不讀寫檔案
    pub fn in_memory() -> Learned {
        Learned {
            loaded: true,
            ..Learned::default()
        }
    }

    pub fn path(&self) -> Option<&Path> {
        self.path.as_deref()
    }

    fn ensure_loaded(&mut self) {
        let restored = self.restore_stamp();
        if self.loaded {
            if self.unread {
                // nothing of the file is in memory yet
                if !env::within(self.last_read, env::REREAD_INTERVAL_SECONDS) {
                    self.read_again();
                }
                return;
            }
            // Err: the folder is unavailable, nothing was restored
            if restored.is_err() || restored.is_ok_and(|s| s == self.restored) {
                return;
            }
            // a backup was restored: what is in memory is the replaced data
            self.entries.clear();
            self.dirty = false;
        }
        self.loaded = true;
        self.restored = self.restore_stamp().unwrap_or(None);
        self.last_read = env::time();
        match self.read_file() {
            Some(entries) => self.entries = entries,
            None => self.unread = true,
        }
    }

    fn restore_stamp(&self) -> std::io::Result<Option<std::time::SystemTime>> {
        match self.path.as_deref().and_then(Path::parent) {
            Some(dir) => crate::restore_stamp::current(dir),
            None => Ok(None),
        }
    }

    /// 之前讀不到的檔案再讀一次，合併進來；還是讀不到就回傳 false
    fn read_again(&mut self) -> bool {
        self.last_read = env::time();
        let restored = self.restore_stamp().unwrap_or(None);
        let Some(from_file) = self.read_file() else {
            return false;
        };
        self.merge(from_file);
        self.restored = restored;
        self.unread = false;
        true
    }

    /// 檔案裡的聯想詞；None＝現在讀不到（被別的程式鎖住、資料夾連不上）
    fn read_file(&self) -> Option<HashMap<String, Vec<Continuation>>> {
        let Some(path) = &self.path else {
            return Some(HashMap::new());
        };
        let Some(bytes) = env::read_user_file(path).ok()? else {
            return Some(HashMap::new());
        };
        match serde_json::from_slice::<Value>(&bytes) {
            Ok(v) => Some(parse_entries(&v)),
            Err(_) => {
                // 留一份讀不懂的檔案，不讓下次存檔蓋掉；留不了就先不要蓋
                if !bytes.is_empty() {
                    let mut backup = path.clone().into_os_string();
                    backup.push(".broken");
                    std::fs::copy(path, PathBuf::from(backup)).ok()?;
                }
                Some(HashMap::new())
            }
        }
    }

    /// 把檔案裡的加進這段時間學到的
    fn merge(&mut self, from_file: HashMap<String, Vec<Continuation>>) {
        for (lead, conts) in from_file {
            let list = self.entries.entry(lead).or_default();
            for c in conts {
                match list.iter_mut().find(|m| m.text == c.text) {
                    Some(m) => {
                        m.count = m.count.saturating_add(c.count);
                        m.last = m.last.max(c.last);
                    }
                    None => list.push(c),
                }
            }
            sort_list(list);
            list.truncate(MAX_PER_LEAD);
        }
        if self.entries.len() > MAX_LEADS {
            self.evict();
        }
    }

    /// lead 後面接了 text
    pub fn add(&mut self, lead: &str, text: &str) {
        if lead.is_empty() || text.is_empty() {
            return;
        }
        self.ensure_loaded();
        let now = env::time();
        let list = self.entries.entry(lead.to_string()).or_default();
        match list.iter_mut().find(|c| c.text == text) {
            Some(c) => {
                c.count = c.count.saturating_add(1);
                c.last = now;
            }
            None => list.push(Continuation {
                text: text.to_string(),
                count: 1,
                last: now,
            }),
        }
        sort_list(list);
        list.truncate(MAX_PER_LEAD);
        self.dirty = true;
        if self.entries.len() > MAX_LEADS {
            self.evict();
        }
    }

    fn evict(&mut self) {
        let mut leads: Vec<(f64, String)> = self
            .entries
            .iter()
            .map(|(k, v)| (v.iter().map(|c| c.last).fold(0.0, f64::max), k.clone()))
            .collect();
        leads.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
        let excess = self.entries.len() - MAX_LEADS * 9 / 10;
        for (_, k) in leads.into_iter().take(excess) {
            self.entries.remove(&k);
        }
    }

    /// lead 的下文，常用、近期的在前；次數和時間一樣時長的在前
    pub fn suggestions(&mut self, lead: &str, limit: usize) -> Vec<String> {
        self.ensure_loaded();
        match self.entries.get(lead) {
            Some(list) => list.iter().take(limit).map(|c| c.text.clone()).collect(),
            None => Vec::new(),
        }
    }

    pub fn is_empty(&mut self) -> bool {
        self.ensure_loaded();
        self.entries.is_empty()
    }

    /// 學到的聯想詞總數
    pub fn count(&mut self) -> usize {
        self.ensure_loaded();
        self.entries.values().map(Vec::len).sum()
    }

    /// 清除：檔案改名成 .bak（還救得回來），記憶體清空
    pub fn clear(&mut self) {
        self.ensure_loaded();
        self.entries.clear();
        self.dirty = false;
        self.unread = false;
        if let Some(path) = &self.path {
            if path.exists() {
                let mut backup = path.clone().into_os_string();
                backup.push(".bak");
                let backup = PathBuf::from(backup);
                let _ = std::fs::remove_file(&backup);
                let _ = std::fs::rename(path, &backup);
            }
        }
    }

    /// 寫回檔案（暫存檔再改名）；不強制時至少隔 SAVE_INTERVAL_SECONDS
    pub fn save(&mut self, force: bool) {
        if !self.dirty {
            return;
        }
        self.ensure_loaded(); // drops the changes when a backup was restored meanwhile
        if !self.dirty {
            return;
        }
        let now = env::time();
        if !force && env::within(self.last_save, SAVE_INTERVAL_SECONDS) {
            return;
        }
        if self.unread {
            if !force && env::within(self.last_read, env::REREAD_INTERVAL_SECONDS) {
                return;
            }
            if !self.read_again() {
                return;
            }
        }
        let Some(path) = self.path.clone() else {
            self.dirty = false;
            return;
        };
        if let Some(dir) = path.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let payload = serialize(&self.entries);
        let mut tempname = path.clone().into_os_string();
        tempname.push(".tmp");
        let tempname = PathBuf::from(tempname);
        let written = (|| -> std::io::Result<()> {
            let mut f = std::fs::File::create(&tempname)?;
            f.write_all(payload.as_bytes())?;
            f.flush()?;
            drop(f);
            std::fs::rename(&tempname, &path)
        })();
        if written.is_ok() {
            self.dirty = false;
            self.last_save = now;
        }
    }
}

fn sort_list(list: &mut [Continuation]) {
    list.sort_by(|a, b| {
        b.count
            .cmp(&a.count)
            .then(
                b.last
                    .partial_cmp(&a.last)
                    .unwrap_or(std::cmp::Ordering::Equal),
            )
            .then(b.text.chars().count().cmp(&a.text.chars().count()))
            .then(a.text.cmp(&b.text))
    });
}

fn parse_entries(v: &Value) -> HashMap<String, Vec<Continuation>> {
    let mut out = HashMap::new();
    let Some(entries) = v.get("entries").and_then(|e| e.as_object()) else {
        return out;
    };
    for (lead, list) in entries {
        let Some(list) = list.as_array() else {
            continue;
        };
        let mut conts: Vec<Continuation> = list
            .iter()
            .filter_map(|item| {
                let item = item.as_array()?;
                let text = item.first()?.as_str()?.to_string();
                let count = item.get(1)?.as_u64()?.min(u32::MAX as u64) as u32;
                let last = item.get(2)?.as_f64()?;
                if text.is_empty() || count == 0 {
                    return None;
                }
                Some(Continuation { text, count, last })
            })
            .collect();
        if conts.is_empty() || lead.is_empty() {
            continue;
        }
        sort_list(&mut conts);
        conts.truncate(MAX_PER_LEAD);
        out.insert(lead.clone(), conts);
    }
    out
}

fn serialize(entries: &HashMap<String, Vec<Continuation>>) -> String {
    let mut keys: Vec<&String> = entries.keys().collect();
    keys.sort();
    let mut map = Map::new();
    for k in keys {
        let list: Vec<Value> = entries[k]
            .iter()
            .map(|c| json!([c.text, c.count, c.last]))
            .collect();
        map.insert(k.clone(), Value::Array(list));
    }
    serde_json::to_string(&json!({"version": FILE_VERSION, "entries": map})).unwrap_or_default()
}

/// 一個輸入框裡正在打的那一串字
#[derive(Debug, Default, Clone)]
pub struct Run {
    chars: Vec<char>,
    /// chars[..learned_end] 結尾的組合已經學過
    learned_end: usize,
    last_time: f64,
}

impl Run {
    /// 以 chars[k] 結尾的組合：前一個字 → 這個字，前兩個字的第一個 → 後兩個字
    fn learn_ending_at(&self, k: usize, learned: &mut Learned) {
        if k >= 1 {
            learned.add(&self.chars[k - 1].to_string(), &self.chars[k].to_string());
        }
        if k >= 2 {
            let two: String = self.chars[k - 1..=k].iter().collect();
            learned.add(&self.chars[k - 2].to_string(), &two);
        }
    }

    /// 輸入法送出了 text：中文字接到這一串，其他字元（標點、空白…）結束這一串
    pub fn feed(&mut self, text: &str, learned: &mut Learned) {
        let now = env::time();
        if !self.chars.is_empty() && now - self.last_time > RUN_IDLE_SECONDS {
            self.finish(learned);
        }
        for c in text.chars() {
            if is_han(c) {
                self.chars.push(c);
                // 學以倒數第二個字結尾的組合（最後一個字可能還會被 Backspace 刪掉）
                let n = self.chars.len();
                if n >= 2 && n - 2 >= self.learned_end {
                    self.learn_ending_at(n - 2, learned);
                    self.learned_end = n - 1;
                }
                if n > MAX_RUN {
                    let d = n - MAX_RUN;
                    self.chars.drain(..d);
                    self.learned_end = self.learned_end.saturating_sub(d);
                }
            } else {
                self.finish(learned);
            }
        }
        self.last_time = now;
    }

    /// 這一串結束：學還沒學的最後一段
    pub fn finish(&mut self, learned: &mut Learned) {
        for k in self.learned_end..self.chars.len() {
            self.learn_ending_at(k, learned);
        }
        self.chars.clear();
        self.learned_end = 0;
    }

    /// Backspace：刪掉的字不學
    pub fn backspace(&mut self) {
        self.chars.pop();
        self.learned_end = self.learned_end.min(self.chars.len());
    }

    /// 這一串最後一個字
    pub fn last_char(&self) -> Option<char> {
        self.chars.last().copied()
    }

    pub fn is_empty(&self) -> bool {
        self.chars.is_empty()
    }
}

thread_local! {
    static SHARED: RefCell<Option<Rc<RefCell<Learned>>>> = const { RefCell::new(None) };
}

/// 這個後端行程裡共用的一份（大易、酷倉的每個用戶端都用它）
pub fn shared() -> Rc<RefCell<Learned>> {
    SHARED.with(|s| {
        s.borrow_mut()
            .get_or_insert_with(|| {
                let path = crate::paths::config_dir("cinbase").join("learned.json");
                Rc::new(RefCell::new(Learned::with_path(path)))
            })
            .clone()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn typed(learned: &mut Learned, run: &mut Run, pieces: &[&str]) {
        for p in pieces {
            run.feed(p, learned);
        }
    }

    #[test]
    fn a_name_typed_once_is_suggested() {
        let mut l = Learned::in_memory();
        let mut r = Run::default();
        typed(&mut l, &mut r, &["今", "天", "好"]);
        r.finish(&mut l);
        assert_eq!(l.suggestions("今", 6), vec!["天好", "天"]);
        assert_eq!(l.suggestions("天", 6), vec!["好"]);
        assert!(l.suggestions("好", 6).is_empty());
    }

    #[test]
    fn multi_character_commits_and_punctuation_end_the_run() {
        let mut l = Learned::in_memory();
        let mut r = Run::default();
        typed(&mut l, &mut r, &["今天好", "，", "你好"]);
        r.finish(&mut l);
        assert_eq!(l.suggestions("今", 6), vec!["天好", "天"]);
        // 「好」和「你」之間有逗號：不相接
        assert!(l.suggestions("好", 6).is_empty());
        assert_eq!(l.suggestions("你", 6), vec!["好"]);
    }

    #[test]
    fn backspaced_characters_are_not_learned() {
        let mut l = Learned::in_memory();
        let mut r = Run::default();
        typed(&mut l, &mut r, &["今", "天", "太"]);
        r.backspace();
        typed(&mut l, &mut r, &["好"]);
        r.finish(&mut l);
        assert_eq!(l.suggestions("天", 6), vec!["好"]);
        assert_eq!(l.suggestions("今", 6), vec!["天好", "天"]);
    }

    #[test]
    fn more_frequent_continuations_come_first() {
        let mut l = Learned::in_memory();
        let mut r = Run::default();
        typed(&mut l, &mut r, &["來", "檢"]);
        r.finish(&mut l);
        for _ in 0..2 {
            typed(&mut l, &mut r, &["來", "了"]);
            r.finish(&mut l);
        }
        assert_eq!(l.suggestions("來", 6), vec!["了", "檢"]);
    }

    #[test]
    fn a_long_pause_ends_the_run() {
        env::set_test_mode(true);
        let mut l = Learned::in_memory();
        let mut r = Run::default();
        typed(&mut l, &mut r, &["今"]);
        env::advance_clock(RUN_IDLE_SECONDS + 1.0);
        typed(&mut l, &mut r, &["好"]);
        r.finish(&mut l);
        assert!(l.suggestions("今", 6).is_empty());
    }

    #[test]
    fn saved_and_loaded() {
        let dir = std::env::temp_dir().join(format!("wime-learned-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let path = dir.join("learned.json");
        {
            let mut l = Learned::with_path(path.clone());
            let mut r = Run::default();
            typed(&mut l, &mut r, &["今天好"]);
            r.finish(&mut l);
            l.save(true);
        }
        let mut l = Learned::with_path(path.clone());
        assert_eq!(l.suggestions("今", 6), vec!["天好", "天"]);
        l.clear();
        assert!(l.suggestions("今", 6).is_empty());
        assert!(!path.exists());
        assert!(dir.join("learned.json.bak").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_restored_file_is_read_again_and_not_written_over() {
        let pime =
            std::env::temp_dir().join(format!("wime-learned-restore-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pime);
        let path = pime.join("cinbase").join("learned.json");
        let mut l = Learned::with_path(path.clone());
        l.add("今", "天");
        l.save(true);
        l.add("今", "晚"); // not saved yet
        let restored = r#"{"version":1,"entries":{"你":[["好",3,1.0]]}}"#;
        std::fs::write(&path, restored).unwrap();
        crate::restore_stamp::touch(&pime).unwrap();
        l.save(true);
        assert_eq!(std::fs::read_to_string(&path).unwrap(), restored);
        assert_eq!(l.suggestions("你", 5), vec!["好"]);
        assert!(l.suggestions("今", 5).is_empty());
        // and learning goes on from there, also after a second restore
        l.add("你", "們");
        crate::restore_stamp::touch(&pime).unwrap();
        assert_eq!(l.suggestions("你", 5), vec!["好"]);
        l.add("你", "們");
        l.save(true);
        let mut again = Learned::with_path(path);
        assert_eq!(again.suggestions("你", 5), vec!["好", "們"]);
        let _ = std::fs::remove_dir_all(&pime);
    }

    #[test]
    fn a_broken_file_is_kept_aside() {
        let dir = std::env::temp_dir().join(format!("wime-learned-broken-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("learned.json");
        std::fs::write(&path, "{not json").unwrap();
        let mut l = Learned::with_path(path.clone());
        assert!(l.suggestions("今", 6).is_empty());
        assert!(dir.join("learned.json.broken").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn only_han_characters_are_learned() {
        assert!(is_han('今'));
        assert!(is_han('〇'));
        assert!(!is_han('，'));
        assert!(!is_han('a'));
        assert!(!is_han('ㄅ'));
    }

    /// 讀不到檔案時不能蓋掉它：讀得到了再合併
    #[test]
    fn a_locked_file_is_merged_later_not_overwritten() {
        use std::os::windows::fs::OpenOptionsExt;
        let dir = std::env::temp_dir().join(format!("wime-learned-locked-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("learned.json");
        let mut l = Learned::with_path(path.clone());
        l.add("今", "天");
        l.save(true);
        let lock = std::fs::OpenOptions::new()
            .read(true)
            .share_mode(0)
            .open(&path)
            .unwrap();
        let mut l = Learned::with_path(path.clone());
        l.add("今", "日");
        l.add("今", "天");
        l.save(true);
        drop(lock);
        l.save(true);
        let mut again = Learned::with_path(path.clone());
        assert_eq!(again.suggestions("今", 6), vec!["天", "日"]);
        assert_eq!(again.count(), 2);

        // 不是 UTF-8：留一份再重新開始
        std::fs::write(&path, b"\xff\xfe{").unwrap();
        let mut l = Learned::with_path(path.clone());
        l.add("好", "的");
        l.save(true);
        assert_eq!(
            std::fs::read(dir.join("learned.json.broken")).unwrap(),
            b"\xff\xfe{"
        );
        assert_eq!(Learned::with_path(path).count(), 1);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
