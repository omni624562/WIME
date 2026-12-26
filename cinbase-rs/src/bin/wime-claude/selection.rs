//! The selected text of the program in front, read through UI Automation: no
//! clipboard, no keys sent to it, and password fields say that they are one.

use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
};
use windows::Win32::UI::Accessibility::*;

#[derive(Debug, Clone, PartialEq, Default)]
pub struct Selection {
    pub text: String,
    /// The selected text can be typed over
    pub editable: bool,
    pub password: bool,
    /// Longer than the limit; `text` is empty
    pub too_long: bool,
}

/// Terminals: their text cannot be replaced, and a paste would go to the command line
const TERMINALS: &[&str] = &["TermControl", "TermControl2", "ConsoleWindowClass"];

/// Runs on a thread of its own: a program that hangs would hang the caller.
/// None when that program does not answer in time.
pub fn read(limit: usize) -> Option<Selection> {
    let (sender, receiver) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let _ = sender.send(read_here(limit).unwrap_or_default());
    });
    receiver
        .recv_timeout(std::time::Duration::from_millis(2500))
        .ok()
}

fn read_here(limit: usize) -> windows::core::Result<Selection> {
    unsafe {
        CoInitializeEx(None, COINIT_MULTITHREADED).ok()?;
        let automation: IUIAutomation =
            CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)?;
        // Chromium (Edge, Chrome, Electron programs) builds what UI Automation
        // reads only after the first request, so the first answer has no text.
        let wait = if front_is_chromium() { 1500 } else { 0 };
        let end = std::time::Instant::now() + std::time::Duration::from_millis(wait);
        loop {
            let found = read_focused(&automation, limit);
            let nothing = found
                .as_ref()
                .map_or(true, |found| *found == Selection::default());
            if !nothing || std::time::Instant::now() >= end {
                return found;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
    }
}

fn front_is_chromium() -> bool {
    use windows_sys::Win32::UI::WindowsAndMessaging::{GetClassNameW, GetForegroundWindow};
    let mut class = [0u16; 64];
    let length = unsafe { GetClassNameW(GetForegroundWindow(), class.as_mut_ptr(), 64) };
    String::from_utf16_lossy(&class[..length.max(0) as usize]).starts_with("Chrome_WidgetWin")
}

fn read_focused(automation: &IUIAutomation, limit: usize) -> windows::core::Result<Selection> {
    unsafe {
        let focused = automation.GetFocusedElement()?;
        if focused.CurrentIsPassword()?.as_bool() {
            return Ok(Selection {
                password: true,
                ..Selection::default()
            });
        }
        // the focused element or the document around it
        let walker = automation.ControlViewWalker()?;
        let mut element = focused;
        for _ in 0..8 {
            if let Ok(pattern) =
                element.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
            {
                if let Some(found) = selected_text(&pattern, limit)? {
                    let editable = is_editable(&element);
                    return Ok(Selection { editable, ..found });
                }
            }
            match walker.GetParentElement(&element) {
                Ok(parent) => element = parent,
                Err(_) => break,
            }
        }
        Ok(Selection::default())
    }
}

/// None when nothing is selected there
unsafe fn selected_text(
    pattern: &IUIAutomationTextPattern,
    limit: usize,
) -> windows::core::Result<Option<Selection>> {
    let ranges = pattern.GetSelection()?;
    // several parts (a table's cells, several cursors) could not be put back
    if ranges.Length()? != 1 {
        return Ok(None);
    }
    let text = ranges.GetElement(0)?.GetText(limit as i32 + 1)?;
    if text.is_empty() {
        return Ok(None);
    }
    if text.len() > limit {
        return Ok(Some(Selection {
            too_long: true,
            ..Selection::default()
        }));
    }
    Ok(Some(Selection {
        text: text.to_string(),
        ..Selection::default()
    }))
}

unsafe fn is_editable(element: &IUIAutomationElement) -> bool {
    let class = element.CurrentClassName().unwrap_or_default().to_string();
    if TERMINALS.contains(&class.as_str()) {
        return false;
    }
    match element.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) {
        Ok(value) => value.CurrentIsReadOnly().is_ok_and(|r| !r.as_bool()),
        // Word's document has no value; it tells per piece of text
        Err(_) => class == "_WwG",
    }
}
