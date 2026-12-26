//! 備份與還原: one file with the settings, tables of the user's own and phrases
//! of every input method, for a new computer or after a mistake. Not in the
//! Python reference tools; both settings tools serve it (server.rs):
//!
//! - GET /backup        the page (backup.html, compiled in)
//! - GET /backup_file   the backup of %APPDATA%\PIME as it is now
//! - POST /backup_file  restore one -> {"restored": [...], "skipped": [...], "undo": path}
//!
//! The file is JSON, so its text parts can be read and it needs no archive
//! library: {"format": "wime-backup", "version": 1, "created": <unix seconds>,
//! "files": {"chedayi/config.json": "<text>", "chewing/chewing.dat": {"base64": "..."}}}.
//!
//! Restoring:
//! - only the names in `backup_files()` are ever read or written: names in the
//!   file are looked up, never used as paths;
//! - what is there now is saved first (%APPDATA%\PIME\backup\before-restore-*.json,
//!   itself a backup that can be restored); without it nothing is changed;
//! - every part is checked before anything is written, unusable ones are left
//!   out and reported, and a failed write puts the files already written back;
//! - files the backup does not have are left alone;
//! - restore_stamp.rs and the 新酷音 change stamp make the running input
//!   methods read the new files instead of saving over them.

use super::assets::Assets;
use super::cinbase_tool::IGNORE_SAVE_LIST;
use super::server::{log, HandlerResult, HttpError, Request, Response};
use super::{multipart, pyjson};
use crate::chewing::userdict;
use serde_json::{json, Map, Value};
use std::io::Write;
use std::path::{Path, PathBuf};

const FORMAT: &str = "wime-backup";
const VERSION: u64 = 1;
const PAGE: &str = include_str!("backup.html");

/// The input methods on the cinbase engine that WIME ships
const CINBASE_IMES: &[&str] = &["chedayi", "checj", "chephonetic"];
const CINBASE_FILES: &[&str] = &[
    "config.json",
    "cincount.json",
    "symbols.dat",
    "swkb.dat",
    "fsymbols.dat",
    "userphrase.dat",
    "excludephrase.dat",
    "flangs.dat",
    "extendtable.dat",
];
const CHEWING_DICT: &str = "chewing/chewing.dat";
const LEARNED: &str = "cinbase/learned.json";

/// Every file a backup can hold, as "<folder>/<name>" under %APPDATA%\PIME.
fn backup_files() -> Vec<String> {
    let mut names: Vec<String> = CINBASE_IMES
        .iter()
        .flat_map(|ime| CINBASE_FILES.iter().map(move |f| format!("{}/{}", ime, f)))
        .collect();
    for f in ["config.json", "symbols.dat", "swkb.dat"] {
        names.push(format!("chewing/{}", f));
    }
    names.push(CHEWING_DICT.into());
    names.push(LEARNED.into());
    names
}

fn base64_encode(data: &[u8]) -> String {
    const CHARS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for chunk in data.chunks(3) {
        let n = (chunk[0] as u32) << 16
            | (*chunk.get(1).unwrap_or(&0) as u32) << 8
            | *chunk.get(2).unwrap_or(&0) as u32;
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(CHARS[(n >> (18 - 6 * i)) as usize & 63] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

/// A file's bytes as a JSON value: text when it is UTF-8, else base64.
fn encode(name: &str, data: Vec<u8>) -> Value {
    if name == CHEWING_DICT {
        return json!({ "base64": base64_encode(&data) });
    }
    match String::from_utf8(data) {
        Ok(text) => Value::String(text),
        Err(e) => json!({ "base64": base64_encode(e.as_bytes()) }),
    }
}

fn decode(value: &Value) -> Option<Vec<u8>> {
    match value {
        Value::String(text) => Some(text.as_bytes().to_vec()),
        Value::Object(map) => {
            let text = map.get("base64")?.as_str()?;
            Some(multipart::base64_decode(text.as_bytes()))
        }
        _ => None,
    }
}

/// The bytes to write for `name`, or None when the content is unusable.
/// chewing.dat is checked by libchewing when it is imported.
fn checked(name: &str, data: Vec<u8>) -> Option<Vec<u8>> {
    if !name.ends_with(".json") {
        return Some(data);
    }
    let body = data.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(&data);
    let Ok(Value::Object(mut map)) = serde_json::from_slice::<Value>(body) else {
        return None;
    };
    if name.ends_with("/config.json") && !name.starts_with("chewing/") {
        // internal attributes would move file paths on the next load (as in post_config)
        let before = map.len();
        for key in IGNORE_SAVE_LIST {
            map.shift_remove(*key);
        }
        if map.len() != before {
            let text = pyjson::dumps_indent(&Value::Object(map), 4, true);
            return Some(text.replace('\n', "\r\n").into_bytes());
        }
    }
    Some(data)
}

/// Write `data` whole or not at all.
fn write_file(target: &Path, data: &[u8]) -> std::io::Result<()> {
    if let Some(dir) = target.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let tmp = userdict::temp_path_for(target);
    let result = (|| {
        let mut f = std::fs::File::create(&tmp)?;
        f.write_all(data)?;
        f.sync_all()?;
        drop(f);
        userdict::replace_file(&tmp, target)
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    result
}

fn read_if_exists(path: &Path) -> std::io::Result<Option<Vec<u8>>> {
    match std::fs::read(path) {
        Ok(data) => Ok(Some(data)),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

/// "20261225-215959", local time
fn local_timestamp() -> String {
    use windows_sys::Win32::System::SystemInformation::GetLocalTime;
    let mut t = unsafe { std::mem::zeroed() };
    unsafe { GetLocalTime(&mut t) };
    format!(
        "{:04}{:02}{:02}-{:02}{:02}{:02}",
        t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond
    )
}

pub struct Backup {
    /// %APPDATA%\PIME
    pime_dir: PathBuf,
    /// libchewing's search path (its own data; the user's folder first)
    search_paths: String,
    /// where the page's 回到設定 leads
    main_page: &'static str,
}

impl Backup {
    pub fn new(assets: &Assets, main_page: &'static str) -> Backup {
        let appdata = std::env::var("APPDATA").unwrap_or_default();
        Backup::with_dirs(
            PathBuf::from(appdata).join("PIME"),
            &assets.chewing_data_dir(),
            main_page,
        )
    }

    fn with_dirs(pime_dir: PathBuf, chewing_data: &Path, main_page: &'static str) -> Backup {
        let search_paths = format!(
            "{};{}",
            pime_dir.join("chewing").display(),
            chewing_data.display()
        );
        Backup {
            pime_dir,
            search_paths,
            main_page,
        }
    }

    fn path(&self, name: &str) -> PathBuf {
        name.split('/')
            .fold(self.pime_dir.clone(), |dir, part| dir.join(part))
    }

    fn collect(&self) -> Result<Value, String> {
        let chewing_dir = self.pime_dir.join("chewing");
        if chewing_dir.is_dir() {
            // only the old chewing.sqlite3 yet: converted, like the phrase editor does
            userdict::prepare_user_dictionary(&chewing_dir, &self.search_paths)?;
        }
        let mut files = Map::new();
        for name in backup_files() {
            let data = read_if_exists(&self.path(&name)).map_err(|e| format!("{}: {}", name, e))?;
            if let Some(data) = data {
                files.insert(name.clone(), encode(&name, data));
            }
        }
        let created = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |d| d.as_secs());
        Ok(json!({"format": FORMAT, "version": VERSION, "created": created, "files": files}))
    }

    fn download(&self) -> HandlerResult {
        let backup = self.collect().map_err(|err| {
            log(&format!("cannot make a backup: {}", err));
            HttpError::reason(503, "Cannot read the settings")
        })?;
        let mut response = Response::new();
        response.write_json(&backup);
        response.set_header(
            "Content-Disposition",
            "attachment; filename=WIME-backup.json",
        );
        Ok(response)
    }

    /// Keep what is there now; the file's path.
    fn save_undo(&self) -> Result<PathBuf, String> {
        let current = self.collect()?;
        let dir = self.pime_dir.join("backup");
        let stamp = local_timestamp();
        let path = (0..)
            .map(|n| match n {
                0 => dir.join(format!("before-restore-{}.json", stamp)),
                n => dir.join(format!("before-restore-{}-{}.json", stamp, n)),
            })
            .find(|p| !p.exists())
            .unwrap();
        write_file(&path, pyjson::dumps(&current).as_bytes()).map_err(|e| e.to_string())?;
        Ok(path)
    }

    fn put_back(&self, before: &[(String, Option<Vec<u8>>)]) {
        for (name, data) in before {
            let path = self.path(name);
            let result = match data {
                Some(data) => write_file(&path, data),
                None => std::fs::remove_file(&path),
            };
            if let Err(e) = result {
                log(&format!("cannot put {} back: {}", name, e));
            }
        }
    }

    fn write_all(
        &self,
        parts: Vec<(String, Vec<u8>)>,
    ) -> Result<(Vec<String>, Vec<String>), String> {
        let (mut restored, mut skipped) = (Vec::new(), Vec::new());
        let mut before = Vec::new();
        for (name, data) in &parts {
            let path = self.path(name);
            let old = match read_if_exists(&path) {
                Ok(old) => old,
                Err(e) => {
                    self.put_back(&before);
                    return Err(format!("{}: {}", name, e));
                }
            };
            if name == CHEWING_DICT {
                let dir = self.pime_dir.join("chewing");
                match userdict::import_user_dictionary(data, &dir, &self.search_paths) {
                    Ok(_) => {}
                    Err(e) => {
                        log(&format!("{} was not restored: {}", name, e));
                        skipped.push(name.clone());
                        continue;
                    }
                }
            } else if let Err(e) = write_file(&path, data) {
                self.put_back(&before);
                return Err(format!("{}: {}", name, e));
            }
            before.push((name.clone(), old));
            restored.push(name.clone());
        }
        Ok((restored, skipped))
    }

    fn restore(&self, request: &Request) -> HandlerResult {
        let not_a_backup = || HttpError::reason(400, "Not a WIME backup");
        let body = request
            .body
            .strip_prefix(b"\xEF\xBB\xBF")
            .unwrap_or(&request.body);
        let backup: Value = serde_json::from_slice(body).map_err(|_| not_a_backup())?;
        if backup.get("format").and_then(Value::as_str) != Some(FORMAT) {
            return Err(not_a_backup());
        }
        match backup.get("version").and_then(Value::as_u64) {
            Some(VERSION) => {}
            Some(v) if v > VERSION => {
                return Err(HttpError::reason(409, "Made by a newer version"))
            }
            _ => return Err(not_a_backup()),
        }
        let Some(files) = backup.get("files").and_then(Value::as_object) else {
            return Err(not_a_backup());
        };
        let known = backup_files();
        let mut skipped: Vec<String> = files
            .keys()
            .filter(|k| !known.contains(k))
            .cloned()
            .collect();
        let mut parts = Vec::new();
        for name in known {
            let Some(value) = files.get(&name) else {
                continue;
            };
            match decode(value).and_then(|data| checked(&name, data)) {
                Some(data) => parts.push((name, data)),
                None => skipped.push(name),
            }
        }
        if parts.is_empty() {
            return Err(not_a_backup());
        }
        let failed = |err: String| {
            log(&format!("cannot restore the backup: {}", err));
            HttpError::reason(500, "Cannot restore the backup")
        };
        let undo = self.save_undo().map_err(failed)?;
        // the input methods' in-memory files, checked again after the stamp
        let live: Vec<(String, Vec<u8>)> = parts
            .iter()
            .filter(|(n, _)| n == LEARNED || n.ends_with("/cincount.json"))
            .cloned()
            .collect();
        let (restored, unusable) = self.write_all(parts).map_err(failed)?;
        skipped.extend(unusable);
        crate::restore_stamp::touch(&self.pime_dir).map_err(|e| failed(e.to_string()))?;
        for (name, data) in live {
            // saved by the input method between our write and the stamp
            let path = self.path(&name);
            if std::fs::read(&path).ok().as_deref() != Some(&data[..]) {
                write_file(&path, &data).map_err(|e| failed(format!("{}: {}", name, e)))?;
                let _ = crate::restore_stamp::touch(&self.pime_dir);
            }
        }
        let mut response = Response::new();
        response.write_json(&json!({
            "restored": restored,
            "skipped": skipped,
            "undo": undo.to_string_lossy(),
        }));
        Ok(response)
    }

    pub fn handle(&self, api: &str, method: &str, request: &Request) -> HandlerResult {
        match (api, method) {
            ("backup", "GET") => {
                let mut response = Response::new();
                response.set_header("Content-Type", "text/html; charset=UTF-8");
                response.write(PAGE.replace("{main_page}", self.main_page).as_bytes());
                Ok(response)
            }
            ("backup_file", "GET") => self.download(),
            ("backup_file", "POST") => self.restore(request),
            _ => Err(HttpError::status(405)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_round_trip() {
        for data in [&b""[..], b"a", b"ab", b"abc", b"\x00\xff\x10\x80"] {
            assert_eq!(
                multipart::base64_decode(base64_encode(data).as_bytes()),
                data
            );
        }
        assert_eq!(base64_encode(b"ab"), "YWI=");
    }

    fn post(backup: &Backup, body: &Value) -> Result<Value, HttpError> {
        let request = Request {
            method: "POST".into(),
            path: "/backup_file".into(),
            query: String::new(),
            headers: Vec::new(),
            body: serde_json::to_vec(body).unwrap(),
        };
        backup
            .handle("backup_file", "POST", &request)
            .map(|r| serde_json::from_slice(&r.body).unwrap())
    }

    #[test]
    fn a_failed_write_puts_the_earlier_files_back() {
        let dir = std::env::temp_dir().join(format!("wime-backup-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("chedayi")).unwrap();
        std::fs::write(dir.join("chedayi/config.json"), "{\"old\": 1}").unwrap();
        // a folder where a file should go: it can be neither read nor replaced
        std::fs::create_dir_all(dir.join("checj")).unwrap();
        let backup = Backup::with_dirs(dir.clone(), Path::new(""), "config");
        let parts = vec![
            ("chedayi/config.json".to_string(), b"{}".to_vec()),
            ("chedayi/swkb.dat".to_string(), b"A x".to_vec()),
            ("checj/config.json".to_string(), b"{}".to_vec()),
        ];
        std::fs::create_dir_all(dir.join("checj/config.json")).unwrap();
        assert!(backup.write_all(parts).is_err());
        assert_eq!(
            std::fs::read(dir.join("chedayi/config.json")).unwrap(),
            b"{\"old\": 1}"
        );
        assert!(!dir.join("chedayi/swkb.dat").exists());
        // the current data cannot be saved first: nothing is changed
        let body = json!({"format": FORMAT, "version": 1,
            "files": {"chedayi/config.json": "{\"new\": 1}"}});
        assert!(post(&backup, &body).is_err());
        assert_eq!(
            std::fs::read(dir.join("chedayi/config.json")).unwrap(),
            b"{\"old\": 1}"
        );
        let _ = std::fs::remove_dir_all(&dir);
    }
}
