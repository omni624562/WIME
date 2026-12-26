//! The settings of Claude 改寫與翻譯 (crate::claude), served by both settings
//! tools (server.rs); not in the Python reference tools:
//!
//! - GET /claude          the page (claude.html, compiled in)
//! - GET /claude_state    the settings; whether there is a key, never the key
//! - POST /claude_save    {"enabled", "model", "hotkey"}
//! - POST /claude_key     {"key": "..."}; "" deletes it
//! - POST /claude_test    asks Anthropic whether the saved key works (free)
//! - POST /claude_chars   {"text": a description} -> {"chars": [{"char", "why"}]}
//! - POST /claude_phrases {"text": an article} -> {"phrases": [{"phrase", "bopomofo"}]}
//!
//! The last two send the text to Claude (wime-claude.exe find-chars / find-phrases);
//! {"error": "..."} tells the user what went wrong. They change nothing: the pages
//! 查字與補字 (lookup.rs) and 從文章整理詞庫 (phrases.rs) show the answer first.

use super::server::{HandlerResult, HttpError, Request, Response, TEST_LAUNCH_ENV};
use super::{built_in_page, pyjson};
use crate::claude::{self, Settings};
use crate::learned::is_han;
use serde_json::{json, Value};
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};

const PAGE: &str = include_str!("claude.html");

fn program() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(|dir| dir.join(claude::PROGRAM)))
        .unwrap_or_default()
}

/// The tests: the program is neither started nor told anything
fn test_mode() -> bool {
    std::env::var_os(TEST_LAUNCH_ENV).is_some()
}

fn state(settings: &Settings) -> Value {
    json!({
        "enabled": settings.enabled,
        "model": settings.model,
        "hotkey": settings.hotkey,
        "has_key": claude::has_key(),
        "hotkey_taken": settings.enabled && !test_mode() && claude::hotkey_taken(),
        "models": claude::MODELS.iter().map(|m| json!({"id": m.0, "name": m.1})).collect::<Vec<_>>(),
        "hotkeys": claude::HOTKEYS.iter().map(|h| h.0).collect::<Vec<_>>(),
    })
}

/// Only with WIME_CONFIG_TEST_LAUNCH: what wime-claude.exe would print. Nothing is sent.
const TEST_ANSWER_ENV: &str = "WIME_CLAUDE_TEST_ANSWER";

/// One question at a time: a second press of the button must not cost twice
static ASKING: AtomicBool = AtomicBool::new(false);

struct Asking;

impl Asking {
    fn start() -> Result<Asking, HttpError> {
        match ASKING.swap(true, Ordering::SeqCst) {
            false => Ok(Asking),
            true => Err(HttpError::reason(409, "Busy")),
        }
    }
}

impl Drop for Asking {
    fn drop(&mut self) {
        ASKING.store(false, Ordering::SeqCst);
    }
}

/// Claude's list for `text`, or what to tell the user
fn ask(what: &str, text: &str) -> Result<Result<Vec<Value>, String>, HttpError> {
    let _asking = Asking::start()?;
    if !claude::has_key() {
        return Ok(Err("還沒有儲存 API 金鑰。".into()));
    }
    let output = if test_mode() {
        std::env::var(TEST_ANSWER_ENV)
            .unwrap_or_default()
            .into_bytes()
    } else {
        let mut child = Command::new(program())
            .arg(what)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(internal)?;
        if let Some(mut stdin) = child.stdin.take() {
            let _ = stdin.write_all(text.as_bytes()); // it ended early: its answer tells why
        }
        child.wait_with_output().map_err(internal)?.stdout
    };
    let answer: Value = serde_json::from_slice(&output).unwrap_or(Value::Null);
    Ok(match (&answer["result"], answer["error"].as_str()) {
        (Value::Array(list), _) => Ok(list.clone()),
        (_, Some(error)) => Err(error.to_string()),
        _ => Err("沒有收到完整的回應，請再試一次。".into()),
    })
}

/// What Claude named, as far as it is one: single Chinese characters, each once
fn checked_chars(list: &[Value]) -> Vec<Value> {
    let mut out: Vec<Value> = Vec::new();
    for item in list {
        let name = item["character"].as_str().unwrap_or("").trim();
        let mut chars = name.chars();
        let single = chars.next().is_some_and(is_han) && chars.next().is_none();
        if single && out.len() < 8 && !out.iter().any(|o| o["char"] == name) {
            let why: String = item["why"]
                .as_str()
                .unwrap_or("")
                .chars()
                .take(100)
                .collect();
            out.push(json!({"char": name, "why": why}));
        }
    }
    out
}

/// The phrases that can be added: 2 to 10 Chinese characters that stand in the text
fn checked_phrases(list: &[Value], text: &str) -> Vec<Value> {
    let mut out: Vec<Value> = Vec::new();
    for item in list {
        let phrase = item["phrase"].as_str().unwrap_or("").trim();
        if super::phrases::valid_phrase(phrase)
            && text.contains(phrase)
            && out.len() < super::phrases::MAX_PHRASES
            && !out.iter().any(|o| o["phrase"] == phrase)
        {
            out.push(
                json!({"phrase": phrase, "bopomofo": item["bopomofo"].as_str().unwrap_or("")}),
            );
        }
    }
    out
}

fn internal(e: std::io::Error) -> HttpError {
    HttpError::Internal(e.to_string())
}

pub fn handle(
    name: &'static str,
    method: &str,
    request: &Request,
    main_page: &str,
) -> HandlerResult {
    let answer = match (name, method) {
        ("claude", "GET") => return Ok(built_in_page(PAGE, main_page)),
        ("claude_state", "GET") => state(&Settings::load()),
        ("claude_save", "POST") => {
            let data = pyjson::loads(&request.body).map_err(HttpError::Internal)?;
            let settings = Settings::from_json(&data);
            settings.save().map_err(internal)?;
            if !test_mode() {
                claude::apply(&settings, &program()).map_err(internal)?;
            }
            state(&settings)
        }
        ("claude_key", "POST") => {
            // the parser's own messages could quote the body, so the key
            let data = pyjson::loads(&request.body).map_err(|_| HttpError::status(400))?;
            let key = data["key"].as_str().ok_or(HttpError::status(400))?.trim();
            if key.is_empty() {
                claude::delete_key().map_err(internal)?;
            } else if claude::valid_key(key) {
                claude::save_key(key).map_err(internal)?;
            } else {
                return Err(HttpError::status(400));
            }
            state(&Settings::load())
        }
        ("claude_test", "POST") => {
            let code = if !claude::has_key() {
                claude::TEST_NO_KEY
            } else if test_mode() {
                claude::TEST_OK
            } else {
                std::process::Command::new(program())
                    .arg("test-key")
                    .status()
                    .map_err(internal)?
                    .code()
                    .unwrap_or(claude::TEST_OTHER)
            };
            json!({"result": match code {
                claude::TEST_OK => "ok",
                claude::TEST_NO_KEY => "no_key",
                claude::TEST_BAD_KEY => "bad_key",
                claude::TEST_OFFLINE => "offline",
                claude::TEST_NO_MODEL => "no_model",
                _ => "other",
            }})
        }
        ("claude_chars" | "claude_phrases", "POST") => {
            let data = pyjson::loads(&request.body).map_err(|_| HttpError::status(400))?;
            let text = data["text"].as_str().unwrap_or("").trim();
            if text.is_empty() || text.chars().count() > claude::MAX_ASK {
                return Err(HttpError::status(400));
            }
            let chars = name == "claude_chars";
            let what = if chars {
                claude::FIND_CHARS
            } else {
                claude::FIND_PHRASES
            };
            match ask(what, text)? {
                Ok(list) if chars => json!({ "chars": checked_chars(&list) }),
                Ok(list) => json!({ "phrases": checked_phrases(&list, text) }),
                Err(error) => json!({ "error": error }),
            }
        }
        _ => return Err(HttpError::status(405)),
    };
    let mut response = Response::new();
    response.write_json(&answer);
    Ok(response)
}
