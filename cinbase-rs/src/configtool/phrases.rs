//! 從文章整理詞庫: picks names and terms out of a pasted text with Claude
//! (claude_page.rs, POST /claude_phrases) and adds the ones the user ticks.
//! Served by both settings tools, not by the Python reference tools:
//!
//! - GET /phrases         the page (phrases.html, compiled in)
//! - POST /phrases_check  {"phrases": [{"phrase", "bopomofo"}]}: which are there already
//! - POST /phrases_add    the same list -> {"added": n, "failed": [phrase]}
//!
//! 大易/酷倉/注音 keep them in userphrase.dat (聯想字詞: 陽=明山), 新酷音 in its
//! user dictionary, with a reading. Claude's readings are compared with WIME's
//! own 注音 table; one that is not there is shown for the user to check.

use super::pyjson;
use super::server::{HttpError, Request};
use crate::data::UserPhrase;
use crate::learned::is_han;
use crate::rcin::RCin;
use serde_json::{json, Value};
use std::path::Path;

pub const PAGE: &str = include_str!("phrases.html");
pub const MAX_PHRASES: usize = 100;
const TONES: &str = "ˊˇˋ˙";

pub fn valid_phrase(phrase: &str) -> bool {
    (2..=10).contains(&phrase.chars().count()) && phrase.chars().all(is_han)
}

/// The phrases of a request, each once: (phrase, bopomofo)
pub fn requested(request: &Request) -> Result<Vec<(String, String)>, HttpError> {
    let data = pyjson::loads(&request.body).map_err(|_| HttpError::status(400))?;
    let list = data["phrases"].as_array().ok_or(HttpError::status(400))?;
    let mut out: Vec<(String, String)> = Vec::new();
    for item in list {
        let phrase = item["phrase"].as_str().unwrap_or("").trim();
        if !valid_phrase(phrase) || list.len() > MAX_PHRASES {
            return Err(HttpError::status(400));
        }
        if !out.iter().any(|(p, _)| p == phrase) {
            let reading = item["bopomofo"].as_str().unwrap_or("");
            out.push((phrase.into(), reading.into()));
        }
    }
    Ok(out)
}

/// 陽明山 -> (陽, 明山)
fn split(phrase: &str) -> (&str, &str) {
    let first = phrase.chars().next().map_or(0, char::len_utf8);
    phrase.split_at(first)
}

/// Whether userphrase.dat suggests the phrase already
pub fn listed(table: &UserPhrase, phrase: &str) -> bool {
    let (first, rest) = split(phrase);
    table.get_char_def(first).iter().any(|r| r == rest)
}

/// userphrase.dat with the phrases it lacks, and how many those are
pub fn with_phrases(text: &str, phrases: &[(String, String)]) -> (String, usize) {
    let table = UserPhrase::from_text(text);
    let mut lines: Vec<(&str, Vec<&str>)> = Vec::new();
    let mut added = 0;
    for (phrase, _) in phrases.iter().filter(|(p, _)| !listed(&table, p)) {
        let (first, rest) = split(phrase);
        added += 1;
        match lines.iter_mut().find(|(f, _)| *f == first) {
            Some((_, list)) => list.push(rest),
            None => lines.push((first, vec![rest])),
        }
    }
    let mut out = text.to_string();
    if added > 0 && !out.is_empty() && !out.ends_with('\n') {
        out.push('\n');
    }
    for (first, rests) in lines {
        out.push_str(&format!("{}={}\n", first, rests.join(",")));
    }
    (out, added)
}

/// One way to write a syllable: the tone mark, also ˙, at the end
fn syllable(text: &str) -> String {
    match text.strip_prefix('˙') {
        Some(rest) => format!("{}˙", rest),
        None => text.to_string(),
    }
}

fn is_zhuyin(syllable: &str) -> bool {
    let sounds = syllable.trim_end_matches(|c| TONES.contains(c));
    let marks = syllable.chars().count() - sounds.chars().count();
    marks <= 1
        && (1..=3).contains(&sounds.chars().count())
        && sounds.chars().all(|c| ('ㄅ'..='ㄩ').contains(&c))
}

/// The readings of 注音 in WIME's own table (thphonetic.json); None: not installed
pub struct Readings(Option<RCin>);

impl Readings {
    pub fn load(path: &Path) -> Readings {
        Readings(RCin::load(path, "").ok())
    }

    fn of(&self, c: char) -> Vec<String> {
        let Some(table) = &self.0 else {
            return Vec::new();
        };
        table
            .keys_of(&c.to_string())
            .iter()
            .map(|code| {
                code.chars()
                    .filter_map(|k| table.keynames().get(&k.to_string()))
                    .map(|name| name.trim())
                    .collect()
            })
            .collect()
    }

    /// The reading to offer for `phrase` and whether it is certain. `said`: Claude's
    pub fn check(&self, phrase: &str, said: &str) -> (String, bool) {
        let said: Vec<String> = said.split_whitespace().map(syllable).collect();
        let whole = said.len() == phrase.chars().count();
        let mut certain = whole;
        let out: Vec<String> = phrase
            .chars()
            .enumerate()
            .filter_map(|(i, c)| {
                let known = self.of(c);
                let claude = said.get(i).filter(|s| whole && is_zhuyin(s));
                match claude {
                    Some(s) if known.contains(s) => Some(s.clone()),
                    _ if known.len() == 1 => Some(known[0].clone()),
                    _ => {
                        certain = false;
                        claude.or(known.first()).cloned()
                    }
                }
            })
            .collect();
        (out.join(" "), certain)
    }
}

/// A reading as typed on the page, or None when it cannot belong to `phrase`
pub fn typed_reading(phrase: &str, reading: &str) -> Option<String> {
    let list: Vec<String> = reading.split_whitespace().map(syllable).collect();
    (list.len() == phrase.chars().count() && list.iter().all(|s| is_zhuyin(s)))
        .then(|| list.join(" "))
}

pub fn checked(items: Vec<Value>, suggestions_off: bool) -> Value {
    json!({"items": items, "suggestions_off": suggestions_off})
}

#[cfg(test)]
mod tests {
    use super::*;

    fn list(phrases: &[&str]) -> Vec<(String, String)> {
        phrases
            .iter()
            .map(|p| (p.to_string(), String::new()))
            .collect()
    }

    #[test]
    fn phrases_become_suggestion_lines() {
        let (text, n) = with_phrases("酷=音,倉", &list(&["酷音", "陽明山", "酷澎", "陽光街"]));
        assert_eq!((text.as_str(), n), ("酷=音,倉\n陽=明山,光街\n酷=澎\n", 3));
        assert_eq!(with_phrases(&text, &list(&["陽明山"])), (text.clone(), 0));
        assert!(listed(&UserPhrase::from_text(&text), "酷澎"));
    }

    #[test]
    fn only_chinese_words_are_phrases() {
        for good in ["今天", "陽明山", "一二三四五六七八九十"] {
            assert!(valid_phrase(good), "{}", good);
        }
        for bad in [
            "",
            "今",
            "今,天",
            "今=天",
            "A餐",
            "今 天",
            "一二三四五六七八九十一",
        ] {
            assert!(!valid_phrase(bad), "{}", bad);
        }
    }

    #[test]
    fn readings_are_compared_with_the_table() {
        let path =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../python/cinbase/json/thphonetic.json");
        let readings = Readings::load(&path);
        assert_eq!(
            readings.check("今天好", "ㄐㄧㄣ ㄊㄧㄢ ㄏㄠˇ"),
            ("ㄐㄧㄣ ㄊㄧㄢ ㄏㄠˇ".into(), true)
        );
        assert_eq!(
            readings.check("好嗎", "ㄏㄠˇ ˙ㄇㄚ"),
            ("ㄏㄠˇ ㄇㄚ˙".into(), true)
        );
        // not a reading of 好, and one syllable short: shown, to be checked
        assert!(!readings.check("今天好", "ㄐㄧㄣ ㄊㄧㄢ ㄅㄚ").1);
        assert!(!readings.check("今天好", "ㄐㄧㄣ ㄊㄧㄢ").1);
        // without the table Claude's reading is only a proposal
        let none = Readings(None);
        assert_eq!(
            none.check("今天", "ㄐㄧㄣ ㄊㄧㄢ"),
            ("ㄐㄧㄣ ㄊㄧㄢ".into(), false)
        );
        assert_eq!(none.check("今天", "jin tian"), (String::new(), false));
    }

    #[test]
    fn typed_readings_fit_the_phrase() {
        assert_eq!(
            typed_reading("好嗎", " ㄏㄠˇ  ˙ㄇㄚ ").as_deref(),
            Some("ㄏㄠˇ ㄇㄚ˙")
        );
        for bad in ["ㄏㄠˇ", "ㄏㄠˇ ma", "ㄏㄠˇ ㄇㄚˇˇ", "ㄏㄠˇ ˇ", ""] {
            assert_eq!(typed_reading("好嗎", bad), None, "{}", bad);
        }
    }
}
