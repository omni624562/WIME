//! wime-claude.exe: Claude 改寫與翻譯. Off unless switched on in the settings
//! (see wime::claude); a program of its own, so that nothing here can hold up or
//! crash typing.
//!
//!   wime-claude.exe           wait for the hotkey (started by PIMELauncher at logon
//!                             and by the settings page); ends at once when switched off
//!   wime-claude.exe test-key  check the saved key, see the TEST_ exit codes
//!
//! The hotkey reads the selected text (selection.rs) and shows it in a window
//! (window.rs). Only a button there sends it to Anthropic (api.rs), and only
//! another one puts the result in place of the selected text.

#![windows_subsystem = "windows"]

mod api;
mod selection;
mod window;

use wime::claude;
use windows_sys::Win32::Foundation::{GetLastError, ERROR_ALREADY_EXISTS};
use windows_sys::Win32::System::Threading::CreateMutexW;

pub fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(Some(0)).collect()
}

/// Run one request on this thread
pub fn block_on<T>(future: impl std::future::Future<Output = T>) -> T {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("tokio runtime")
        .block_on(future)
}

fn test_key() -> i32 {
    let Some(key) = claude::load_key() else {
        return claude::TEST_NO_KEY;
    };
    match api::client(&key) {
        Ok(client) => block_on(api::test_key(&client, &claude::Settings::load().model)),
        Err(_) => claude::TEST_BAD_KEY,
    }
}

fn main() {
    if std::env::args().nth(1).as_deref() == Some("test-key") {
        std::process::exit(test_key());
    }
    if !claude::Settings::load().enabled {
        return;
    }
    // one per logon session; Windows closes the handle when the program ends
    let mutex = unsafe {
        CreateMutexW(
            std::ptr::null(),
            0,
            wide("Local\\WimeClaudeProgram").as_ptr(),
        )
    };
    if mutex.is_null() || unsafe { GetLastError() } == ERROR_ALREADY_EXISTS {
        return;
    }
    window::run();
}
