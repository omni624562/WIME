//! How the settings tool tells the running input methods that a backup was
//! restored (configtool/backup.rs).
//!
//! The backend keeps learned.json (個人聯想詞) and cincount.json (選字次數) in
//! memory and writes them back while the user types, so its next save would
//! undo a restore. A restore touches %APPDATA%\PIME\restored.stamp: whoever
//! loaded such a file remembers the stamp, and reads the file again instead of
//! writing over it when the stamp has changed since.

use std::path::Path;
use std::time::SystemTime;

pub const RESTORE_STAMP_NAME: &str = "restored.stamp";

/// The stamp for a file in %APPDATA%\PIME\<folder> (`dir` is that folder);
/// None when nothing was ever restored. Err when that cannot be told because the
/// folder is unavailable: not a sign of a restore.
pub fn current(dir: &Path) -> std::io::Result<Option<SystemTime>> {
    let Some(pime_dir) = dir.parent() else {
        return Ok(None);
    };
    match std::fs::metadata(pime_dir.join(RESTORE_STAMP_NAME)).and_then(|m| m.modified()) {
        Ok(t) => Ok(Some(t)),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound && pime_dir.is_dir() => Ok(None),
        Err(e) => Err(e),
    }
}

/// Mark a restore in `pime_dir` (%APPDATA%\PIME).
pub fn touch(pime_dir: &Path) -> std::io::Result<()> {
    let path = pime_dir.join(RESTORE_STAMP_NAME);
    let before = std::fs::metadata(&path).and_then(|m| m.modified()).ok();
    let f = std::fs::OpenOptions::new()
        .append(true)
        .create(true)
        .open(&path)?;
    let mut now = SystemTime::now();
    // two restores within the clock's resolution, or a clock set back, must still differ
    if let Some(before) = before.filter(|b| *b >= now) {
        now = before + std::time::Duration::from_millis(1);
    }
    f.set_modified(now)
}
