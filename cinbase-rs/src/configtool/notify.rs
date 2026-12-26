//! A Windows notification from a program without a window (update.rs): an icon in
//! the notification area with a message. Clicking either one is the answer.

use std::path::Path;
use std::ptr::{null, null_mut};
use windows_sys::Win32::Foundation::{HWND, LPARAM, LRESULT, WPARAM};
use windows_sys::Win32::UI::Shell::*;
use windows_sys::Win32::UI::WindowsAndMessaging::*;

const CALLBACK: u32 = WM_APP + 1;
/// How long the icon stays when nobody clicks
const STAY_MS: u32 = 30 * 60 * 1000;

unsafe extern "system" fn window_proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match msg {
        CALLBACK if matches!(lp as u32, NIN_BALLOONUSERCLICK | WM_LBUTTONUP) => {
            PostQuitMessage(1);
            0
        }
        WM_TIMER | WM_ENDSESSION => {
            PostQuitMessage(0);
            0
        }
        _ => DefWindowProcW(hwnd, msg, wp, lp),
    }
}

/// `text` cut to fit, with the zero at its end
fn fixed<const N: usize>(text: &str) -> [u16; N] {
    let mut out = [0; N];
    for (to, from) in out[..N - 1].iter_mut().zip(text.encode_utf16()) {
        *to = from;
    }
    out
}

/// Show it and wait; true when the user clicked.
pub fn show(title: &str, text: &str, icon: &Path) -> bool {
    use std::os::windows::ffi::OsStrExt;
    let class: Vec<u16> = "WimeUpdateNotice\0".encode_utf16().collect();
    let icon: Vec<u16> = icon.as_os_str().encode_wide().chain(Some(0)).collect();
    unsafe {
        let mut wc: WNDCLASSW = std::mem::zeroed();
        wc.lpfnWndProc = Some(window_proc);
        wc.lpszClassName = class.as_ptr();
        RegisterClassW(&wc);
        // a hidden top-level window (a message-only one gets no WM_ENDSESSION)
        let hwnd = CreateWindowExW(
            0,
            class.as_ptr(),
            class.as_ptr(),
            WS_POPUP,
            0,
            0,
            0,
            0,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        if hwnd.is_null() {
            return false;
        }
        let mut data: NOTIFYICONDATAW = std::mem::zeroed();
        data.cbSize = std::mem::size_of::<NOTIFYICONDATAW>() as u32;
        data.hWnd = hwnd;
        data.uID = 1;
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_INFO;
        data.uCallbackMessage = CALLBACK;
        data.hIcon = LoadImageW(
            null_mut(),
            icon.as_ptr(),
            IMAGE_ICON,
            0,
            0,
            LR_LOADFROMFILE | LR_DEFAULTSIZE,
        ) as HICON;
        if data.hIcon.is_null() {
            data.hIcon = LoadIconW(null_mut(), IDI_INFORMATION);
        }
        data.szTip = fixed(title);
        data.szInfoTitle = fixed(title);
        data.szInfo = fixed(text);
        // not during a presentation, a full-screen game or the first hour after setup
        data.dwInfoFlags = NIIF_USER | NIIF_LARGE_ICON | NIIF_RESPECT_QUIET_TIME;
        data.hBalloonIcon = data.hIcon;
        if Shell_NotifyIconW(NIM_ADD, &data) == 0 {
            return false;
        }
        SetTimer(hwnd, 1, STAY_MS, None);
        let mut msg: MSG = std::mem::zeroed();
        while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
            DispatchMessageW(&msg);
        }
        Shell_NotifyIconW(NIM_DELETE, &data);
        msg.wParam == 1
    }
}
