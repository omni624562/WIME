//! The settings of Claude 改寫與翻譯 (crate::claude), served by both settings
//! tools (server.rs); not in the Python reference tools:
//!
//! - GET /claude          the page (claude.html, compiled in)
//! - GET /claude_state    the settings; whether there is a key, never the key
//! - POST /claude_save    {"enabled", "model", "hotkey"}
//! - POST /claude_key     {"key": "..."}; "" deletes it
//! - POST /claude_test    asks Anthropic whether the saved key works (free)

use super::server::{HandlerResult, HttpError, Request, Response, TEST_LAUNCH_ENV};
use super::{built_in_page, pyjson};
use crate::claude::{self, Settings};
use serde_json::{json, Value};
use std::path::PathBuf;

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
        _ => return Err(HttpError::status(405)),
    };
    let mut response = Response::new();
    response.write_json(&answer);
    Ok(response)
}
