//! 查字與補字: how a character is typed in each of the IME's tables, and a way
//! to add one the selected table lacks (to extendtable.dat, 擴展碼表). Served
//! by the 大易/酷倉/注音 settings tool only (cinbase_tool.rs); not in the
//! Python reference tool.

use crate::cin::push_key_names;
use crate::data::ExtendTable;
use crate::rcin::RCin;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

pub const PAGE: &str = include_str!("lookup.html");

/// Different characters answered at once
const MAX_CHARS: usize = 20;

fn load(path: &Path) -> Option<RCin> {
    match RCin::load(path, "") {
        Ok(table) => Some(table),
        Err(e) => {
            super::server::log(&format!("{}: {}", path.display(), e));
            None
        }
    }
}

fn longest_code(table: &RCin) -> usize {
    table
        .chardefs()
        .keys()
        .map(|k| k.chars().count())
        .max()
        .unwrap_or(0)
}

/// The key names of a code: "5r5" -> "王工王"
fn roots(table: &RCin, code: &str) -> String {
    let mut out = String::new();
    push_key_names(&mut out, table.keynames(), code);
    out
}

/// `code` as the selected table would have it: 大易's three-key tables take the
/// first two keys and the last one of a four-key code (tools/make_thdayi3.py).
fn fitted(ime: &str, code: &str, longest: usize) -> Option<String> {
    let keys: Vec<char> = code.chars().collect();
    if keys.len() <= longest {
        Some(code.to_string())
    } else if ime == "chedayi" && longest == 3 {
        Some([keys[0], keys[1], keys[keys.len() - 1]].iter().collect())
    } else {
        None
    }
}

fn code_exists(table: &RCin, custom: Option<&ExtendTable>, code: &str) -> Vec<String> {
    let mut chars = table.get_char_def(code).unwrap_or(&[]).to_vec();
    if let Some(custom) = custom {
        chars.extend(custom.get_char_def(code).unwrap_or(&[]).iter().cloned());
    }
    chars
}

fn typeable(table: &RCin, code: &str) -> bool {
    !code.is_empty()
        && code.chars().all(|c| {
            table
                .keynames()
                .contains_key(c.encode_utf8(&mut [0; 4]) as &str)
        })
}

/// {"tables": [name], "selected": i, "chars": [{"char", "codes": [[{"code",
/// "roots", "custom"}] per table], "suggestion": {"code", "roots", "same_code"} or
/// null}]}. `custom`: the user's own table when it is switched on. A table that
/// is missing or unreadable is left out.
pub fn lookup(
    ime: &str,
    paths: &[PathBuf],
    selected: usize,
    text: &str,
    custom: Option<&ExtendTable>,
) -> Value {
    let mut chars: Vec<String> = Vec::new();
    for c in text
        .chars()
        .filter(|c| !c.is_whitespace() && !c.is_control())
    {
        let c = c.to_string();
        if chars.len() < MAX_CHARS && !chars.contains(&c) {
            chars.push(c);
        }
    }
    let mut codes: Vec<Vec<Value>> = vec![Vec::new(); chars.len()];
    // the first code another table has, for the characters the selected one lacks
    let mut elsewhere: Vec<Vec<String>> = vec![Vec::new(); chars.len()];
    let mut names = Vec::new();
    let mut selected_out = 0;
    let mut current = None;
    for (i, path) in paths.iter().enumerate() {
        // one at a time: 酷倉's eleven tables together would take over 100 MB
        let Some(table) = load(path) else { continue };
        if i == selected {
            selected_out = names.len();
        }
        names.push(table.get_cname().to_string());
        for (n, c) in chars.iter().enumerate() {
            let own = table.keys_of(c);
            let mut list: Vec<Value> = own
                .iter()
                .map(|k| json!({"code": k, "roots": roots(&table, k), "custom": false}))
                .collect();
            if i == selected {
                for (k, added) in custom.iter().flat_map(|t| &t.chardefs) {
                    if added.contains(c) && !own.contains(k) {
                        list.push(json!({"code": k, "roots": roots(&table, k), "custom": true}));
                    }
                }
            } else {
                elsewhere[n].extend(own.iter().cloned());
            }
            codes[n].push(Value::Array(list));
        }
        if i == selected {
            current = Some(table);
        }
    }
    let mut out = Vec::new();
    for (n, c) in chars.iter().enumerate() {
        let missing = codes[n]
            .get(selected_out)
            .and_then(Value::as_array)
            .is_some_and(Vec::is_empty);
        let suggestion = current.as_ref().filter(|_| missing).and_then(|table| {
            let longest = longest_code(table);
            elsewhere[n]
                .iter()
                .filter_map(|k| fitted(ime, k, longest))
                .find(|k| typeable(table, k))
                .map(|k| {
                    json!({"code": k, "roots": roots(table, &k),
                           "same_code": code_exists(table, custom, &k)})
                })
        });
        out.push(json!({"char": c, "codes": codes[n], "suggestion": suggestion}));
    }
    json!({"tables": names, "selected": selected_out, "chars": out})
}

/// Whether `code` can be given to `ch` in the selected table: the characters
/// that already have the code, or (HTTP status, reason).
pub fn check_new_code(
    path: &Path,
    ch: &str,
    code: &str,
    custom: Option<&ExtendTable>,
) -> Result<Vec<String>, (u16, &'static str)> {
    let mut chars = ch.chars();
    match (chars.next(), chars.next()) {
        (Some(c), None) if !c.is_whitespace() && !c.is_control() => {}
        _ => return Err((400, "One character, please")),
    }
    let table = load(path).ok_or((500, "Cannot read the table"))?;
    if !typeable(&table, code) || code.chars().count() > longest_code(&table) {
        return Err((400, "The code cannot be typed"));
    }
    let same_code = code_exists(&table, custom, code);
    if same_code.iter().any(|c| c == ch) {
        return Err((409, "Already there"));
    }
    Ok(same_code)
}
