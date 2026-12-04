//! A user dictionary (chewing.dat) is read once in a throwaway process before
//! libchewing reads it in this one.
//!
//! libchewing 0.13.1 trusts the file: a damaged or crafted chewing.dat makes it
//! panic (an invalid syllable is unwrap()ed) or loop until memory runs out (a
//! trie node pointing back at an ancestor), both inside chewing_new3. Through
//! the C API a panic aborts the process, and running out of memory cannot be
//! caught at all, so a bad file used to take down the settings tool on import,
//! or the backend -- 大易, 酷倉 and 注音 with it -- every time 新酷音 started.
//! Found by the user_dictionary fuzz target (fuzz/regressions/user_dictionary).
//! The libchewing submodule now carries a fix for those two (the
//! wime/v0.13.1-trie-fix branch of omni624562/libchewing, sent upstream); this
//! check stays for whatever else a damaged file can do to it.
//!
//! check_dictionary() runs `wime-cinbase.exe --check-chewing-dict <file> <syspath>`
//! (run_check below): that process caps its own memory and lets libchewing read
//! the file. If it crashes, runs out of memory or does not finish in time, the
//! file is damaged and the caller treats it like any unreadable dictionary. A
//! file libchewing merely refuses (an ordinary error) is left to the caller,
//! whose own attempt reports that error as before.

use super::userdict::{count_phrases, DictError};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, Instant};

/// wime-cinbase.exe's argument for the check (main.rs).
pub const CHECK_ARG: &str = "--check-chewing-dict";
/// What the check may use: libchewing reads a big dictionary in well under 64 MB.
const MEMORY_LIMIT: usize = 256 * 1024 * 1024;
const TIMEOUT: Duration = Duration::from_secs(10);
/// run_check's exit code when libchewing refused the file without crashing.
const EXIT_REFUSED: i32 = 2;

/// The process that runs the check: wime-cinbase.exe next to this program
/// (wime-config.exe lives in the same folder), or WIME_CINBASE_EXE.
fn checker_exe() -> Option<PathBuf> {
    let sibling = std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(|dir| dir.join("wime-cinbase.exe")));
    sibling.filter(|p| p.is_file()).or_else(|| {
        std::env::var_os("WIME_CINBASE_EXE")
            .map(PathBuf::from)
            .filter(|p| p.is_file())
    })
}

/// Ok unless reading `path` would crash or hang libchewing. Checked once per
/// file and process: what libchewing writes itself is sound, and an imported
/// file is checked before it replaces the dictionary (import_user_dictionary).
/// Without wime-cinbase.exe (unit tests, the fuzz targets) nothing is checked.
pub fn check_dictionary(path: &Path, syspath: &str) -> Result<(), DictError> {
    static CHECKED: Mutex<Option<HashMap<PathBuf, Result<(), DictError>>>> = Mutex::new(None);
    let empty = std::fs::metadata(path)
        .map(|m| m.len() == 0)
        .unwrap_or(true);
    if empty {
        return Ok(()); // libchewing starts a new dictionary
    }
    let key = std::path::absolute(path).unwrap_or_else(|_| path.to_path_buf());
    if let Some(result) = CHECKED
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .get_or_insert_with(HashMap::new)
        .get(&key)
    {
        return result.clone();
    }
    let Some(exe) = checker_exe() else {
        return Ok(());
    };
    let result = run_checker(&exe, &key, syspath);
    if let Err(e) = &result {
        eprintln!("chewing: {}", e);
    }
    CHECKED
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .get_or_insert_with(HashMap::new)
        .insert(key, result.clone());
    result
}

fn run_checker(exe: &Path, path: &Path, syspath: &str) -> Result<(), DictError> {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let mut child = std::process::Command::new(exe)
        .arg(CHECK_ARG)
        .arg(path)
        .arg(syspath)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        // cannot check (should not happen): read it as before
        .map_err(|e| eprintln!("chewing: cannot check {}: {}", path.display(), e))
        .ok();
    let Some(child) = child.as_mut() else {
        return Ok(());
    };
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                return match status.code() {
                    Some(0) | Some(EXIT_REFUSED) => Ok(()),
                    code => Err(format!(
                        "{} is damaged: libchewing crashed reading it (exit code {:#x})",
                        path.display(),
                        code.unwrap_or(-1) as u32
                    )),
                };
            }
            Ok(None) if started.elapsed() < TIMEOUT => {
                std::thread::sleep(Duration::from_millis(10))
            }
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!(
                    "{} is damaged: libchewing did not finish reading it",
                    path.display()
                ));
            }
        }
    }
}

/// wime-cinbase.exe --check-chewing-dict <file> <syspath>: 0 when libchewing
/// reads the file, EXIT_REFUSED when it refuses it; a crash, or running out of
/// the memory allowed, ends the process otherwise.
pub fn run_check(path: &Path, syspath: &str) -> i32 {
    limit_own_memory(MEMORY_LIMIT);
    if crate::env::test_mode() {
        simulate_failure(path);
    }
    match count_phrases(path, syspath) {
        Ok(_) => 0,
        Err(_) => EXIT_REFUSED,
    }
}

/// WIME_TEST_MODE only: files that fail the check the ways libchewing 0.13.1
/// did on damaged dictionaries (the fixed libchewing reads those files now, so
/// tests/test_chewing_damaged_dictionary.py needs its own failures).
fn simulate_failure(path: &Path) {
    use std::io::Read;
    let mut head = [0u8; 16];
    let n = std::fs::File::open(path)
        .and_then(|mut f| f.read(&mut head))
        .unwrap_or(0);
    match &head[..n] {
        b"WIME-TEST-CRASH\n" => std::process::abort(),
        b"WIME-TEST-HANG\n\n" => loop {
            std::thread::sleep(Duration::from_secs(1));
        },
        b"WIME-TEST-OOM\n\n\n" => {
            let mut hog: Vec<Vec<u8>> = Vec::new();
            loop {
                hog.push(vec![1u8; 16 * 1024 * 1024]);
            }
        }
        _ => {}
    }
}

/// Puts this process in a job of its own that allows it `bytes` of memory.
fn limit_own_memory(bytes: usize) {
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION, JOB_OBJECT_LIMIT_PROCESS_MEMORY,
    };
    use windows_sys::Win32::System::Threading::GetCurrentProcess;
    unsafe {
        let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            return;
        }
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        info.BasicLimitInformation.LimitFlags =
            JOB_OBJECT_LIMIT_PROCESS_MEMORY | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION;
        info.ProcessMemoryLimit = bytes;
        SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const std::ffi::c_void,
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        AssignProcessToJobObject(job, GetCurrentProcess());
        // the job handle stays open for the life of the process
    }
}
