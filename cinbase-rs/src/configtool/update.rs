//! 檢查更新: newer versions from the project's GitHub releases. Not in the
//! Python reference tools; both settings tools serve it (server.rs):
//!
//! - GET /update          the page (update.html, compiled in)
//! - GET /update_state    {"installed", "auto", "state", ...} (see `State`)
//! - POST /update_check   look for a newer version (in the background)
//! - POST /update_install download it, check it, open the installer
//! - POST /update_auto    {"auto": bool}: the daily check on or off (off by default)
//!
//! `wime-config.exe update-check`, started by PIMELauncher a few minutes after
//! logon and every few hours, is the daily check: with it switched off it ends at
//! once, without any connection. It only shows a notification, once per version.
//!
//! What is downloaded: the asset with the exact name of this edition's installer,
//! from this project's release address, over HTTPS, and only if GitHub lists a
//! SHA-256 for it that the file matches. The file is checked again through a
//! handle that keeps others from writing to it until the installer has started.
//! The installer is not signed yet, so this trusts the GitHub account; installing
//! always takes the user's click here and Windows' own permission prompt.

use super::assets::Assets;
use super::http_get;
use super::server::{log, HandlerResult, HttpError, Request, Response, TEST_LAUNCH_ENV};
use super::{built_in_page, pyjson, save_text_file};
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

const PAGE: &str = include_str!("update.html");
const RELEASES: &str = "https://api.github.com/repos/omni624562/WIME/releases?per_page=10";
const DOWNLOADS: &str = "https://github.com/omni624562/WIME/releases/download/";
const MAX_LIST: u64 = 4 << 20;
const MAX_INSTALLER: u64 = 100 << 20;
/// The launcher asks more often; a little under a day, so that it stays daily
const CHECK_EVERY: f64 = 20.0 * 3600.0;
/// Tests only, and only when nothing can be started (WIME_CONFIG_TEST_LAUNCH=print):
/// a folder with releases.json and the installers, instead of GitHub
pub const TEST_FEED_ENV: &str = "WIME_UPDATE_TEST_FEED";

// ---------------------------------------------------------------------------
// versions

/// "1.3.0-beta32" -> ([1, 3, 0], (0, "beta", 32)); a final version sorts after
/// its pre-releases.
type Version = ([u32; 3], (u8, String, u32));

fn parse_version(text: &str) -> Option<Version> {
    let (numbers, pre) = match text.split_once('-') {
        Some((n, p)) => (n, Some(p)),
        None => (text, None),
    };
    let mut parts = numbers.split('.').map(|n| n.parse::<u32>().ok());
    let numbers = [parts.next()??, parts.next()??, parts.next()??];
    if parts.next().is_some() {
        return None;
    }
    let pre = match pre {
        None => (1, String::new(), 0),
        Some(p) => {
            let word = p.trim_end_matches(|c: char| c.is_ascii_digit());
            if word.is_empty() || !word.chars().all(|c| c.is_ascii_alphabetic()) {
                return None;
            }
            (0, word.to_string(), p[word.len()..].parse().unwrap_or(0))
        }
    };
    Some((numbers, pre))
}

#[derive(Debug, Clone, PartialEq)]
struct Release {
    version: String,
    file: String,
    size: u64,
    sha256: String,
}

fn installer_name(version: &str) -> String {
    format!("WIME-{}-dayi-chewing-checj-setup.exe", version)
}

/// The newest release above `installed` whose installer can be checked.
fn newer_release(list: &Value, installed: &str) -> Option<Release> {
    let installed = parse_version(installed)?;
    list.as_array()?
        .iter()
        .filter(|r| r["draft"].as_bool() != Some(true))
        .filter_map(|r| {
            let version = r["tag_name"].as_str()?.strip_prefix('v')?;
            let parsed = parse_version(version)?;
            let file = installer_name(version);
            let asset = r["assets"]
                .as_array()?
                .iter()
                .find(|a| a["name"].as_str() == Some(&file))?;
            let url = format!("{}v{}/{}", DOWNLOADS, version, file);
            let sha256 = asset["digest"].as_str()?.strip_prefix("sha256:")?;
            let size = asset["size"].as_u64()?;
            (asset["browser_download_url"].as_str() == Some(&url)
                && sha256.len() == 64
                && sha256.bytes().all(|b| b.is_ascii_hexdigit())
                && (1..=MAX_INSTALLER).contains(&size))
            .then(|| {
                let release = Release {
                    version: version.to_string(),
                    file,
                    size,
                    sha256: sha256.to_ascii_lowercase(),
                };
                (parsed, release)
            })
        })
        .filter(|(version, _)| *version > installed)
        .max_by(|a, b| a.0.cmp(&b.0))
        .map(|(_, release)| release)
}

fn installed_version(assets: &Assets) -> String {
    std::fs::read_to_string(assets.version_dir().join("version.txt"))
        .unwrap_or_default()
        .trim()
        .to_string()
}

// ---------------------------------------------------------------------------
// what is remembered: %APPDATA%\PIME\update.json

/// %APPDATA%\PIME or %LOCALAPPDATA%\PIME
fn pime_dir(variable: &str) -> PathBuf {
    PathBuf::from(std::env::var_os(variable).unwrap_or_default()).join("PIME")
}

fn settings_path() -> PathBuf {
    pime_dir("APPDATA").join("update.json")
}

fn load_settings(path: &Path) -> Value {
    std::fs::read(path)
        .ok()
        .and_then(|data| serde_json::from_slice::<Value>(&data).ok())
        .filter(Value::is_object)
        .unwrap_or_else(|| json!({}))
}

fn change_settings(path: &Path, key: &str, value: Value) -> std::io::Result<()> {
    let mut settings = load_settings(path);
    settings[key] = value;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    save_text_file(path, &pyjson::dumps_indent(&settings, 4, true), false)
}

fn auto(settings: &Value) -> bool {
    settings["auto"].as_bool() == Some(true)
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

/// Whether the daily check is due (also after the clock was set back)
fn due(settings: &Value, now: f64) -> bool {
    let last = settings["checked"].as_f64().unwrap_or(0.0);
    !(0.0..CHECK_EVERY).contains(&(now - last))
}

// ---------------------------------------------------------------------------
// getting it

/// Nothing is started or shown, only printed (the tests)
fn test_mode() -> bool {
    std::env::var(TEST_LAUNCH_ENV).is_ok_and(|v| v == "print")
}

fn test_feed() -> Option<PathBuf> {
    test_mode()
        .then(|| std::env::var_os(TEST_FEED_ENV).map(PathBuf::from))
        .flatten()
}

fn find_newer(assets: &Assets) -> Result<Option<Release>, String> {
    let mut body = Vec::new();
    match test_feed() {
        Some(dir) => {
            body = std::fs::read(dir.join("releases.json")).map_err(|e| e.to_string())?;
        }
        None => http_get::get(RELEASES, MAX_LIST, &mut |data| {
            body.extend_from_slice(data);
            Ok(())
        })?,
    }
    let list: Value = serde_json::from_slice(&body).map_err(|e| e.to_string())?;
    if !list.is_array() {
        return Err("the list of releases is not a list".into());
    }
    Ok(newer_release(&list, &installed_version(assets)))
}

fn sha256_of(file: &mut std::fs::File) -> Result<String, String> {
    let mut hash = http_get::Sha256::new()?;
    let mut buffer = vec![0u8; 1 << 16];
    loop {
        let n = file.read(&mut buffer).map_err(|e| e.to_string())?;
        if n == 0 {
            return hash.finish();
        }
        hash.update(&buffer[..n])?;
    }
}

/// Download to %LOCALAPPDATA%\PIME\update; `progress` gets the bytes so far.
fn download(release: &Release, progress: &mut dyn FnMut(u64)) -> Result<PathBuf, String> {
    let dir = pime_dir("LOCALAPPDATA").join("update");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    // installers of earlier updates; one that is still running stays
    for entry in std::fs::read_dir(&dir).into_iter().flatten().flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if name.starts_with("WIME-") && name.ends_with("-setup.exe") {
            let _ = std::fs::remove_file(entry.path());
        }
    }
    let target = dir.join(&release.file);
    let mut file = std::fs::File::create(&target).map_err(|e| e.to_string())?;
    let mut done = 0u64;
    let mut write = |data: &[u8]| -> Result<(), String> {
        file.write_all(data).map_err(|e| e.to_string())?;
        done += data.len() as u64;
        progress(done);
        Ok(())
    };
    let result = match test_feed() {
        Some(feed) => std::fs::read(feed.join(&release.file))
            .map_err(|e| e.to_string())
            .and_then(|data| write(&data)),
        None => http_get::get(
            &format!("{}v{}/{}", DOWNLOADS, release.version, release.file),
            release.size,
            &mut write,
        ),
    }
    .and_then(|()| file.sync_all().map_err(|e| e.to_string()));
    drop(file);
    if let Err(e) = result {
        let _ = std::fs::remove_file(&target);
        return Err(e);
    }
    Ok(target)
}

/// Check the file and start it. The handle allows reading only, so the file that
/// was checked is the file that starts.
fn check_and_start(path: &Path, sha256: &str) -> Result<(), Failure> {
    use std::os::windows::fs::OpenOptionsExt;
    const FILE_SHARE_READ: u32 = 1;
    let mut file = std::fs::OpenOptions::new()
        .read(true)
        .share_mode(FILE_SHARE_READ)
        .open(path)
        .map_err(|e| Failure::Download(e.to_string()))?;
    let actual = sha256_of(&mut file).map_err(Failure::Download)?;
    if actual != sha256 {
        drop(file);
        let _ = std::fs::remove_file(path);
        return Err(Failure::Mismatch);
    }
    if test_mode() {
        println!("RUN {}", path.display());
        let _ = std::io::stdout().flush();
        return Ok(());
    }
    run_elevated(path)
}

fn wide(text: &std::ffi::OsStr) -> Vec<u16> {
    use std::os::windows::ffi::OsStrExt;
    text.encode_wide().chain(std::iter::once(0)).collect()
}

fn run_elevated(path: &Path) -> Result<(), Failure> {
    use windows_sys::Win32::Foundation::{GetLastError, ERROR_CANCELLED};
    use windows_sys::Win32::UI::Shell::{ShellExecuteExW, SEE_MASK_NOASYNC, SHELLEXECUTEINFOW};
    use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
    let verb = wide(std::ffi::OsStr::new("runas"));
    let file = wide(path.as_os_str());
    let mut info: SHELLEXECUTEINFOW = unsafe { std::mem::zeroed() };
    info.cbSize = std::mem::size_of::<SHELLEXECUTEINFOW>() as u32;
    info.fMask = SEE_MASK_NOASYNC;
    info.lpVerb = verb.as_ptr();
    info.lpFile = file.as_ptr();
    info.nShow = SW_SHOWNORMAL;
    if unsafe { ShellExecuteExW(&mut info) } != 0 {
        return Ok(());
    }
    match unsafe { GetLastError() } {
        ERROR_CANCELLED => Err(Failure::Cancelled),
        code => Err(Failure::Start(format!("ShellExecuteEx error {}", code))),
    }
}

// ---------------------------------------------------------------------------
// the page

#[derive(Debug)]
enum Failure {
    /// GitHub could not be asked
    Check(String),
    Download(String),
    /// not the file GitHub lists
    Mismatch,
    /// the user said no to Windows' permission prompt
    Cancelled,
    Start(String),
}

impl Failure {
    fn name(&self) -> &'static str {
        match self {
            Failure::Check(_) => "check",
            Failure::Download(_) => "download",
            Failure::Mismatch => "mismatch",
            Failure::Cancelled => "cancelled",
            Failure::Start(_) => "start",
        }
    }
}

enum State {
    Idle,
    Checking,
    Current,
    Available,
    Downloading(u64),
    /// the installer (or Windows' permission prompt) is about to show
    Starting,
    Started,
    Failed(&'static str),
}

struct Job {
    state: State,
    release: Option<Release>,
}

/// One process serves one user, so one job at a time
static JOB: Mutex<Job> = Mutex::new(Job {
    state: State::Idle,
    release: None,
});

fn job() -> std::sync::MutexGuard<'static, Job> {
    JOB.lock().unwrap_or_else(|e| e.into_inner())
}

fn set_state(state: State) {
    job().state = state;
}

fn fail(failure: Failure) {
    log(&format!("update: {:?}", failure));
    set_state(State::Failed(failure.name()));
}

fn state_json(assets: &Assets) -> Value {
    let job = job();
    let (state, percent, error) = match &job.state {
        State::Idle => ("idle", None, None),
        State::Checking => ("checking", None, None),
        State::Current => ("current", None, None),
        State::Available => ("available", None, None),
        State::Downloading(done) => {
            let size = job.release.as_ref().map_or(1, |r| r.size.max(1));
            ("downloading", Some((done * 100 / size).min(100)), None)
        }
        State::Starting => ("starting", None, None),
        State::Started => ("started", None, None),
        State::Failed(error) => ("failed", None, Some(*error)),
    };
    json!({
        "installed": installed_version(assets),
        "auto": auto(&load_settings(&settings_path())),
        "state": state,
        "percent": percent,
        "error": error,
        "version": job.release.as_ref().map(|r| &r.version),
        "size": job.release.as_ref().map(|r| r.size),
    })
}

fn busy(state: &State) -> bool {
    matches!(
        state,
        State::Checking | State::Downloading(_) | State::Starting
    )
}

/// The page asks for the state while a job runs, which keeps the tool alive.
pub fn handle(
    name: &'static str,
    method: &str,
    request: &Request,
    assets: &Assets,
    main_page: &str,
) -> HandlerResult {
    match (name, method) {
        ("update", "GET") => return Ok(built_in_page(PAGE, main_page)),
        ("update_state", "GET") => {}
        ("update_check", "POST") => {
            let mut job = job();
            if !busy(&job.state) {
                job.state = State::Checking;
                job.release = None;
                drop(job);
                let assets = assets.clone();
                std::thread::spawn(move || match find_newer(&assets) {
                    Ok(release) => {
                        let mut job = self::job();
                        job.state = if release.is_some() {
                            State::Available
                        } else {
                            State::Current
                        };
                        job.release = release;
                    }
                    Err(e) => fail(Failure::Check(e)),
                });
            }
        }
        ("update_install", "POST") => {
            let mut job = job();
            let release = job.release.clone().ok_or(HttpError::status(409))?;
            if !busy(&job.state) {
                job.state = State::Downloading(0);
                drop(job);
                std::thread::spawn(move || {
                    let mut progress = |done| set_state(State::Downloading(done));
                    let result = download(&release, &mut progress)
                        .map_err(Failure::Download)
                        .and_then(|path| {
                            set_state(State::Starting);
                            check_and_start(&path, &release.sha256)
                        });
                    match result {
                        Ok(()) => set_state(State::Started),
                        Err(failure) => fail(failure),
                    }
                });
            }
        }
        ("update_auto", "POST") => {
            let data = pyjson::loads(&request.body).map_err(HttpError::Internal)?;
            let on = data["auto"].as_bool().ok_or(HttpError::status(400))?;
            change_settings(&settings_path(), "auto", Value::Bool(on))
                .map_err(|e| HttpError::Internal(e.to_string()))?;
        }
        _ => return Err(HttpError::status(405)),
    }
    let mut response = Response::new();
    response.write_json(&state_json(assets));
    Ok(response)
}

// ---------------------------------------------------------------------------
// the daily check

/// `wime-config.exe update-check`
pub fn daily_check() -> i32 {
    let path = settings_path();
    let settings = load_settings(&path);
    if !auto(&settings) || !due(&settings, now()) {
        return 0;
    }
    let assets = Assets::from_env();
    let release = match find_newer(&assets) {
        Ok(release) => release,
        Err(e) => {
            log(&format!("update-check: {}", e)); // the launcher tries again in a few hours
            return 1;
        }
    };
    let mut saved = change_settings(&path, "checked", json!(now()));
    let Some(release) = release else { return 0 };
    if settings["notified"].as_str() == Some(&release.version) {
        return 0;
    }
    saved = saved.and_then(|()| change_settings(&path, "notified", json!(release.version)));
    if let Err(e) = saved {
        // it could not be remembered: better no notification than one every few hours
        log(&format!("update-check: {}", e));
        return 1;
    }
    let ime = ["chedayi", "checj", "chephonetic", "chewing"]
        .into_iter()
        .find(|ime| assets.ime_dir(ime).is_dir())
        .unwrap_or("chedayi");
    if test_mode() {
        println!("NOTIFY {} {}", release.version, ime);
        return 0;
    }
    if super::notify::show(
        &format!("WIME {} 可以更新了", release.version),
        "按這裡查看並安裝。",
        &assets.ime_dir(ime).join("icon.ico"),
    ) {
        let started = std::env::current_exe().and_then(|exe| {
            std::process::Command::new(exe)
                .args(["update", ime])
                .spawn()
        });
        if let Err(e) = started {
            log(&format!("update-check: {}", e));
        }
    }
    0
}

#[cfg(test)]
mod tests {
    use super::*;

    fn release(version: &str, change: impl Fn(&mut Value)) -> Value {
        let file = installer_name(version);
        let mut r = json!({"tag_name": format!("v{}", version), "draft": false, "prerelease": true,
            "assets": [{"name": file, "size": 1000, "digest": format!("sha256:{}", "a".repeat(64)),
                "browser_download_url": format!("{}v{}/{}", DOWNLOADS, version, file)}]});
        change(&mut r);
        r
    }

    fn found(list: Vec<Value>, installed: &str) -> Option<String> {
        newer_release(&Value::Array(list), installed).map(|r| r.version)
    }

    #[test]
    fn versions_are_ordered() {
        let sorted = [
            "1.2.9",
            "1.3.0-alpha9",
            "1.3.0-beta9",
            "1.3.0-beta32",
            "1.3.0",
            "1.10.0-beta1",
        ];
        for pair in sorted.windows(2) {
            assert!(
                parse_version(pair[0]).unwrap() < parse_version(pair[1]).unwrap(),
                "{:?}",
                pair
            );
        }
        for bad in [
            "",
            "1.3",
            "1.3.0.1",
            "1.3.x",
            "1.3.0-",
            "1.3.0-../x",
            "1.3.0-32",
        ] {
            assert!(parse_version(bad).is_none(), "{}", bad);
        }
    }

    #[test]
    fn the_newest_release_above_the_installed_one() {
        let list = || {
            vec![
                release("1.3.0-beta9", |_| {}),
                release("1.3.0-beta33", |_| {}),
                release("1.3.0-beta32", |_| {}),
            ]
        };
        assert_eq!(
            found(list(), "1.3.0-beta31").as_deref(),
            Some("1.3.0-beta33")
        );
        assert_eq!(found(list(), "1.3.0-beta33"), None);
        assert_eq!(found(list(), "1.3.0"), None);
        assert_eq!(found(list(), ""), None); // no version.txt: nothing to compare with
    }

    #[test]
    fn releases_that_cannot_be_checked_are_not_offered() {
        let changes: Vec<fn(&mut Value)> = vec![
            |r| r["draft"] = json!(true),
            |r| r["tag_name"] = json!("nightly"),
            |r| r["assets"] = json!([]),
            |r| r["assets"][0]["digest"] = Value::Null,
            |r| r["assets"][0]["digest"] = json!("sha256:123"),
            |r| r["assets"][0]["size"] = json!(MAX_INSTALLER + 1),
            |r| r["assets"][0]["name"] = json!("other.exe"),
            |r| r["assets"][0]["browser_download_url"] = json!("https://evil.example/setup.exe"),
        ];
        for (i, change) in changes.into_iter().enumerate() {
            assert_eq!(
                found(vec![release("1.3.0-beta33", change)], "1.3.0-beta32"),
                None,
                "{}",
                i
            );
        }
    }

    #[test]
    fn once_a_day() {
        assert!(due(&json!({}), 1e9));
        assert!(!due(&json!({"checked": 1e9}), 1e9 + 3600.0));
        assert!(due(&json!({"checked": 1e9}), 1e9 + CHECK_EVERY));
        assert!(due(&json!({"checked": 1e9}), 1e9 - 3600.0)); // the clock was set back
    }

    #[test]
    fn sha256_known_answer() {
        let mut hash = http_get::Sha256::new().unwrap();
        hash.update(b"a").unwrap();
        hash.update(b"bc").unwrap();
        assert_eq!(
            hash.finish().unwrap(),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }
}
