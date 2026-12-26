//! The hidden window that has the hotkey, and the window with the text, the
//! buttons and the result. Everything here runs on one thread; reading the
//! selection and the requests run on others and post their results.

use crate::api::{self, Failure, Task};
use crate::selection::{self, Selection};
use crate::{block_on, wide};
use std::cell::RefCell;
use std::ptr::{null, null_mut};
use wime::claude::{self, Settings};
use windows_sys::Win32::Foundation::*;
use windows_sys::Win32::Graphics::Gdi::*;
use windows_sys::Win32::System::DataExchange::*;
use windows_sys::Win32::System::Memory::*;
use windows_sys::Win32::System::Ole::CF_UNICODETEXT;
use windows_sys::Win32::UI::Controls::EM_SETLIMITTEXT;
use windows_sys::Win32::UI::HiDpi::GetDpiForWindow;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::*;
use windows_sys::Win32::UI::WindowsAndMessaging::*;

const HOTKEY_ID: i32 = 1;
/// lParam: Box<Picked>
const MSG_PICKED: u32 = WM_APP + 10;
/// wParam: the request's number, lParam: Box<Result<String, Failure>>
const MSG_ANSWER: u32 = WM_APP + 11;

const ID_SOURCE: i32 = 101;
const ID_RESULT: i32 = 102;
const ID_STATUS: i32 = 103;
const ID_SOURCE_LABEL: i32 = 104;
const ID_RESULT_LABEL: i32 = 105;
const ID_REWRITE: i32 = 110;
const ID_FIX: i32 = 111;
const ID_ENGLISH: i32 = 112;
const ID_CHINESE: i32 = 113;
const ID_REPLACE: i32 = 120;
const ID_COPY: i32 = 121;
const TASKS: [(i32, &str, Task); 4] = [
    (ID_REWRITE, "改寫通順(&R)", Task::Rewrite),
    (ID_FIX, "只改錯字(&F)", Task::Fix),
    (ID_ENGLISH, "翻成英文(&E)", Task::English),
    (ID_CHINESE, "翻成中文(&T)", Task::Chinese),
];

/// The window in front when the hotkey was pressed and what was selected there
struct Picked {
    target: HWND,
    selection: Option<Selection>,
}

#[derive(Default)]
struct State {
    host: isize,
    window: isize,
    font: isize,
    hotkey_ok: bool,
    /// a selection is being read
    picking: bool,
    target: isize,
    selection: Selection,
    /// counts requests; answers to earlier ones are dropped
    request: usize,
    /// dropping it cancels the request
    cancel: Option<tokio::sync::oneshot::Sender<()>>,
}

thread_local! {
    static STATE: RefCell<State> = RefCell::new(State::default());
}

/// Never held while a window function runs: those call the window procedures again
fn with<T>(f: impl FnOnce(&mut State) -> T) -> T {
    STATE.with(|s| f(&mut s.borrow_mut()))
}

fn window() -> HWND {
    with(|s| s.window) as HWND
}

pub fn run() {
    unsafe {
        let class = wide(claude::HOST_CLASS);
        let mut wc: WNDCLASSW = std::mem::zeroed();
        wc.lpfnWndProc = Some(host_proc);
        wc.lpszClassName = class.as_ptr();
        RegisterClassW(&wc);
        let main_class = wide("WimeClaudeWindow");
        wc.lpfnWndProc = Some(window_proc);
        wc.lpszClassName = main_class.as_ptr();
        wc.hCursor = LoadCursorW(null_mut(), IDC_ARROW);
        wc.hbrBackground = (COLOR_BTNFACE + 1) as usize as HBRUSH;
        RegisterClassW(&wc);
        let host = CreateWindowExW(
            0,
            class.as_ptr(),
            null(),
            0,
            0,
            0,
            0,
            0,
            HWND_MESSAGE,
            null_mut(),
            null_mut(),
            null(),
        );
        if host.is_null() {
            return;
        }
        with(|s| s.host = host as isize);
        register_hotkey(host);
        let mut msg: MSG = std::mem::zeroed();
        while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
            let window = window();
            if window.is_null() || IsDialogMessageW(window, &msg) == 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
    }
}

unsafe fn register_hotkey(host: HWND) {
    UnregisterHotKey(host, HOTKEY_ID);
    let (modifiers, key) = Settings::load().hotkey_codes();
    let ok = RegisterHotKey(host, HOTKEY_ID, modifiers | MOD_NOREPEAT, key) != 0;
    with(|s| s.hotkey_ok = ok);
}

unsafe extern "system" fn host_proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match msg {
        WM_HOTKEY => pick(hwnd),
        MSG_PICKED => {
            let picked = Box::from_raw(lp as *mut Picked);
            with(|s| s.picking = false);
            open(*picked);
        }
        claude::MSG_RELOAD => {
            if Settings::load().enabled {
                register_hotkey(hwnd);
            } else {
                PostQuitMessage(0);
            }
            return 1;
        }
        claude::MSG_STATUS => {
            return if with(|s| s.hotkey_ok) {
                claude::HOTKEY_OK as LRESULT
            } else {
                claude::HOTKEY_TAKEN as LRESULT
            };
        }
        _ => return DefWindowProcW(hwnd, msg, wp, lp),
    }
    0
}

/// The hotkey: read the selection, on another thread
unsafe fn pick(host: HWND) {
    let window = window();
    if !window.is_null() {
        SetForegroundWindow(window);
        return;
    }
    let target = GetForegroundWindow() as isize;
    if target == 0 || with(|s| std::mem::replace(&mut s.picking, true)) {
        return;
    }
    let host = host as isize;
    std::thread::spawn(move || {
        let picked = Box::new(Picked {
            target: target as HWND,
            selection: selection::read(api::MAX_INPUT),
        });
        PostMessageW(host as HWND, MSG_PICKED, 0, Box::into_raw(picked) as LPARAM);
    });
}

/// Line breaks as an edit control has them
fn to_edit(text: &str) -> String {
    text.replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\n', "\r\n")
}

unsafe fn item(id: i32) -> HWND {
    GetDlgItem(window(), id)
}

unsafe fn set_text(id: i32, text: &str) {
    SetWindowTextW(item(id), wide(text).as_ptr());
}

unsafe fn text_of(id: i32) -> String {
    let control = item(id);
    let mut buffer = vec![0u16; GetWindowTextLengthW(control) as usize + 1];
    let n = GetWindowTextW(control, buffer.as_mut_ptr(), buffer.len() as i32);
    String::from_utf16_lossy(&buffer[..n as usize])
}

unsafe fn enable(id: i32, on: bool) {
    EnableWindow(item(id), on as i32);
}

/// Shown, and read out by screen readers
unsafe fn status(text: &str) {
    set_text(ID_STATUS, text);
    use windows_sys::Win32::UI::Accessibility::NotifyWinEvent;
    NotifyWinEvent(
        EVENT_OBJECT_LIVEREGIONCHANGED,
        item(ID_STATUS),
        OBJID_CLIENT,
        0,
    );
}

unsafe fn control(class: &str, text: &str, style: u32, ex_style: u32, id: i32) {
    CreateWindowExW(
        ex_style,
        wide(class).as_ptr(),
        wide(text).as_ptr(),
        WS_CHILD | WS_VISIBLE | style,
        0,
        0,
        0,
        0,
        window(),
        id as usize as HMENU,
        null_mut(),
        null(),
    );
}

unsafe fn open(picked: Picked) {
    let selection = picked.selection.clone().unwrap_or_default();
    let hwnd = CreateWindowExW(
        WS_EX_CONTROLPARENT,
        wide("WimeClaudeWindow").as_ptr(),
        wide("WIME：Claude 改寫與翻譯").as_ptr(),
        WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
        CW_USEDEFAULT,
        CW_USEDEFAULT,
        0,
        0,
        null_mut(),
        null_mut(),
        null_mut(),
        null(),
    );
    if hwnd.is_null() {
        return;
    }
    with(|s| {
        s.window = hwnd as isize;
        s.target = picked.target as isize;
        s.selection = selection.clone();
    });
    let edit = WS_TABSTOP | WS_VSCROLL | (ES_MULTILINE | ES_WANTRETURN | ES_AUTOVSCROLL) as u32;
    // each edit is named by the text control before it
    control(
        "STATIC",
        "要處理的文字，按下面的按鈕才會送出(&S)",
        0,
        0,
        ID_SOURCE_LABEL,
    );
    control("EDIT", "", edit, WS_EX_CLIENTEDGE, ID_SOURCE);
    for (id, name, _) in TASKS {
        control("BUTTON", name, WS_TABSTOP, 0, id);
    }
    control("STATIC", "", 0x80 /* SS_NOPREFIX */, 0, ID_STATUS);
    control("STATIC", "結果，可以先修改(&U)", 0, 0, ID_RESULT_LABEL);
    control("EDIT", "", edit, WS_EX_CLIENTEDGE, ID_RESULT);
    control("BUTTON", "取代原文(&P)", WS_TABSTOP, 0, ID_REPLACE);
    control("BUTTON", "複製結果(&C)", WS_TABSTOP, 0, ID_COPY);
    control("BUTTON", "關閉", WS_TABSTOP, 0, IDCANCEL);
    for id in [ID_SOURCE, ID_RESULT] {
        SendMessageW(item(id), EM_SETLIMITTEXT, 200_000, 0);
    }
    enable(ID_REPLACE, false);
    enable(ID_COPY, false);
    set_text(ID_SOURCE, &to_edit(&selection.text));

    // on the monitor of the program it was called from
    let dpi = GetDpiForWindow(picked.target).max(96) as i32;
    let mut monitor: MONITORINFO = std::mem::zeroed();
    monitor.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
    GetMonitorInfoW(
        MonitorFromWindow(picked.target, MONITOR_DEFAULTTONEAREST),
        &mut monitor,
    );
    let area = monitor.rcWork;
    let width = (640 * dpi / 96).min(area.right - area.left);
    let height = (520 * dpi / 96).min(area.bottom - area.top);
    SetWindowPos(
        hwnd,
        null_mut(),
        area.left + (area.right - area.left - width) / 2,
        area.top + (area.bottom - area.top - height) / 2,
        width,
        height,
        SWP_NOZORDER,
    );
    set_font(hwnd);
    ShowWindow(hwnd, SW_SHOW);
    SetForegroundWindow(hwnd);
    SetFocus(item(if selection.text.is_empty() {
        ID_SOURCE
    } else {
        ID_REWRITE
    }));
    let settings = Settings::load();
    status(&if !claude::has_key() {
        "還沒有 API 金鑰，請先到輸入法設定頁的「Claude 改寫與翻譯」儲存。".to_string()
    } else if selection.password {
        "這是密碼欄位，WIME 不會讀取。".to_string()
    } else if selection.too_long {
        format!("選取的文字超過 {} 字，請分段處理。", api::MAX_INPUT)
    } else if selection.text.is_empty() {
        "沒有讀到選取的文字，可以直接貼在上面。".to_string()
    } else {
        let name = claude::MODELS
            .iter()
            .find(|m| m.0 == settings.model)
            .map_or("", |m| m.1);
        format!("要怎麼處理？（使用 {}）", name)
    });
}

unsafe fn set_font(hwnd: HWND) {
    let dpi = GetDpiForWindow(hwnd) as i32;
    let font = CreateFontW(
        -(11 * dpi / 72),
        0,
        0,
        0,
        FW_NORMAL as i32,
        0,
        0,
        0,
        DEFAULT_CHARSET as u32,
        OUT_DEFAULT_PRECIS as u32,
        CLIP_DEFAULT_PRECIS as u32,
        CLEARTYPE_QUALITY as u32,
        0,
        wide("Microsoft JhengHei UI").as_ptr(),
    );
    let old = with(|s| std::mem::replace(&mut s.font, font as isize));
    let mut child = GetWindow(hwnd, GW_CHILD);
    while !child.is_null() {
        SendMessageW(child, WM_SETFONT, font as WPARAM, 1);
        child = GetWindow(child, GW_HWNDNEXT);
    }
    if old != 0 {
        DeleteObject(old as HGDIOBJ);
    }
    layout(hwnd);
}

unsafe fn layout(hwnd: HWND) {
    let dpi = GetDpiForWindow(hwnd) as i32;
    let px = |n: i32| n * dpi / 96;
    let mut client: RECT = std::mem::zeroed();
    GetClientRect(hwnd, &mut client);
    let (gap, line, button) = (px(10), px(24), px(34));
    let width = client.right - 2 * gap;
    // two labels, the status (two lines), two rows of buttons, the rest for the edits
    let edits = (client.bottom - 2 * line - 2 * line - 2 * button - 7 * gap).max(px(80));
    let (first, second) = (edits * 2 / 5, edits - edits * 2 / 5);
    let place = |id: i32, x: i32, y: i32, w: i32, h: i32| {
        MoveWindow(GetDlgItem(hwnd, id), x, y, w, h, 1);
    };
    let mut y = gap;
    place(ID_SOURCE_LABEL, gap, y, width, line);
    y += line;
    place(ID_SOURCE, gap, y, width, first);
    y += first + gap;
    let w = (width - 3 * gap) / 4;
    for (i, (id, _, _)) in TASKS.iter().enumerate() {
        place(*id, gap + i as i32 * (w + gap), y, w, button);
    }
    y += button + gap;
    place(ID_STATUS, gap, y, width, 2 * line);
    y += 2 * line + gap;
    place(ID_RESULT_LABEL, gap, y, width, line);
    y += line;
    place(ID_RESULT, gap, y, width, second);
    y += second + gap;
    let w = (width - 2 * gap) / 3;
    for (i, id) in [ID_REPLACE, ID_COPY, IDCANCEL].into_iter().enumerate() {
        place(id, gap + i as i32 * (w + gap), y, w, button);
    }
}

unsafe extern "system" fn window_proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match msg {
        WM_COMMAND => {
            let id = (wp & 0xffff) as i32;
            if let Some((_, _, task)) = TASKS.iter().find(|t| t.0 == id) {
                start(hwnd, *task);
            } else if id == ID_REPLACE {
                replace(hwnd);
            } else if id == ID_COPY {
                let copied = copy(hwnd, &text_of(ID_RESULT));
                status(if copied { "已複製。" } else { COPY_FAILED });
            } else if id == IDCANCEL && !cancel() {
                DestroyWindow(hwnd);
            }
            0
        }
        MSG_ANSWER => {
            let answer = Box::from_raw(lp as *mut Result<String, Failure>);
            if with(|s| s.request) == wp {
                with(|s| s.cancel = None);
                show_answer(*answer);
            }
            0
        }
        WM_SIZE => {
            layout(hwnd);
            0
        }
        WM_GETMINMAXINFO => {
            let dpi = GetDpiForWindow(hwnd) as i32;
            let info = &mut *(lp as *mut MINMAXINFO);
            info.ptMinTrackSize = POINT {
                x: 480 * dpi / 96,
                y: 420 * dpi / 96,
            };
            0
        }
        WM_DPICHANGED => {
            let r = &*(lp as *const RECT);
            SetWindowPos(
                hwnd,
                null_mut(),
                r.left,
                r.top,
                r.right - r.left,
                r.bottom - r.top,
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
            set_font(hwnd);
            0
        }
        WM_CLOSE => {
            cancel();
            DestroyWindow(hwnd);
            0
        }
        WM_DESTROY => {
            let font = with(|s| {
                s.window = 0;
                s.request += 1;
                s.cancel = None;
                s.selection = Selection::default(); // the text is not kept
                std::mem::take(&mut s.font)
            });
            DeleteObject(font as HGDIOBJ);
            0
        }
        _ => DefWindowProcW(hwnd, msg, wp, lp),
    }
}

unsafe fn busy(on: bool) {
    for (id, _, _) in TASKS {
        enable(id, !on);
    }
}

/// Stop the request that runs, if any
unsafe fn cancel() -> bool {
    let running = with(|s| {
        s.request += 1;
        s.cancel.take().is_some()
    });
    if running {
        busy(false);
        SetFocus(item(ID_SOURCE));
        status("已取消。");
    }
    running
}

unsafe fn start(hwnd: HWND, task: Task) {
    let text = text_of(ID_SOURCE).replace("\r\n", "\n");
    if text.trim().is_empty() {
        status("上面還沒有文字。");
        SetFocus(item(ID_SOURCE));
        return;
    }
    if text.encode_utf16().count() > api::MAX_INPUT {
        status(&format!("文字超過 {} 字，請分段處理。", api::MAX_INPUT));
        return;
    }
    let Some(key) = claude::load_key() else {
        status("還沒有 API 金鑰，請先到輸入法設定頁的「Claude 改寫與翻譯」儲存。");
        return;
    };
    let (sender, cancelled) = tokio::sync::oneshot::channel::<()>();
    let number = with(|s| {
        s.request += 1;
        s.cancel = Some(sender);
        s.request
    });
    // the focus goes to the cancel button before the pressed one is disabled
    SetFocus(item(IDCANCEL));
    busy(true);
    enable(ID_REPLACE, false);
    enable(ID_COPY, false);
    set_text(ID_RESULT, "");
    status("Claude 處理中…按 Esc 可以取消。");
    let model = Settings::load().model;
    let hwnd = hwnd as isize;
    std::thread::spawn(move || {
        let answer = api::client(&key).and_then(|client| {
            block_on(async {
                tokio::select! {
                    answer = api::run(&client, &model, task, &text) => answer,
                    _ = cancelled => Err(Failure(String::new())),
                }
            })
        });
        let answer = Box::into_raw(Box::new(answer));
        if PostMessageW(hwnd as HWND, MSG_ANSWER, number, answer as LPARAM) == 0 {
            drop(Box::from_raw(answer)); // the window is gone
        }
    });
}

unsafe fn show_answer(answer: Result<String, Failure>) {
    busy(false);
    match answer {
        Ok(text) => {
            set_text(ID_RESULT, &to_edit(&text));
            let editable = with(|s| s.selection.editable && !s.selection.text.is_empty());
            enable(ID_REPLACE, editable);
            enable(ID_COPY, true);
            SetFocus(item(if editable { ID_REPLACE } else { ID_COPY }));
            status(if editable {
                "完成。請看過結果，再取代原文或複製。"
            } else {
                "完成。原本的地方不能直接取代，請複製後自行貼上。"
            });
        }
        Err(Failure(text)) => {
            SetFocus(item(ID_SOURCE));
            status(&text);
        }
    }
}

const COPY_FAILED: &str = "無法使用剪貼簿，請再試一次。";

unsafe fn copy(hwnd: HWND, text: &str) -> bool {
    let data = wide(text);
    // another program can have it open for a moment
    if !(0..10).any(|i| {
        if i > 0 {
            std::thread::sleep(std::time::Duration::from_millis(30));
        }
        OpenClipboard(hwnd) != 0
    }) {
        return false;
    }
    EmptyClipboard();
    let memory = GlobalAlloc(GMEM_MOVEABLE, data.len() * 2);
    let mut ok = false;
    if !memory.is_null() {
        let target = GlobalLock(memory) as *mut u16;
        if !target.is_null() {
            std::ptr::copy_nonoverlapping(data.as_ptr(), target, data.len());
            GlobalUnlock(memory);
            ok = !SetClipboardData(CF_UNICODETEXT as u32, memory).is_null();
        }
        if !ok {
            GlobalFree(memory);
        }
    }
    CloseClipboard();
    ok
}

/// Go back to the program and paste over the text, if it is still selected there
unsafe fn replace(hwnd: HWND) {
    let (target, expected) = with(|s| (s.target as HWND, s.selection.text.clone()));
    if !copy(hwnd, &text_of(ID_RESULT)) {
        status(COPY_FAILED);
        return;
    }
    ShowWindow(hwnd, SW_HIDE);
    if IsWindow(target) != 0 {
        SetForegroundWindow(target);
    }
    let wait = || std::thread::sleep(std::time::Duration::from_millis(60));
    // the program needs a moment to put the focus back
    let ready = (0..12).any(|_| {
        wait();
        GetForegroundWindow() == target
            && selection::read(api::MAX_INPUT).is_some_and(|s| s.editable && s.text == expected)
    });
    // a held Ctrl, Alt, Shift or Windows key would make it another shortcut
    let released = || {
        [VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN]
            .iter()
            .all(|k| GetAsyncKeyState(*k as i32) >= 0)
    };
    if ready
        && (0..30).any(|_| {
            released() || {
                wait();
                false
            }
        })
        && GetForegroundWindow() == target
    {
        let key = |vk: u16, flags: u32| {
            let mut input: INPUT = std::mem::zeroed();
            input.r#type = INPUT_KEYBOARD;
            input.Anonymous.ki.wVk = vk;
            input.Anonymous.ki.dwFlags = flags;
            input
        };
        let keys = [
            key(VK_CONTROL, 0),
            key(b'V' as u16, 0),
            key(b'V' as u16, KEYEVENTF_KEYUP),
            key(VK_CONTROL, KEYEVENTF_KEYUP),
        ];
        let size = std::mem::size_of::<INPUT>() as i32;
        if SendInput(keys.len() as u32, keys.as_ptr(), size) == keys.len() as u32 {
            DestroyWindow(hwnd);
            return;
        }
    }
    ShowWindow(hwnd, SW_SHOW);
    SetForegroundWindow(hwnd);
    status("原本的文字已經沒有選取，沒有取代。結果已經複製，請自行貼上。");
}
