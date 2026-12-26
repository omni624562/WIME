//! Claude 改寫與翻譯: what the settings tool (configtool/claude_page.rs) and the
//! program itself (src/bin/wime-claude) share. Off unless the user turns it on.
//!
//! - %APPDATA%\PIME\claude.json  {"enabled", "model", "hotkey"}
//! - %APPDATA%\PIME\claude.key   the user's own API key, encrypted by Windows for
//!   this Windows account (DPAPI); never in a backup file, a log or a web page
//! - the running program has one hidden window, `HOST_CLASS`, which takes the
//!   messages below

use crate::configtool::{pyjson, save_text_file};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::ptr::{null, null_mut};
use windows_sys::Win32::Foundation::{LocalFree, HWND};
use windows_sys::Win32::Security::Cryptography::{
    CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    FindWindowExW, SendMessageTimeoutW, HWND_MESSAGE, SMTO_ABORTIFHUNG, WM_APP,
};

pub const PROGRAM: &str = "wime-claude.exe";
pub const HOST_CLASS: &str = "WimeClaudeHost";
/// Read claude.json again; ends the program when it was switched off
pub const MSG_RELOAD: u32 = WM_APP + 1;
/// Answers `HOTKEY_OK` or `HOTKEY_TAKEN`
pub const MSG_STATUS: u32 = WM_APP + 2;
pub const HOTKEY_OK: usize = 1;
pub const HOTKEY_TAKEN: usize = 2;

/// The first one is the default. (model ID, name on the page)
pub const MODELS: &[(&str, &str)] = &[
    ("claude-opus-5-6", "Opus 5.6"),
    ("claude-opus-5-5", "Opus 5.5"),
    ("claude-haiku-5-5", "Haiku 5.5"),
];
/// (name, RegisterHotKey modifiers, virtual key); the first one is the default
pub const HOTKEYS: &[(&str, u32, u32)] = &[
    ("Ctrl+Alt+W", 0x0001 | 0x0002, 0x57),
    ("Ctrl+Alt+J", 0x0001 | 0x0002, 0x4A),
    ("Ctrl+Shift+F9", 0x0002 | 0x0004, 0x78),
];

/// Arguments of wime-claude.exe: answer a question about the text on stdin
pub const FIND_CHARS: &str = "find-chars";
pub const FIND_PHRASES: &str = "find-phrases";
/// Characters in such a text; a longer one is refused, not cut
pub const MAX_ASK: usize = 10000;

/// Exit codes of `wime-claude.exe test-key`
pub const TEST_OK: i32 = 0;
pub const TEST_NO_KEY: i32 = 10;
pub const TEST_BAD_KEY: i32 = 11;
pub const TEST_OFFLINE: i32 = 12;
pub const TEST_NO_MODEL: i32 = 13;
pub const TEST_OTHER: i32 = 14;

#[derive(Debug, Clone, PartialEq)]
pub struct Settings {
    pub enabled: bool,
    pub model: String,
    pub hotkey: String,
}

fn pime_dir() -> PathBuf {
    PathBuf::from(std::env::var_os("APPDATA").unwrap_or_default()).join("PIME")
}

fn settings_path() -> PathBuf {
    pime_dir().join("claude.json")
}

fn key_path() -> PathBuf {
    pime_dir().join("claude.key")
}

impl Settings {
    /// Anything missing or unknown becomes the default, so off.
    pub fn from_json(value: &Value) -> Settings {
        let known = |name: &str, all: &mut dyn Iterator<Item = &'static str>| {
            let wanted = value[name].as_str().unwrap_or("");
            let all: Vec<&str> = all.collect();
            let found = all.iter().find(|n| **n == wanted).unwrap_or(&all[0]);
            found.to_string()
        };
        Settings {
            enabled: value["enabled"].as_bool() == Some(true),
            model: known("model", &mut MODELS.iter().map(|m| m.0)),
            hotkey: known("hotkey", &mut HOTKEYS.iter().map(|h| h.0)),
        }
    }

    pub fn load() -> Settings {
        let value = std::fs::read(settings_path())
            .ok()
            .and_then(|data| serde_json::from_slice(&data).ok())
            .unwrap_or(Value::Null);
        Settings::from_json(&value)
    }

    pub fn save(&self) -> std::io::Result<()> {
        std::fs::create_dir_all(pime_dir())?;
        let value = json!({"enabled": self.enabled, "model": self.model, "hotkey": self.hotkey});
        save_text_file(
            &settings_path(),
            &pyjson::dumps_indent(&value, 4, true),
            false,
        )
    }

    pub fn hotkey_codes(&self) -> (u32, u32) {
        HOTKEYS
            .iter()
            .find(|h| h.0 == self.hotkey)
            .map_or((HOTKEYS[0].1, HOTKEYS[0].2), |h| (h.1, h.2))
    }
}

/// DPAPI: `protect` encrypts, else decrypts. None when Windows refuses, such as
/// for a file copied from another account.
fn dpapi(data: &[u8], protect: bool) -> Option<Vec<u8>> {
    let input = CRYPT_INTEGER_BLOB {
        cbData: data.len() as u32,
        pbData: data.as_ptr() as *mut u8,
    };
    let mut out = CRYPT_INTEGER_BLOB {
        cbData: 0,
        pbData: null_mut(),
    };
    unsafe {
        let flags = CRYPTPROTECT_UI_FORBIDDEN;
        let ok = if protect {
            CryptProtectData(&input, null(), null(), null(), null(), flags, &mut out)
        } else {
            CryptUnprotectData(&input, null_mut(), null(), null(), null(), flags, &mut out)
        };
        if ok == 0 || out.pbData.is_null() {
            return None;
        }
        let result = std::slice::from_raw_parts(out.pbData, out.cbData as usize).to_vec();
        std::ptr::write_bytes(out.pbData, 0, out.cbData as usize);
        LocalFree(out.pbData as _);
        Some(result)
    }
}

/// What a key can look like: it goes into an HTTP header.
pub fn valid_key(key: &str) -> bool {
    (20..=500).contains(&key.len()) && key.bytes().all(|b| b.is_ascii_graphic())
}

pub fn load_key() -> Option<String> {
    let data = dpapi(&std::fs::read(key_path()).ok()?, false)?;
    String::from_utf8(data).ok().filter(|key| valid_key(key))
}

pub fn has_key() -> bool {
    load_key().is_some()
}

pub fn save_key(key: &str) -> std::io::Result<()> {
    let data = dpapi(key.as_bytes(), true)
        .ok_or_else(|| std::io::Error::other("CryptProtectData failed"))?;
    std::fs::create_dir_all(pime_dir())?;
    let tmp = crate::chewing::userdict::temp_path_for(&key_path());
    std::fs::write(&tmp, data)?;
    crate::chewing::userdict::replace_file(&tmp, &key_path()).inspect_err(|_| {
        let _ = std::fs::remove_file(&tmp);
    })
}

pub fn delete_key() -> std::io::Result<()> {
    match std::fs::remove_file(key_path()) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

fn host_window() -> Option<HWND> {
    let class: Vec<u16> = HOST_CLASS.encode_utf16().chain(Some(0)).collect();
    let hwnd = unsafe { FindWindowExW(HWND_MESSAGE, null_mut(), class.as_ptr(), null()) };
    (!hwnd.is_null()).then_some(hwnd)
}

/// Send the running program a message; None when it does not run or answer.
fn ask_host(message: u32) -> Option<usize> {
    let hwnd = host_window()?;
    let mut answer = 0usize;
    let sent =
        unsafe { SendMessageTimeoutW(hwnd, message, 0, 0, SMTO_ABORTIFHUNG, 2000, &mut answer) };
    (sent != 0).then_some(answer)
}

pub fn hotkey_taken() -> bool {
    ask_host(MSG_STATUS) == Some(HOTKEY_TAKEN)
}

/// Make the running program follow claude.json; start it when it should run.
pub fn apply(settings: &Settings, program: &Path) -> std::io::Result<()> {
    if ask_host(MSG_RELOAD).is_none() && settings.enabled {
        std::process::Command::new(program).spawn()?;
        // until its window is there, so that `hotkey_taken` can answer
        for _ in 0..40 {
            if host_window().is_some() {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unknown_settings_are_the_defaults_and_off() {
        let default = Settings {
            enabled: false,
            model: "claude-opus-5-6".into(),
            hotkey: "Ctrl+Alt+W".into(),
        };
        for value in [
            Value::Null,
            json!([]),
            json!({"enabled": 1, "model": "gpt", "hotkey": 5}),
        ] {
            assert_eq!(Settings::from_json(&value), default);
        }
        let own = json!({"enabled": true, "model": "claude-haiku-5-5", "hotkey": "Ctrl+Shift+F9"});
        let own = Settings::from_json(&own);
        assert!(own.enabled);
        assert_eq!(own.model, "claude-haiku-5-5");
        assert_eq!(own.hotkey_codes(), (6, 0x78));
    }

    #[test]
    fn the_key_is_encrypted_and_comes_back() {
        let key = b"sk-test-0123456789abcdef";
        let secret = dpapi(key, true).unwrap();
        assert!(!secret.windows(8).any(|w| w == &key[..8]));
        assert_eq!(dpapi(&secret, false).unwrap(), key);
        assert_eq!(dpapi(b"not encrypted", false), None);
        assert!(valid_key("sk-test-0123456789abcdef"));
        for bad in [
            "",
            "short",
            "sk-test-0123456789 abcdef",
            "sk-test-0123456789\r\nX: y",
            "今天好今天好今天好今天好",
        ] {
            assert!(!valid_key(bad), "{:?}", bad);
        }
    }
}
