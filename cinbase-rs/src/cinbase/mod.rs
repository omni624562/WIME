//! Port of python/cinbase (CinBase, the shared engine of the table-based input
//! methods), python/cinbase/ime_base.py (CinBaseTextService) and
//! python/input_methods/chedayi/chedayi_ime.py (大易).
//!
//! Layout (mirrors the Python, so the remaining parts can be translated line
//! by line):
//! - `CbTs` is Python's `cbTS`: the text service instance with every
//!   attribute CinBase sets on it (snake_case of the Python name) plus the
//!   `TextService` reply builder in `ts`. Python's `CinBase.xxx(cbTS, ...)`
//!   methods are `impl CbTs` methods named `xxx` in snake_case; each starts with
//!   a `// CB:<line>` comment pointing at python/cinbase/__init__.py
//!   (`IB:` = ime_base.py, `DY:` = chedayi_ime.py).
//! - The process-wide singletons (Python module globals) are thread-locals:
//!   the per-IME `CinTable` / `RCinTable` / `HCinTable` (`SharedTables`), the
//!   shared `PhraseData`, and `CinBase.emoji`. The server is single-threaded.
//!   Python loads tables in background threads; here (as in the reference
//!   backend of tests/diffharness) they load synchronously.
//! - Files: `events.rs` (requests other than onKeyDown, CB:275-571 and
//!   CB:2532-2918), `keydown.rs` / `keydown_core.rs` / `keydown_modes.rs` (onKeyDown), `helpers.rs` (CB:2920-3609),
//!   `context.rs` (config / tables, CB:3615-4123), `selkeys.rs`, `menu.rs`,
//!   `compositionbuffer.rs`, `pyutil.rs` (Python string semantics).
//!
//! A Python exception is `Err(String)`: the request is answered
//! {"success": false} and (like Python) whatever was already written to the
//! reply stays in `ts.current_reply` for the next request.

pub mod compositionbuffer;
pub mod context;
pub mod events;
pub mod helpers;
pub mod keydown;
pub mod keydown_core;
pub mod keydown_modes;
pub mod learned_list;
pub mod menu;
pub mod pyutil;
pub mod selkeys;
#[cfg(test)]
mod tests;

use crate::cin::Cin;
use crate::config::{CinBaseConfig, ConfigVersion};
use crate::data::{
    DSymbols, Emoji, ExtendTable, FLangs, FSymbols, MSymbols, Phrase, Swkb, Symbols, UserPhrase,
};
use crate::env;
use crate::hcin::HCin;
use crate::keycodes::{VK_CAPITAL, VK_RETURN, VK_SPACE};
use crate::rcin::RCin;
use crate::textservice::{KeyEvent, Service, TextService};
use crate::ClientInfo;
use indexmap::IndexMap;
use serde_json::{json, Map, Value};
use std::cell::{Ref, RefCell, RefMut};
use std::collections::HashMap;
use std::path::PathBuf;
use std::rc::Rc;

// CB:49 ---------------------------------------------------------------------
pub const CHINESE_MODE: i64 = 1;
pub const ENGLISH_MODE: i64 = 0;
pub const FULLSHAPE_MODE: i64 = 1;
pub const HALFSHAPE_MODE: i64 = 0;

/// seconds after an auto-commit in which the next Space is swallowed
pub const AUTO_COMMIT_SPACE_GRACE: f64 = 1.0;

pub const SHIFT_SPACE_GUID: &str = "{f1dae0fb-8091-44a7-8a0c-3082a1515447}";
pub const TF_MOD_SHIFT: u32 = 0x0004;

// menu / language bar command ids
pub const ID_SWITCH_LANG: i64 = 1;
pub const ID_SWITCH_SHAPE: i64 = 2;
pub const ID_SETTINGS: i64 = 3;
pub const ID_MODE_ICON: i64 = 4;
pub const ID_WEBSITE: i64 = 5;
pub const ID_BUGREPORT: i64 = 6;
pub const ID_MOEDICT: i64 = 8;
pub const ID_DICT: i64 = 9;
pub const ID_SIMPDICT: i64 = 10;
pub const ID_LITTLEDICT: i64 = 11;
pub const ID_PROVERBDICT: i64 = 12;
pub const ID_OUTPUT_SIMP_CHINESE: i64 = 13;
/// 右鍵選單「清除個人聯想詞」（大易、酷倉）
pub const ID_CLEAR_LEARNED: i64 = 14;

/// IME_SHORT_NAMES: the name in the mode icon tooltip
pub fn ime_short_name(ime_dir_name: &str) -> &'static str {
    match ime_dir_name {
        "chedayi" => "大易",
        "checj" => "酷倉",
        "chearray" => "行列",
        "cheliu" => "蝦米",
        "cheez" => "輕鬆",
        "chephonetic" => "注音",
        "chepinyin" => "拼音",
        "chesimplex" => "速成",
        _ => "",
    }
}

pub const LEFT_SHIFT_SCAN_CODE: u32 = 0x2A;
pub const RIGHT_SHIFT_SCAN_CODE: u32 = 0x36;

/// seconds before retrying a table that failed to load
pub const TABLE_RETRY_INTERVAL: f64 = 5.0;

/// CB:139 CinBase.imeNameList
pub const IME_NAME_LIST: &[&str] = &[
    "checj",
    "chephonetic",
    "chearray",
    "chedayi",
    "cheez",
    "chepinyin",
    "chesimplex",
    "cheliu",
];
/// CB:140 CinBase.hcinFileList
pub const HCIN_FILE_LIST: &[&str] = &["thphonetic.json", "CnsPhonetic.json", "bpmf.json"];
/// CB:138 CinBase.emojimenulist
pub const EMOJI_MENU_LIST: &[&str] = &[
    "表情與手勢",
    "圖形符號",
    "其他符號",
    "雜錦符號",
    "交通運輸",
    "調色盤",
];

/// CB:94 tableIndex(value, count): bad / negative / out of range -> 0.
/// (Settings are typed after normalize, so the bool/type checks cannot fail.)
pub fn table_index(value: i64, count: usize) -> i64 {
    if value < 0 || value >= count as i64 {
        return 0;
    }
    value
}

// ---------------------------------------------------------------------------
// process-wide singletons

/// DY:68 CinTable
#[derive(Default)]
pub struct CinTableState {
    pub cin: Option<Rc<RefCell<Cin>>>,
    pub cur_cin_type: Option<i64>,
    pub user_extend_table: Option<bool>,
    pub priority_extend_table: Option<bool>,
    pub ignore_private_use_area: Option<bool>,
    pub loading: bool,
    /// getattr(table, 'lastLoadFailure', 0.0)
    pub last_load_failure: f64,
    /// getattr(table, 'loadFailed', False)
    pub load_failed: bool,
}

/// DY:79 RCinTable
#[derive(Default)]
pub struct RCinTableState {
    pub cin: Option<RCin>,
    pub cur_cin_type: Option<i64>,
    pub loading: bool,
    pub last_load_failure: f64,
    /// getattr(table, 'fileNotExist', <default>): None when never set
    pub file_not_exist: Option<bool>,
}

/// DY:86 HCinTable
#[derive(Default)]
pub struct HCinTableState {
    pub cin: Option<HCin>,
    pub cur_cin_type: Option<i64>,
    pub loading: bool,
    pub last_load_failure: f64,
    pub file_not_exist: Option<bool>,
}

/// The three table singletons of one input method module.
#[derive(Clone, Default)]
pub struct SharedTables {
    pub cin: Rc<RefCell<CinTableState>>,
    pub rcin: Rc<RefCell<RCinTableState>>,
    pub hcin: Rc<RefCell<HCinTableState>>,
}

/// CB:3944 PhraseData (shared by every cinbase input method)
#[derive(Default)]
pub struct PhraseDataState {
    pub phrase: Option<Phrase>,
    pub loading: bool,
}

thread_local! {
    static TABLES: RefCell<HashMap<String, SharedTables>> = RefCell::new(HashMap::new());
    static PHRASE_DATA: Rc<RefCell<PhraseDataState>> = Rc::new(RefCell::new(PhraseDataState::default()));
    static EMOJI: RefCell<Option<Rc<Emoji>>> = const { RefCell::new(None) };
}

/// The CinTable / RCinTable / HCinTable of an input method module.
pub fn shared_tables(ime_dir_name: &str) -> SharedTables {
    TABLES.with(|t| {
        t.borrow_mut()
            .entry(ime_dir_name.to_string())
            .or_default()
            .clone()
    })
}

pub fn phrase_data() -> Rc<RefCell<PhraseDataState>> {
    PHRASE_DATA.with(|p| p.clone())
}

/// CB:133 CinBase.emoji, read from data/emoji.json once (Python: at import;
/// a failure there kills the backend, here it fails the request).
pub fn emoji() -> Result<Rc<Emoji>, String> {
    if let Some(e) = EMOJI.with(|e| e.borrow().clone()) {
        return Ok(e);
    }
    let e = Rc::new(Emoji::from_file(
        &crate::paths::data_dir().join("emoji.json"),
    )?);
    EMOJI.with(|slot| *slot.borrow_mut() = Some(e.clone()));
    Ok(e)
}

/// CB:102 tableLoadRecentlyFailed(table)
pub fn table_load_recently_failed(last_load_failure: f64) -> bool {
    env::time() - last_load_failure < TABLE_RETRY_INTERVAL
}

// ---------------------------------------------------------------------------

/// Python's cbTS: one text service instance (one client) of a cinbase IME.
pub struct CbTs {
    pub ts: TextService,
    pub client: ClientInfo,

    // ime_base.py
    pub ime_dir_name: String,
    pub max_char_length: i64,
    pub cin_file_list: Vec<String>,
    pub cfg: CinBaseConfig,
    pub config_version: ConfigVersion,
    pub jsondir: PathBuf,
    pub cindir: PathBuf,
    /// _cin_table / _rcin_table / _hcin_table
    pub tables: SharedTables,
    /// cbTS.cin (shared with CinTable.cin); None = missing or None
    pub cin: Option<Rc<RefCell<Cin>>>,
    /// class attribute compositionChar = ''
    pub composition_char: String,

    // initTextService (CB:143)
    /// candselKeys: the selection keys last sent (selkeys.py)
    pub cand_sel_keys: String,
    pub keyboard_layout: i64,
    /// PH:28 kbtypelist / PH:34 zhuintab: only the phonetic IME has them
    pub kbtypelist: Vec<String>,
    pub zhuintab: Vec<String>,
    pub sel_keys: String,
    pub lang_mode: i64,
    pub shape_mode: i64,
    pub switch_page_with_space: bool,
    pub play_sound_when_non_cand: bool,
    pub direct_show_cand: bool,
    pub auto_commit_single_candidate: bool,
    pub direct_commit_symbol: bool,
    pub direct_commit_symbol_list: Vec<String>,
    pub bracket_symbol_list: Vec<String>,
    pub ignore_private_use_area: bool,
    pub direct_out_m_symbols: bool,
    pub full_shape_symbols: bool,
    pub direct_out_f_symbols: bool,
    pub easy_symbols_with_shift: bool,
    pub show_phrase: bool,
    pub sort_by_phrase: bool,
    pub intelligent_select: bool,
    pub intelligent_select_recent: bool,
    pub intelligent_select_context: bool,
    pub intelligent_select_frequency: bool,
    /// 個人聯想詞（learned_list.rs）
    pub learned_phrase: bool,
    pub learn_run: crate::learned::Run,
    /// 目前顯示的聯想清單；空的表示沒開
    pub learned_list: Vec<String>,
    /// 按下時備好、放開時才顯示的聯想詞
    pub learned_pending: Vec<String>,
    /// filterKeyDown 用來選聯想清單的鍵，onKeyDown / 放開時也吃掉
    pub learned_key_eaten: Option<usize>,
    pub hide_composition: bool,
    pub hide_composition_label: String,
    pub ime_display_name: String,
    pub composition_buffer_mode: bool,
    pub auto_move_cursor_in_brackets: bool,
    pub ime_reverse_lookup: bool,
    pub homophone_query: bool,
    pub user_extend_table: bool,
    pub re_load_table: bool,
    pub priority_extend_table: bool,

    pub sel_dayi_symbol_char_type: i64,
    pub last_key_down_code: u32,
    pub last_key_down_time: f64,

    pub menucandidates: Vec<String>,
    pub smenucandidates: Vec<String>,
    pub wildcardcandidates: Vec<String>,
    pub wildcardpagecandidates: Vec<Vec<String>>,
    pub wildcardcomposition_char: String,
    pub current_cand_page: i64,

    pub emojitype: i64,
    pub prevmenutypelist: Vec<String>,
    pub prevmenucandlist: Vec<i64>,

    pub composition_buffer_string: String,
    pub composition_buffer_cursor: i64,
    pub composition_buffer_type: String,
    /// {index: [type, keys]}
    pub composition_buffer_char: IndexMap<i64, (String, String)>,
    pub composition_buffer_menu_item: String,
    pub tempengcandidates: Vec<String>,
    pub key_used_state: bool,
    pub selcandmode: bool,

    pub init_cin_base_state: bool,
    pub showmenu: bool,
    pub switchmenu: bool,
    pub closemenu: bool,
    pub temp_english_mode: bool,
    pub multifunctionmode: bool,
    pub menumode: bool,
    pub emojimenumode: bool,
    pub menusymbolsmode: bool,
    pub ctrlsymbolsmode: bool,
    pub fullsymbolsmode: bool,
    pub phrasemode: bool,
    pub is_sel_keys_changed: bool,
    pub is_wildcard_chardefs: bool,
    pub is_lang_mode_changed: bool,
    pub is_shape_mode_changed: bool,
    pub shift_space_key_added: bool,
    pub is_show_candidates: bool,
    pub is_show_phrase_candidates: bool,
    pub is_show_message: bool,
    pub can_set_commit_string: bool,
    pub can_set_phrase_commit_string: bool,
    pub can_use_sel_key: bool,
    pub can_use_space_as_page_key: bool,
    pub end_key_list: Vec<String>,
    pub use_end_key: bool,
    pub use_dayi_symbols: bool,
    pub dayisymbolsmode: bool,
    pub auto_show_cand_when_max_char: bool,
    pub last_commit_string: String,
    pub last_composition_char_length: i64,
    pub menutype: i64,
    pub reset_menu_cand: bool,
    pub keep_composition: bool,
    pub keep_type: String,

    pub homophonemode: bool,
    pub homophoneselpinyinmode: bool,
    pub homophone_char: String,
    pub homophone_str: String,
    pub is_homophone_chardefs: bool,
    pub homophonecandidates: Vec<String>,

    pub show_message_on_key_up: bool,
    pub hide_message_on_key_up: bool,
    pub on_key_up_message: String,
    pub re_load_cin_table: bool,
    pub r_cin_file_not_exist: bool,
    pub caps_states: bool,

    pub bopomofolist: Vec<String>,

    // attributes created later (getattr defaults in Python)
    /// getattr(cbTS, 'skipSpaceDeadline', 0.0)
    pub skip_space_deadline: f64,
    /// _lastCandidateUIArgs (None until the first customizeCandidateUI)
    pub last_candidate_ui_args: Option<Map<String, Value>>,
    /// DayiSymbolChar / DayiSymbolString, set by every 大易 onKeyDown ("" before)
    pub dayi_symbol_char: String,
    pub dayi_symbol_string: String,
    /// smenuitems (the toggle attribute names of the 功能開關 page)
    pub smenuitems: Vec<String>,
    /// menupathlist (menu.py)
    pub menupathlist: Vec<String>,

    // applyConfig (CB:3716)
    pub cand_per_row: i64,
    pub cand_per_page: i64,
    pub output_small_letter_with_shift: bool,
    pub support_wildcard: bool,
    pub sel_wildcard_char: String,
    pub cand_max_items: i64,
    pub sel_r_cin_type: i64,
    pub sel_h_cin_type: i64,
    pub sel_cin_type: i64,

    // per-instance data tables (None = attribute deleted / not loaded yet)
    pub swkb: Option<Swkb>,
    pub symbols: Option<Symbols>,
    pub fsymbols: Option<FSymbols>,
    pub flangs: Option<FLangs>,
    pub userphrase: Option<UserPhrase>,
    pub excludephrase: Option<UserPhrase>,
    pub msymbols: Option<MSymbols>,
    pub extendtable: Option<ExtendTable>,
    pub dsymbols: Option<DSymbols>,
}

fn attr_error(name: &str) -> String {
    format!("AttributeError: object has no attribute '{}'", name)
}

impl CbTs {
    fn blank(
        client: ClientInfo,
        ime_dir_name: &str,
        max_char_length: i64,
        cin_file_list: &[&str],
        tables: SharedTables,
    ) -> CbTs {
        CbTs {
            ts: TextService::default(),
            client,
            ime_dir_name: ime_dir_name.to_string(),
            max_char_length,
            cin_file_list: cin_file_list.iter().map(|s| s.to_string()).collect(),
            cfg: CinBaseConfig::new(),
            config_version: [0.0; 7],
            jsondir: PathBuf::new(),
            cindir: PathBuf::new(),
            tables,
            cin: None,
            composition_char: String::new(),
            cand_sel_keys: String::new(),
            keyboard_layout: 0,
            kbtypelist: Vec::new(),
            zhuintab: Vec::new(),
            sel_keys: String::new(),
            lang_mode: -1,
            shape_mode: -1,
            switch_page_with_space: false,
            play_sound_when_non_cand: false,
            direct_show_cand: false,
            auto_commit_single_candidate: false,
            direct_commit_symbol: false,
            direct_commit_symbol_list: Vec::new(),
            bracket_symbol_list: Vec::new(),
            ignore_private_use_area: true,
            direct_out_m_symbols: true,
            full_shape_symbols: false,
            direct_out_f_symbols: false,
            easy_symbols_with_shift: false,
            show_phrase: false,
            sort_by_phrase: false,
            intelligent_select: false,
            intelligent_select_recent: false,
            intelligent_select_context: false,
            intelligent_select_frequency: false,
            learned_phrase: false,
            learn_run: crate::learned::Run::default(),
            learned_list: Vec::new(),
            learned_pending: Vec::new(),
            learned_key_eaten: None,
            hide_composition: false,
            hide_composition_label: String::new(),
            ime_display_name: String::new(),
            composition_buffer_mode: false,
            auto_move_cursor_in_brackets: false,
            ime_reverse_lookup: false,
            homophone_query: false,
            user_extend_table: false,
            re_load_table: false,
            priority_extend_table: false,
            sel_dayi_symbol_char_type: 0,
            last_key_down_code: 0,
            last_key_down_time: 0.0,
            menucandidates: Vec::new(),
            smenucandidates: Vec::new(),
            wildcardcandidates: Vec::new(),
            wildcardpagecandidates: Vec::new(),
            wildcardcomposition_char: String::new(),
            current_cand_page: 0,
            emojitype: 0,
            prevmenutypelist: Vec::new(),
            prevmenucandlist: Vec::new(),
            composition_buffer_string: String::new(),
            composition_buffer_cursor: 0,
            composition_buffer_type: "default".into(),
            composition_buffer_char: IndexMap::new(),
            composition_buffer_menu_item: String::new(),
            tempengcandidates: Vec::new(),
            key_used_state: false,
            selcandmode: false,
            init_cin_base_state: false,
            showmenu: false,
            switchmenu: false,
            closemenu: true,
            temp_english_mode: false,
            multifunctionmode: false,
            menumode: false,
            emojimenumode: false,
            menusymbolsmode: false,
            ctrlsymbolsmode: false,
            fullsymbolsmode: false,
            phrasemode: false,
            is_sel_keys_changed: false,
            is_wildcard_chardefs: false,
            is_lang_mode_changed: false,
            is_shape_mode_changed: false,
            shift_space_key_added: false,
            is_show_candidates: false,
            is_show_phrase_candidates: false,
            is_show_message: false,
            can_set_commit_string: true,
            can_set_phrase_commit_string: false,
            can_use_sel_key: true,
            can_use_space_as_page_key: true,
            end_key_list: Vec::new(),
            use_end_key: false,
            use_dayi_symbols: false,
            dayisymbolsmode: false,
            auto_show_cand_when_max_char: false,
            last_commit_string: String::new(),
            last_composition_char_length: 0,
            menutype: 0,
            reset_menu_cand: false,
            keep_composition: false,
            keep_type: String::new(),
            homophonemode: false,
            homophoneselpinyinmode: false,
            homophone_char: String::new(),
            homophone_str: String::new(),
            is_homophone_chardefs: false,
            homophonecandidates: Vec::new(),
            show_message_on_key_up: false,
            hide_message_on_key_up: false,
            on_key_up_message: String::new(),
            re_load_cin_table: false,
            r_cin_file_not_exist: false,
            caps_states: false,
            bopomofolist: Vec::new(),
            skip_space_deadline: 0.0,
            last_candidate_ui_args: None,
            dayi_symbol_char: String::new(),
            dayi_symbol_string: String::new(),
            smenuitems: Vec::new(),
            menupathlist: Vec::new(),
            cand_per_row: 0,
            cand_per_page: 0,
            output_small_letter_with_shift: false,
            support_wildcard: false,
            sel_wildcard_char: String::new(),
            cand_max_items: 0,
            sel_r_cin_type: 0,
            sel_h_cin_type: 0,
            sel_cin_type: 0,
            swkb: None,
            symbols: None,
            fsymbols: None,
            flangs: None,
            userphrase: None,
            excludephrase: None,
            msymbols: None,
            extendtable: None,
            dsymbols: None,
        }
    }

    /// IB:48 CinBaseTextService.__init__ (with the subclass's class attributes
    /// and its initTextServiceExtra hook).
    pub fn new(
        client: ClientInfo,
        ime_dir_name: &str,
        max_char_length: i64,
        cin_file_list: &[&str],
        init_text_service_extra: fn(&mut CbTs),
    ) -> Result<CbTs, String> {
        // CinBase.__init__ (module import) reads emoji.json
        emoji()?;
        let tables = shared_tables(ime_dir_name);
        let mut st = CbTs::blank(client, ime_dir_name, max_char_length, cin_file_list, tables);
        st.init_text_service();
        // flags of the subclass must be set before initCinBaseContext
        init_text_service_extra(&mut st);

        let mut cfg = CinBaseConfig::new();
        cfg.ime_dir_name = st.ime_dir_name.clone();
        cfg.cin_file_list = st.cin_file_list.clone();
        cfg.load();
        st.config_version = cfg.get_version();
        st.cfg = cfg;
        st.jsondir = st.cfg.get_json_dir();
        st.cindir = st.cfg.get_cin_dir();
        st.ignore_private_use_area = st.cfg.ignore_private_use_area;
        st.init_cin_base_context()?;

        // an out-of-range index loads table 0: compare with the same value
        let sel_cin_type = table_index(st.cfg.sel_cin_type, st.cin_file_list.len());
        let (cur, loading, last_failure) = {
            let t = st.tables.cin.borrow();
            (t.cur_cin_type, t.loading, t.last_load_failure)
        };
        if cur != Some(sel_cin_type) && !loading && !table_load_recently_failed(last_failure) {
            // the first load is synchronous (try: ... except Exception: pass)
            st.load_cin_table();
        } else if !loading {
            st.cin = st.tables.cin.borrow().cin.clone();
        }
        Ok(st)
    }

    // -- access to attributes Python would raise AttributeError for ----------

    /// cbTS.cin (AttributeError when missing / None)
    pub fn cin(&self) -> Result<Ref<'_, Cin>, String> {
        match &self.cin {
            Some(c) => Ok(c.borrow()),
            None => Err(attr_error("cin")),
        }
    }

    pub fn cin_mut(&self) -> Result<RefMut<'_, Cin>, String> {
        match &self.cin {
            Some(c) => Ok(c.borrow_mut()),
            None => Err(attr_error("cin")),
        }
    }

    pub fn swkb(&self) -> Result<&Swkb, String> {
        self.swkb.as_ref().ok_or_else(|| attr_error("swkb"))
    }
    pub fn symbols(&self) -> Result<&Symbols, String> {
        self.symbols.as_ref().ok_or_else(|| attr_error("symbols"))
    }
    pub fn fsymbols(&self) -> Result<&FSymbols, String> {
        self.fsymbols.as_ref().ok_or_else(|| attr_error("fsymbols"))
    }
    pub fn flangs(&self) -> Result<&FLangs, String> {
        self.flangs.as_ref().ok_or_else(|| attr_error("flangs"))
    }
    pub fn userphrase(&self) -> Result<&UserPhrase, String> {
        self.userphrase
            .as_ref()
            .ok_or_else(|| attr_error("userphrase"))
    }
    pub fn msymbols(&self) -> Result<&MSymbols, String> {
        self.msymbols.as_ref().ok_or_else(|| attr_error("msymbols"))
    }
    pub fn extendtable(&self) -> Result<&ExtendTable, String> {
        self.extendtable
            .as_ref()
            .ok_or_else(|| attr_error("extendtable"))
    }
    pub fn dsymbols(&self) -> Result<&DSymbols, String> {
        self.dsymbols.as_ref().ok_or_else(|| attr_error("dsymbols"))
    }

    // -- TextService methods as Python calls them on cbTS ---------------------

    pub fn set_composition_string(&mut self, s: &str) {
        self.ts.set_composition_string(s);
    }
    pub fn set_composition_cursor(&mut self, pos: i64) {
        self.ts.set_composition_cursor(pos);
    }
    pub fn set_commit_string(&mut self, s: &str) {
        self.ts.set_commit_string(s);
    }
    pub fn set_candidate_list(&mut self, cand: Vec<String>) {
        self.ts.set_candidate_list(cand);
    }
    pub fn set_candidate_cursor(&mut self, pos: i64) {
        self.ts.set_candidate_cursor(pos);
    }
    pub fn set_show_candidates(&mut self, show: bool) {
        self.ts.set_show_candidates(show);
    }
    pub fn show_message(&mut self, message: &str) {
        self.ts.show_message(message, 3);
    }
    pub fn hide_message(&mut self) {
        self.ts.hide_message();
    }
    pub fn is_composing(&self) -> bool {
        self.ts.is_composing()
    }
    /// IB:152 setCandidatePage
    pub fn set_candidate_page(&mut self, page: i64) {
        self.current_cand_page = page;
    }
    /// CB:3439 getKeyState(keyCode)
    pub fn get_key_state(&self, key_code: u32) -> i16 {
        env::get_key_state(key_code)
    }
    /// CB:3445 isPressed(keyCode)
    pub fn is_pressed(&self, key_code: u32) -> bool {
        env::is_pressed(key_code)
    }

    // CB:143 initTextService
    pub fn init_text_service(&mut self) {
        self.init_sel_keys();

        self.keyboard_layout = 0;
        self.sel_keys = "1234567890".into();
        self.lang_mode = -1;
        self.shape_mode = -1;
        self.switch_page_with_space = false;
        self.play_sound_when_non_cand = false;
        self.direct_show_cand = false;
        self.auto_commit_single_candidate = false;
        self.direct_commit_symbol = false;
        self.direct_commit_symbol_list = ["，", "。", "、", "；", "？", "！"]
            .iter()
            .map(|s| s.to_string())
            .collect();
        self.bracket_symbol_list = [
            "「」", "『』", "［］", "【】", "〖〗", "〔〕", "﹝﹞", "（）", "﹙﹚", "〈〉", "《》",
            "＜＞", "﹤﹥", "｛｝", "﹛﹜",
        ]
        .iter()
        .map(|s| s.to_string())
        .collect();
        self.ignore_private_use_area = true;
        self.direct_out_m_symbols = true;
        self.full_shape_symbols = false;
        self.direct_out_f_symbols = false;
        self.easy_symbols_with_shift = false;
        self.show_phrase = false;
        self.sort_by_phrase = false;
        self.intelligent_select = false;
        self.intelligent_select_recent = false;
        self.intelligent_select_context = false;
        self.intelligent_select_frequency = false;
        self.hide_composition = false;
        self.hide_composition_label = String::new();
        self.ime_display_name = String::new();
        self.composition_buffer_mode = false;
        self.auto_move_cursor_in_brackets = false;
        self.ime_reverse_lookup = false;
        self.homophone_query = false;
        self.user_extend_table = false;
        self.re_load_table = false;
        self.priority_extend_table = false;

        self.sel_dayi_symbol_char_type = 0;
        self.last_key_down_code = 0;
        self.last_key_down_time = 0.0;

        self.menucandidates = Vec::new();
        self.smenucandidates = Vec::new();
        self.wildcardcandidates = Vec::new();
        self.wildcardpagecandidates = Vec::new();
        self.wildcardcomposition_char = String::new();
        self.current_cand_page = 0;

        self.emojitype = 0;
        self.prevmenutypelist = Vec::new();
        self.prevmenucandlist = Vec::new();

        self.composition_buffer_string = String::new();
        self.composition_buffer_cursor = 0;
        self.composition_buffer_type = "default".into();
        self.composition_buffer_char = IndexMap::new();
        self.composition_buffer_menu_item = String::new();
        self.tempengcandidates = Vec::new();
        self.key_used_state = false;
        self.selcandmode = false;

        self.init_cin_base_state = false;
        self.showmenu = false;
        self.switchmenu = false;
        self.closemenu = true;
        self.temp_english_mode = false;
        self.multifunctionmode = false;
        self.menumode = false;
        self.emojimenumode = false;
        self.menusymbolsmode = false;
        self.ctrlsymbolsmode = false;
        self.fullsymbolsmode = false;
        self.phrasemode = false;
        self.is_sel_keys_changed = false;
        self.is_wildcard_chardefs = false;
        self.is_lang_mode_changed = false;
        self.is_shape_mode_changed = false;
        self.shift_space_key_added = false;
        self.is_show_candidates = false;
        self.is_show_phrase_candidates = false;
        self.is_show_message = false;
        self.can_set_commit_string = true;
        self.can_set_phrase_commit_string = false;
        self.can_use_sel_key = true;
        self.can_use_space_as_page_key = true;
        self.end_key_list = Vec::new();
        self.use_end_key = false;
        self.use_dayi_symbols = false;
        self.dayisymbolsmode = false;
        self.auto_show_cand_when_max_char = false;
        self.last_commit_string = String::new();
        self.last_composition_char_length = 0;
        self.menutype = 0;
        self.reset_menu_cand = false;
        self.keep_composition = false;
        self.keep_type = String::new();

        self.homophonemode = false;
        self.homophoneselpinyinmode = false;
        self.homophone_char = String::new();
        self.homophone_str = String::new();
        self.is_homophone_chardefs = false;
        self.homophonecandidates = Vec::new();

        self.show_message_on_key_up = false;
        self.hide_message_on_key_up = false;
        self.on_key_up_message = String::new();
        self.re_load_cin_table = false;
        self.r_cin_file_not_exist = false;
        self.caps_states = self.get_key_state(VK_CAPITAL) != 0;

        let mut list = Vec::new();
        for i in 0x3105..0x311A {
            list.push(char::from_u32(i).unwrap().to_string());
        }
        for i in 0x3127..0x312A {
            list.push(char::from_u32(i).unwrap().to_string());
        }
        for i in 0x311A..0x3127 {
            list.push(char::from_u32(i).unwrap().to_string());
        }
        for c in ['\u{02D9}', '\u{02CA}', '\u{02C7}', '\u{02CB}'] {
            list.push(c.to_string());
        }
        self.bopomofolist = list;
    }
}

// ---------------------------------------------------------------------------
// 大易 (python/input_methods/chedayi/chedayi_ime.py) and 酷倉
// (python/input_methods/checj/checj_ime.py): CinBaseTextService subclasses that
// only differ in their settings, plus 大易's own onKeyDown prelude

pub const CHEDAYI_GUID: &str = "{e6943374-70f5-4540-aa0f-3205c7dcca84}";
pub const CHEDAYI_IME_DIR_NAME: &str = "chedayi";
pub const CHEDAYI_MAX_CHAR_LENGTH: i64 = 4;
pub const CHEDAYI_CIN_FILE_LIST: &[&str] = &["thdayi.json", "dayi4.json", "dayi3.json", "thdayi3.json"];

pub const CHECJ_GUID: &str = "{f828d2dc-81be-466e-9cfe-24bb03172693}";
pub const CHECJ_IME_DIR_NAME: &str = "checj";
pub const CHECJ_MAX_CHAR_LENGTH: i64 = 5;
pub const CHECJ_CIN_FILE_LIST: &[&str] = &[
    "checj.json",
    "mscj3.json",
    "mscj3-ext.json",
    "cj-ext.json",
    "cnscj.json",
    "thcj.json",
    "newcj3.json",
    "cj5.json",
    "newcj.json",
    "scj6.json",
    "cj-fast.json",
];

pub const CHEPHONETIC_GUID: &str = "{ec866ad1-a8f1-4845-858f-04942ffaf6cd}";
pub const CHEPHONETIC_IME_DIR_NAME: &str = "chephonetic";
pub const CHEPHONETIC_MAX_CHAR_LENGTH: i64 = 4;
pub const CHEPHONETIC_CIN_FILE_LIST: &[&str] =
    &["thphonetic.json", "CnsPhonetic.json", "bpmf.json"];

/// PH:28 kbtypelist: the keys of each keyboard layout, in the order of the
/// standard layout's (cfg.keyboardLayout indexes it)
pub const CHEPHONETIC_KBTYPELIST: &[&str] = &[
    "1qaz2wsxedcrfv5tgbyhnujm8ik,9ol.0p;/-7634", // standard kb
    "bpmfdtnlvkhg7c,./j;'sexuaorwiqzy890-=1234", // ET
    "1234567890-qwertyuiopasdfghjkl;zxcvbn/m,.", // IBM
    "2wsx3edcrfvtgb6yhnujm8ik,9ol.0p;/-['=1qaz", // Gin-yieh
];

/// PH:34 zhuintab: the standard-layout keys of each part of a syllable
pub const CHEPHONETIC_ZHUINTAB: &[&str] = &[
    "1qaz2wsxedcrfv5tgbyhn", // ㄅㄆㄇㄈㄉㄊㄋㄌㄍㄎㄏㄐㄑㄒㄓㄔㄕㄖㄗㄘㄙ
    "ujm",                   // ㄧㄨㄩ
    "8ik,9ol.0p;/-",         // ㄚㄛㄜㄝㄞㄟㄠㄡㄢㄣㄤㄥㄦ
    "7634",                  // ˙ˊˇˋ
];

/// DY:20 CheDayiTextService / checj_ime.py CheCJTextService /
/// PH:19 ChePhoneticTextService
pub struct CinBaseService {
    pub st: CbTs,
    /// 大易 runs DY:33-65 before CinBase.onKeyDown; 酷倉 uses CinBase.onKeyDown as is
    pub dayi: bool,
    /// 注音 keeps endKeyList in step with the keyboard layout (PH:48)
    pub phonetic: bool,
}

/// PH:24-46 ChePhoneticTextService.__init__ after CinBaseTextService.__init__
fn chephonetic_init(st: &mut CbTs) -> Result<(), String> {
    st.keyboard_layout = cfg_keyboard_layout(&st.cfg)?;
    st.kbtypelist = CHEPHONETIC_KBTYPELIST
        .iter()
        .map(|s| s.to_string())
        .collect();
    st.zhuintab = CHEPHONETIC_ZHUINTAB.iter().map(|s| s.to_string()).collect();
    st.use_end_key = true;
    st.auto_show_cand_when_max_char = true;
    st.end_key_list = chephonetic_end_key_list(&st.kbtypelist, st.keyboard_layout)?;
    Ok(())
}

/// `cfg.keyboardLayout`: not a CinBaseConfig attribute, it comes from the
/// shipped config.json (AttributeError without it). Used as a list index, so
/// only an int (a bool is one in Python) is accepted.
fn cfg_keyboard_layout(cfg: &CinBaseConfig) -> Result<i64, String> {
    match cfg.get("keyboardLayout") {
        None => Err(attr_error("keyboardLayout")),
        Some(Value::Bool(b)) => Ok(b as i64),
        Some(Value::Number(n)) if n.is_i64() => Ok(n.as_i64().unwrap_or(0)),
        Some(_) => Err("TypeError: list indices must be integers or slices".into()),
    }
}

/// PH:42-46 endKeyList: the last four keys (the tones) of the layout
/// (`kbtypelist[keyboardLayout][-4:]`, indexed like a Python list)
fn chephonetic_end_key_list(
    kbtypelist: &[String],
    keyboard_layout: i64,
) -> Result<Vec<String>, String> {
    let layout = pyutil::py_list_get(kbtypelist, keyboard_layout)?;
    Ok(pyutil::py_chars(&pyutil::py_slice(&layout, Some(-4), None)))
}

/// Kept for code that names the 大易 service
pub type CheDayiTextService = CinBaseService;

/// DY:28 initTextServiceExtra: must run before initCinBaseContext so the
/// dsymbols table is loaded
fn chedayi_init_text_service_extra(st: &mut CbTs) {
    st.use_dayi_symbols = true;
    st.sel_dayi_symbol_char_type = 0;
}

/// IB:103 the default initTextServiceExtra hook does nothing
fn no_init_text_service_extra(_st: &mut CbTs) {}

impl CinBaseService {
    pub fn new(client: ClientInfo) -> Result<CinBaseService, String> {
        let st = CbTs::new(
            client,
            CHEDAYI_IME_DIR_NAME,
            CHEDAYI_MAX_CHAR_LENGTH,
            CHEDAYI_CIN_FILE_LIST,
            chedayi_init_text_service_extra,
        )?;
        Ok(CinBaseService {
            st,
            dayi: true,
            phonetic: false,
        })
    }

    pub fn new_checj(client: ClientInfo) -> Result<CinBaseService, String> {
        let st = CbTs::new(
            client,
            CHECJ_IME_DIR_NAME,
            CHECJ_MAX_CHAR_LENGTH,
            CHECJ_CIN_FILE_LIST,
            no_init_text_service_extra,
        )?;
        Ok(CinBaseService {
            st,
            dayi: false,
            phonetic: false,
        })
    }

    pub fn new_chephonetic(client: ClientInfo) -> Result<CinBaseService, String> {
        let mut st = CbTs::new(
            client,
            CHEPHONETIC_IME_DIR_NAME,
            CHEPHONETIC_MAX_CHAR_LENGTH,
            CHEPHONETIC_CIN_FILE_LIST,
            no_init_text_service_extra,
        )?;
        chephonetic_init(&mut st)?;
        Ok(CinBaseService {
            st,
            dayi: false,
            phonetic: true,
        })
    }
}

/// IB:108-150: CinBaseTextService forwards every event to CinBase.
impl Service for CinBaseService {
    fn ts(&mut self) -> &mut TextService {
        &mut self.st.ts
    }

    fn check_config_change(&mut self) -> Result<(), String> {
        self.st.check_config_change()?;
        // PH:48 a changed keyboard layout moves the tone (end) keys
        if self.phonetic {
            let layout = cfg_keyboard_layout(&self.st.cfg)?;
            if self.st.keyboard_layout != layout {
                self.st.keyboard_layout = layout;
                self.st.end_key_list = chephonetic_end_key_list(&self.st.kbtypelist, layout)?;
            }
        }
        Ok(())
    }

    fn on_activate(&mut self) -> Result<(), String> {
        self.st.on_activate()
    }

    fn on_deactivate(&mut self) -> Result<(), String> {
        self.st.end_learning_run();
        crate::learned::shared().borrow_mut().save(true);
        self.st.on_deactivate()
    }

    fn filter_key_down(&mut self, ev: &KeyEvent) -> Result<Value, String> {
        // 個人聯想清單開著：選字鍵選聯想詞，其他鍵先關清單再照平常處理
        self.st.learned_key_eaten = None;
        self.st.learned_pending.clear();
        let mut closed_list = false;
        if self.st.learned_list_open() {
            if let Some(index) = self.st.learned_pick_index(ev) {
                self.st.learned_key_eaten = Some(index);
                self.st.last_key_down_code = ev.key_code;
                return Ok(json!(true));
            }
            if !learned_list::is_modifier(ev.key_code) && !self.st.is_grace_space(ev) {
                self.st.close_learned_list();
                closed_list = true;
            }
        }
        // 內建聯想詞清單開著時 TSF 有一個空的組字範圍（只為了定位候選窗）。Windows Terminal
        // 在組字中不把按鍵交給程式，所以清單關掉、鍵交給程式時，要和個人聯想清單一樣在回覆帶
        // 空的組字字串，DLL 先結束組字再把鍵送回。清單不處理、也不會開始組字的鍵（Backspace、
        // Enter、Delete、Tab、F1–F12、Insert、NumLock 開著的數字鍵盤…）在這裡就關清單；
        // Ctrl／Alt 快捷鍵由 filter_key_down 關清單（Ctrl+符號鍵仍是符號輸入），下面一起處理。
        let phrase_list_was_open = learned_list::rust_only_behavior() && self.st.is_phrase_list_open();
        if phrase_list_was_open && self.st.phrase_list_passes_key(ev) {
            self.st.close_phrase_list();
            closed_list = true;
        }
        let handled = self.st.filter_key_down(ev)?;
        if phrase_list_was_open && !handled && !self.st.is_phrase_list_open() {
            closed_list = true;
        }
        if closed_list && !handled && !self.st.ts.is_composing() {
            // 清單開著時 TSF 有一個空的組字範圍（只為了定位候選窗）。鍵交給程式前
            // 要先結束它：filterKeyDown 的回覆沒有 edit session，只收起候選窗的話
            // 範圍還在，Chromium 會把貼上（Ctrl+V）的字包進範圍，下一個鍵就把它刪掉。
            // 回覆帶空的組字字串，DLL 會吃下這個鍵、結束組字後再把鍵送回程式
            // （和組字中按 Ctrl+V 一樣）。
            self.st.ts.set_composition_string("");
        }
        self.st
            .learn_after_request(if handled { None } else { Some(ev) }, false);
        Ok(json!(handled))
    }

    fn on_key_down(&mut self, ev: &KeyEvent) -> Result<Value, String> {
        if let Some(index) = self.st.learned_key_eaten {
            self.st.pick_learned(index);
            self.st.learn_after_request(None, true);
            return Ok(json!(true));
        }
        let handled = if self.dayi {
            self.st.chedayi_on_key_down(ev)?
        } else {
            self.st.on_key_down(ev)?
        };
        self.st
            .learn_after_request(if handled { None } else { Some(ev) }, true);
        self.st.hint_shift_for_phrase_list();
        self.st.drop_hidden_list_behind_message();
        Ok(json!(handled))
    }

    fn select_candidate(&mut self, index: usize) -> Result<bool, String> {
        if self.st.learned_list_open() {
            if index >= self.st.learned_list.len() {
                return Ok(false);
            }
            self.st.pick_learned(index);
            self.st.learn_after_request(None, true);
            return Ok(true);
        }
        // 送字後結束組字（onCompositionTerminated）會清掉 candidate_list，但候選窗還顯示著
        // 聯想清單，按鍵處理時會重新算；所以聯想清單有幾個也要重新算
        let phrase_list = self.st.is_phrase_list_open();
        let count = if phrase_list {
            self.st.phrase_page_len()
        } else {
            self.st.ts.candidate_list.len()
        };
        if !self.st.ts.show_candidates || index >= count {
            return Ok(false);
        }
        self.st.learned_key_eaten = None;
        self.st.skip_space_deadline = 0.0;
        self.st.set_candidate_cursor(index as i64);
        if !phrase_list {
            // Enter 送出反白的那個
            let handled = self.on_key_down(&KeyEvent::plain(VK_RETURN, 0x0D))?;
            return Ok(pyutil::py_truthy(&handled));
        }
        // 聯想清單用空白送出反白的那個；設定成「空白翻頁」時也要能選
        let pages = std::mem::replace(&mut self.st.switch_page_with_space, false);
        let handled = self.on_key_down(&KeyEvent::plain(VK_SPACE, 0x20));
        self.st.switch_page_with_space = pages;
        Ok(pyutil::py_truthy(&handled?))
    }

    fn filter_key_up(&mut self, ev: &KeyEvent) -> Result<Value, String> {
        if self.st.learned_key_eaten.is_some() && ev.key_code == self.st.last_key_down_code {
            return Ok(json!(true));
        }
        let handled = self.st.filter_key_up(ev)?;
        // 有備好的聯想詞：要收到 onKeyUp 才能顯示
        Ok(json!(handled || !self.st.learned_pending.is_empty()))
    }

    fn on_key_up(&mut self, ev: &KeyEvent) -> Result<Option<Value>, String> {
        if self.st.learned_key_eaten.is_some() && ev.key_code == self.st.last_key_down_code {
            self.st.learned_key_eaten = None;
            self.st.last_key_down_code = 0;
            self.st.open_learned_pending();
            return Ok(None);
        }
        self.st.on_key_up(ev)?;
        self.st.learn_after_request(None, false);
        self.st.open_learned_pending();
        self.st.hint_shift_for_phrase_list();
        Ok(None)
    }

    fn on_preserved_key(&mut self, guid: &str) -> Result<Value, String> {
        Ok(json!(self.st.on_preserved_key(guid)?))
    }

    fn on_command(&mut self, id: &Value, kind: &Value) -> Result<(), String> {
        if pyutil::py_eq_int(id, ID_CLEAR_LEARNED) {
            self.st.clear_learned();
            return Ok(());
        }
        self.st.end_learning_run();
        self.st.on_command(id, kind)
    }

    fn on_menu(&mut self, button_id: &Value) -> Result<Option<Value>, String> {
        self.st.on_menu(button_id)
    }

    fn on_keyboard_status_changed(&mut self, opened: bool) -> Result<(), String> {
        self.st.end_learning_run();
        self.st.ts.keyboard_open = opened;
        self.st.on_keyboard_status_changed(opened)
    }

    fn on_composition_terminated(&mut self, forced: bool) -> Result<(), String> {
        // 每次正常送字後都會收到不是被迫的結束組字，這一串照樣接下去
        if forced {
            self.st.end_learning_run();
        }
        self.st.ts.base_on_composition_terminated();
        self.st.on_composition_terminated(forced)?;
        // 候選窗被收起來了，清單就不能再選
        if !self.st.ts.show_candidates {
            self.st.learned_list.clear();
        }
        Ok(())
    }

    fn on_kill_focus(&mut self) -> Result<(), String> {
        self.st.end_learning_run();
        self.st.ts.base_on_kill_focus();
        self.st.on_composition_terminated(true)
    }
}

/// serviceManager.createService for the IMEs this backend implements.
pub fn create_service(guid: &str, client: &ClientInfo) -> Result<Option<Box<dyn Service>>, String> {
    if guid == CHEDAYI_GUID {
        return Ok(Some(Box::new(CinBaseService::new(client.clone())?)));
    }
    if guid == CHECJ_GUID {
        return Ok(Some(Box::new(CinBaseService::new_checj(client.clone())?)));
    }
    if guid == CHEPHONETIC_GUID {
        return Ok(Some(Box::new(CinBaseService::new_chephonetic(
            client.clone(),
        )?)));
    }
    Ok(None)
}
