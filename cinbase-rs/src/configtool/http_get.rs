//! An HTTPS GET (WinHTTP: Windows' own proxy settings and certificate checks)
//! and SHA-256 (CNG), for update.rs.

use std::ffi::c_void;
use std::ptr::{null, null_mut};
use windows_sys::Win32::Foundation::GetLastError;
use windows_sys::Win32::Networking::WinHttp::*;
use windows_sys::Win32::Security::Cryptography::*;

struct Handle(*mut c_void);

impl Handle {
    fn new(handle: *mut c_void, what: &str) -> Result<Handle, String> {
        if handle.is_null() {
            Err(last_error(what))
        } else {
            Ok(Handle(handle))
        }
    }
}

impl Drop for Handle {
    fn drop(&mut self) {
        unsafe { WinHttpCloseHandle(self.0) };
    }
}

fn last_error(what: &str) -> String {
    format!("{} error {}", what, unsafe { GetLastError() })
}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

/// GET an https:// address and hand the body to `sink` in pieces. Redirects are
/// followed (never to http), anything but 200 is an error, and so is a body of
/// more than `limit` bytes.
pub fn get(
    url: &str,
    limit: u64,
    sink: &mut dyn FnMut(&[u8]) -> Result<(), String>,
) -> Result<(), String> {
    let (host, path) = url
        .strip_prefix("https://")
        .and_then(|rest| rest.find('/').map(|i| rest.split_at(i)))
        .ok_or("not an https address")?;
    let ok = |result: i32, what: &str| {
        if result != 0 {
            Ok(())
        } else {
            Err(last_error(what))
        }
    };
    unsafe {
        let session = Handle::new(
            WinHttpOpen(
                wide("WIME").as_ptr(),
                WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                null(),
                null(),
                0,
            ),
            "WinHttpOpen",
        )?;
        // resolve, connect, send, receive (each wait, not the whole transfer)
        ok(
            WinHttpSetTimeouts(session.0, 10_000, 10_000, 15_000, 30_000),
            "WinHttpSetTimeouts",
        )?;
        let connection = Handle::new(
            WinHttpConnect(session.0, wide(host).as_ptr(), 443, 0),
            "WinHttpConnect",
        )?;
        let request = Handle::new(
            WinHttpOpenRequest(
                connection.0,
                wide("GET").as_ptr(),
                wide(path).as_ptr(),
                null(),
                null(),
                null(),
                WINHTTP_FLAG_SECURE,
            ),
            "WinHttpOpenRequest",
        )?;
        ok(
            WinHttpSendRequest(request.0, null(), 0, null(), 0, 0, 0),
            "WinHttpSendRequest",
        )?;
        ok(
            WinHttpReceiveResponse(request.0, null_mut()),
            "WinHttpReceiveResponse",
        )?;
        let (mut status, mut size) = (0u32, 4u32);
        ok(
            WinHttpQueryHeaders(
                request.0,
                WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                null(),
                &mut status as *mut u32 as *mut c_void,
                &mut size,
                null_mut(),
            ),
            "WinHttpQueryHeaders",
        )?;
        if status != 200 {
            return Err(format!("HTTP status {}", status));
        }
        let mut buffer = vec![0u8; 1 << 16];
        let mut total = 0u64;
        loop {
            let mut n = 0u32;
            ok(
                WinHttpReadData(
                    request.0,
                    buffer.as_mut_ptr() as *mut c_void,
                    buffer.len() as u32,
                    &mut n,
                ),
                "WinHttpReadData",
            )?;
            if n == 0 {
                return Ok(());
            }
            total += n as u64;
            if total > limit {
                return Err("larger than expected".into());
            }
            sink(&buffer[..n as usize])?;
        }
    }
}

pub struct Sha256(BCRYPT_HASH_HANDLE);

impl Sha256 {
    pub fn new() -> Result<Sha256, String> {
        let mut handle = null_mut();
        let status = unsafe {
            BCryptCreateHash(
                BCRYPT_SHA256_ALG_HANDLE,
                &mut handle,
                null_mut(),
                0,
                null(),
                0,
                0,
            )
        };
        if status == 0 {
            Ok(Sha256(handle))
        } else {
            Err(format!("BCryptCreateHash error {:#x}", status))
        }
    }

    pub fn update(&mut self, data: &[u8]) -> Result<(), String> {
        match unsafe { BCryptHashData(self.0, data.as_ptr(), data.len() as u32, 0) } {
            0 => Ok(()),
            status => Err(format!("BCryptHashData error {:#x}", status)),
        }
    }

    /// The hash in lower-case hexadecimal
    pub fn finish(self) -> Result<String, String> {
        let mut out = [0u8; 32];
        match unsafe { BCryptFinishHash(self.0, out.as_mut_ptr(), 32, 0) } {
            0 => Ok(out.iter().map(|b| format!("{:02x}", b)).collect()),
            status => Err(format!("BCryptFinishHash error {:#x}", status)),
        }
    }
}

impl Drop for Sha256 {
    fn drop(&mut self) {
        unsafe { BCryptDestroyHash(self.0) };
    }
}
