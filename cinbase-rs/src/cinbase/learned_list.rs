//! 個人聯想詞的清單（只有 Rust 後端有；資料與學習見 crate::learned）。
//!
//! 大易、酷倉送出一個中文字後，如果學過這個字後面接什麼，候選窗就列出來：
//! - 大易：空白選第 1 個，' [ ] - \ 選第 2～6 個（和平常選字一樣）
//! - 酷倉：Shift+1～0（數字本身照常打出數字）
//!
//! 其他鍵（字根、Enter、方向鍵、Backspace、Esc…）一律先關掉清單，再照平常處理，
//! 所以清單不會吃掉任何鍵；選了之後接著提示選到的字後面常接的字。
//!
//! 在 WIME_TEST_MODE 下預設不開（Python 參考後端沒有這個功能，差異測試要一致），
//! 設 WIME_TEST_LEARNED_PHRASE=1 才開。

use super::selkeys::DAYI_DISPLAY_SELKEYS;
use super::{CbTs, CHINESE_MODE, ID_CLEAR_LEARNED};
use crate::env;
use crate::keycodes::*;
use crate::learned::{self, is_han};
use crate::textservice::KeyEvent;
use serde_json::{json, Value};

/// 只有修飾鍵：不關清單、不結束這一串
pub fn is_modifier(key_code: u32) -> bool {
    matches!(
        key_code,
        VK_SHIFT
            | VK_CONTROL
            | VK_MENU
            | VK_LSHIFT
            | VK_RSHIFT
            | VK_LCONTROL
            | VK_RCONTROL
            | VK_LMENU
            | VK_RMENU
            | VK_LWIN
            | VK_RWIN
            | VK_CAPITAL
    )
}

/// 這個輸入法要不要學（大易、酷倉）；設定 learnedPhrase，測試模式另外要環境變數
pub fn learned_phrase_enabled(ime_dir_name: &str, configured: bool) -> bool {
    if !configured || !matches!(ime_dir_name, "chedayi" | "checj") {
        return false;
    }
    rust_only_behavior()
}

/// Python 參考後端沒有的行為（個人聯想詞、聯想清單關閉時先結束空組字、新酷音詞庫
/// 警告延到按鍵時才顯示）：差異測試
/// （WIME_TEST_MODE）預設關掉以便和 Python 比對，設 WIME_TEST_LEARNED_PHRASE=1 才開
pub fn rust_only_behavior() -> bool {
    !env::test_mode() || std::env::var("WIME_TEST_LEARNED_PHRASE").as_deref() == Ok("1")
}

impl CbTs {
    /// Windows Terminal 和市集應用程式（is_metro_app）的字根提示和送字放在同一個回覆，不等
    /// 放開按鍵。回覆裡還有剛才的候選清單和 showCandidates:false，但 DLL 要開著候選窗才能
    /// 顯示提示，會把清單一起留下：提示上面是舊標題，提示收起後舊清單又出現。所以清單已經
    /// 收起時，回覆不帶舊清單；沒有在組字時標題也清掉（「查無此字」的標題是正在打的字根）。
    pub fn drop_hidden_list_behind_message(&mut self) {
        let reply = &mut self.ts.current_reply;
        if !rust_only_behavior()
            || !reply.contains_key("showMessage")
            || reply.get("showCandidates") != Some(&json!(false))
        {
            return;
        }
        reply.insert("candidateList".into(), json!([]));
        reply.insert("candidatePageInfo".into(), json!(""));
        if reply.contains_key("commitString") || self.composition_char.is_empty() {
            reply.insert("candidateHeader".into(), json!(""));
        }
    }

    pub fn learned_list_open(&self) -> bool {
        !self.learned_list.is_empty()
    }

    /// 關掉聯想清單（在這次回覆裡收起候選窗）
    pub fn close_learned_list(&mut self) {
        if self.learned_list.is_empty() {
            return;
        }
        self.learned_list.clear();
        self.ts.set_candidate_list(Vec::new());
        self.ts.set_show_candidates(false);
    }

    /// 內建聯想詞清單開著時（設定「輸出字串後顯示聯想字詞」），個人聯想詞排在前面
    pub fn with_learned_suggestions(&self, last_commit: &str, builtin: Vec<String>) -> Vec<String> {
        if !self.learned_phrase {
            return builtin;
        }
        let Some(last) = last_commit.chars().last().filter(|c| is_han(*c)) else {
            return builtin;
        };
        let mut out = learned::shared()
            .borrow_mut()
            .suggestions(&last.to_string(), 10);
        for p in builtin {
            if !out.contains(&p) {
                out.push(p);
            }
        }
        out
    }

    /// 自動送字後緊接的空白鍵（照平常被忽略，不算選字）
    pub fn is_grace_space(&self, ev: &KeyEvent) -> bool {
        ev.key_code == VK_SPACE
            && self.skip_space_deadline != 0.0
            && env::monotonic() <= self.skip_space_deadline
    }

    /// 這個鍵選聯想清單的第幾個；不是選字鍵時 None
    pub fn learned_pick_index(&self, ev: &KeyEvent) -> Option<usize> {
        if !self.learned_list_open()
            || self.is_grace_space(ev)
            || ev.is_key_down(VK_CONTROL)
            || ev.is_key_down(VK_MENU)
        {
            return None;
        }
        let shift = ev.is_key_down(VK_SHIFT);
        let index = if self.ime_dir_name == "chedayi" {
            if shift {
                return None;
            }
            if ev.key_code == VK_SPACE {
                0
            } else {
                let c = char::from_u32(ev.char_code)?;
                DAYI_DISPLAY_SELKEYS.chars().position(|k| k == c)? + 1
            }
        } else {
            if !shift {
                return None;
            }
            match ev.key_code {
                0x31..=0x39 => (ev.key_code - 0x31) as usize,
                0x30 => 9,
                _ => return None,
            }
        };
        (index < self.learned_list.len()).then_some(index)
    }

    /// 選了聯想清單的第 index 個：送出
    pub fn pick_learned(&mut self, index: usize) {
        let Some(text) = self.learned_list.get(index).cloned() else {
            return;
        };
        // 先收起；learn_after_request 有下一組聯想時再打開
        self.close_learned_list();
        self.ts.set_commit_string(&text);
        self.last_commit_string = text;
    }

    /// 每個請求處理完：學這次送出的字；按鍵沒被輸入法處理時結束這一串
    /// （Backspace 刪掉最後一個字）；open 時在送出中文字後備好聯想清單，
    /// 放開按鍵時（open_learned_pending）才顯示。
    pub fn learn_after_request(&mut self, passed_key: Option<&KeyEvent>, open: bool) {
        if !self.learned_phrase {
            return;
        }
        let shared = learned::shared();
        let mut store = shared.borrow_mut();
        let commit = match self.ts.current_reply.get("commitString") {
            Some(Value::String(s)) if !s.is_empty() => Some(s.clone()),
            _ => None,
        };
        if let Some(text) = &commit {
            self.learn_run.feed(text, &mut store);
        }
        if let Some(ev) = passed_key {
            if ev.key_code == VK_BACK {
                self.learn_run.backspace();
            } else if !is_modifier(ev.key_code) {
                self.learn_run.finish(&mut store);
            }
        }
        store.save(false);

        let Some(text) = commit else { return };
        if !open
            || self.composition_buffer_mode
            || self.lang_mode != CHINESE_MODE
            || self.ts.is_composing()
        {
            return;
        }
        let Some(last) = text.chars().last().filter(|c| is_han(*c)) else {
            return;
        };
        let limit = if self.ime_dir_name == "chedayi" {
            DAYI_DISPLAY_SELKEYS.chars().count() + 1
        } else {
            10
        };
        let limit = limit.min(self.cand_per_page.max(1) as usize);
        self.learned_pending = store.suggestions(&last.to_string(), limit);
    }

    /// 聯想清單的標頭。酷倉要按 Shift+數字才能選（直接按數字是打數字），清單上標的
    /// 卻是 1、2、3，所以寫出來
    fn phrase_list_header(&self) -> String {
        let dayi = self.ime_dir_name == "chedayi";
        let label = match self.ime_display_name.as_str() {
            "" if dayi => "大易",
            "" => "酷倉",
            name => name,
        };
        let hint = if dayi { "" } else { "（Shift+數字）" };
        format!("{} 聯想{}", label, hint)
    }

    /// 內建聯想詞清單目前這一頁有幾個
    pub fn phrase_page_len(&self) -> usize {
        let last = &self.last_commit_string;
        let total = self
            .with_learned_suggestions(last, self.phrase_suggestions(last))
            .len();
        let per_page = self.cand_per_page.max(1) as usize;
        let skipped = self.current_cand_page.max(0) as usize * per_page;
        total.saturating_sub(skipped).min(per_page)
    }

    /// 內建聯想詞清單：酷倉的標頭也寫出要按 Shift
    pub fn hint_shift_for_phrase_list(&mut self) {
        if self.ime_dir_name == "checj"
            && rust_only_behavior()
            && self.is_phrase_list_open()
            && self.ts.current_reply.get("showCandidates") == Some(&json!(true))
        {
            let header = self.phrase_list_header();
            self.ts
                .current_reply
                .insert("candidateHeader".into(), json!(header));
        }
    }

    /// 放開按鍵時才打開清單：送字後 TSF 會先結束組字（onCompositionTerminated，
    /// 不是被迫的），那個回覆會收起候選窗；內建聯想詞也是放開按鍵時才顯示
    pub fn open_learned_pending(&mut self) {
        let suggestions = std::mem::take(&mut self.learned_pending);
        if suggestions.is_empty() || !self.learned_phrase || self.ts.show_candidates {
            return;
        }
        self.learned_list = suggestions.clone();
        self.ts.set_candidate_list(suggestions);
        self.ts.set_candidate_cursor(0);
        self.ts.set_show_candidates(true);
        let header = self.phrase_list_header();
        self.ts
            .current_reply
            .insert("candidateHeader".into(), json!(header));
        self.ts
            .current_reply
            .insert("candidatePageInfo".into(), json!(""));
        self.customize_candidate_ui(false);
    }

    /// 切換視窗、結束組字、切換模式：這一串結束，清單關掉
    pub fn end_learning_run(&mut self) {
        if !self.learned_phrase {
            return;
        }
        let shared = learned::shared();
        let mut store = shared.borrow_mut();
        self.learn_run.finish(&mut store);
        store.save(false);
        drop(store);
        self.learned_pending.clear();
        self.close_learned_list();
    }

    /// 右鍵選單「清除個人聯想詞」：要再點一層子選單才清除，避免按錯就全部消失；
    /// 沒有東西可清時停用（清除後再打開選單就看得到結果）
    pub fn clear_learned_menu_item(&self) -> Value {
        match learned::shared().borrow_mut().count() {
            0 => json!({"text": "清除個人聯想詞（目前沒有）", "id": ID_CLEAR_LEARNED, "enabled": false}),
            n => json!({"text": "清除個人聯想詞(&L)", "submenu": [
                {"text": format!("確定全部清除（{} 個）", n), "id": ID_CLEAR_LEARNED},
            ]}),
        }
    }

    /// 右鍵選單「清除個人聯想詞」：資料檔改名成 .bak
    pub fn clear_learned(&mut self) {
        let shared = learned::shared();
        shared.borrow_mut().clear();
        self.learn_run = learned::Run::default();
        self.learned_pending.clear();
        self.close_learned_list();
    }
}
