"""Regression tests for CinBase states that did not raise but left the IME in a
wrong or stuck state (keys eaten, stale lists on screen, the wrong item picked).
Driven through handleRequest with the real 大易/酷倉 tables (cinbase_harness).
"""

import io
import os
import time
import unittest

import cinbase_harness as h
from cinbase import ID_MODE_ICON, ID_SWITCH_LANG, ID_SWITCH_SHAPE, CHINESE_MODE, ENGLISH_MODE
from cinbase import FULLSHAPE_MODE, HALFSHAPE_MODE, SHIFT_SPACE_GUID


def setUpModule():
    global _appdata, _real_play
    _appdata = h.IsolatedAppData()
    _real_play = h.cinbase.winsound.PlaySound
    h.cinbase.winsound.PlaySound = lambda *a, **k: None


def tearDownModule():
    h.cinbase.winsound.PlaySound = _real_play
    _appdata.close()


def show_phrases_after_commit(ime="chedayi"):
    # autoCommitSingleCandidate off: ' (大易's first selection key) is also a root
    # with the single candidate 號, which the shipped setting commits at once
    service = h.make_service(ime, showPhrase=True, directShowCand=True, autoCommitSingleCandidate=False)
    commits, _ = h.type_keys(service, ["x", "SPACE"])
    assert len(commits) == 1, commits
    assert service.phrasemode and service.candidateList, "phrase list not shown"
    return service


@h.requires_tables
class ModeSwitchTests(unittest.TestCase):
    def test_language_button_mid_composition(self):
        for command in (ID_MODE_ICON, ID_SWITCH_LANG):
            with self.subTest(command=command):
                service = h.make_service("chedayi", directShowCand=True)
                h.type_keys(service, ["x"])
                self.assertTrue(service.showCandidates)
                h.request(service, "onCommand", id=command, type=0)
                self.assertEqual(service.langMode, ENGLISH_MODE)
                self.assertEqual(service.compositionChar, "")
                self.assertFalse(service.showCandidates)
                # English letters reach the application again
                reply = h._send(service, "filterKeyDown", h.key_event("b"), "b")
                self.assertFalse(reply.get("return"))

    def test_shift_toggle_closes_the_phrase_list(self):
        service = show_phrases_after_commit()
        h.press(service, "SHIFT")
        self.assertEqual(service.langMode, ENGLISH_MODE)
        self.assertFalse(service.phrasemode)
        self.assertFalse(service.showCandidates)

    def test_mode_switch_shows_no_prompt(self):
        # 「中文模式／英數模式」提示已移除：新版候選窗沒有計時器，切到英數模式後輸入法
        # 不再處理按鍵，提示會一直留在畫面上。舊設定檔裡的 hidePromptMessages 不再有作用
        service = h.make_service("chedayi", user_config={"hidePromptMessages": False})
        up = h.key_event("SHIFT", down=False)
        h._send(service, "filterKeyDown", h.key_event("SHIFT"), "SHIFT")
        h._send(service, "filterKeyUp", up, "SHIFT")
        reply = h._send(service, "onKeyUp", up, "SHIFT")
        self.assertEqual(service.langMode, ENGLISH_MODE)
        self.assertNotIn("showMessage", reply)
        self.assertNotIn("candidateMessage", reply)

    def test_keyboard_reopen_forgets_the_phrase_list(self):
        service = show_phrases_after_commit()
        h.request(service, "onKeyboardStatusChanged", opened=False)
        h.request(service, "onKeyboardStatusChanged", opened=True)
        commits, _ = h.type_keys(service, ["'"])   # 大易's first selection key
        self.assertEqual(commits, [])
        self.assertEqual(service.langMode, CHINESE_MODE)


@h.requires_tables
class ShiftSpaceTests(unittest.TestCase):
    """Shift + 空白鍵切換全形/半形。以前大易/酷倉一律宣告並吃掉這個鍵：鍵盤關閉
    （Ctrl+Space）時打英文的空白不見、偷偷切成全形，也沒有新酷音那樣的開關。"""

    def activate(self, ime="chedayi", **config):
        service = h.make_service(ime, user_config=config or None)
        reply = h.request(service, "onActivate", isKeyboardOpen=True)
        return service, reply

    def shift_space(self, service):
        return h.request(service, "onPreservedKey", guid=SHIFT_SPACE_GUID).get("return")

    def apply_user_config(self, service, config):
        """Save config.json the way the settings page does and send the next
        request: checkConfigChange notices the new file and applies it."""
        path = h.write_user_config(service.imeDirName, config)
        self.addCleanup(h.remove_user_config, service.imeDirName)
        # time.time() 約 15 ms 才跳一次，連續兩次存檔可能拿到同一個 mtime
        self.stamp = max(getattr(self, "stamp", 0.0), time.time() + 10) + 1
        os.utime(path, (self.stamp, self.stamp))
        service.cfg._lastUpdateTime = 0.0      # not 3 seconds since the last read
        return h.request(service, "ping")

    def test_open_keyboard_toggles_the_shape(self):
        for ime in ("chedayi", "checj"):
            with self.subTest(ime=ime):
                service, reply = self.activate(ime)
                self.assertEqual([key["guid"] for key in reply.get("addPreservedKey", [])],
                                 [SHIFT_SPACE_GUID])
                self.assertTrue(self.shift_space(service))
                self.assertEqual(service.shapeMode, FULLSHAPE_MODE)

    def test_closed_keyboard_passes_it_on(self):
        for ime in ("chedayi", "checj"):
            with self.subTest(ime=ime):
                service, _ = self.activate(ime)
                h.request(service, "onKeyboardStatusChanged", opened=False)
                self.assertFalse(self.shift_space(service))
                h.request(service, "onKeyboardStatusChanged", opened=True)
                self.assertEqual(service.shapeMode, HALFSHAPE_MODE)

    def test_disabled_at_startup_passes_it_on(self):
        # 「預設以停用輸入法模式啟動」：啟用時鍵盤就是關的
        service, _ = self.activate(disableOnStartup=True)
        self.assertFalse(service.keyboardOpen)
        self.assertFalse(self.shift_space(service))
        self.assertEqual(service.shapeMode, HALFSHAPE_MODE)

    def test_option_off_does_not_claim_the_key(self):
        service, reply = self.activate(enableShiftSpace=False)
        self.assertNotIn("addPreservedKey", reply)
        self.assertFalse(self.shift_space(service))
        self.assertEqual(service.shapeMode, HALFSHAPE_MODE)
        self.assertNotIn("removePreservedKey", h.request(service, "onDeactivate"))

    def test_shape_button_works_without_the_shortcut(self):
        service, _ = self.activate(enableShiftSpace=False)
        h.request(service, "onCommand", id=ID_SWITCH_SHAPE, type=0)
        self.assertEqual(service.shapeMode, FULLSHAPE_MODE)

    def test_turning_the_option_off_and_on_while_active(self):
        service, _ = self.activate()
        reply = self.apply_user_config(service, {"enableShiftSpace": False})
        self.assertEqual(reply.get("removePreservedKey"), [SHIFT_SPACE_GUID])
        self.assertNotIn("addPreservedKey", reply)
        self.assertFalse(self.shift_space(service))
        self.assertEqual(service.shapeMode, HALFSHAPE_MODE)

        reply = self.apply_user_config(service, {"enableShiftSpace": True, "candPerPage": 5})
        self.assertEqual([key["guid"] for key in reply.get("addPreservedKey", [])], [SHIFT_SPACE_GUID])
        self.assertTrue(self.shift_space(service))

        # 其他設定改變時不重複宣告（libIME2 會把同一個 GUID 登記兩次）
        reply = self.apply_user_config(service, {"enableShiftSpace": True, "candPerPage": 4})
        self.assertNotIn("addPreservedKey", reply)
        self.assertEqual(h.request(service, "onDeactivate").get("removePreservedKey"), [SHIFT_SPACE_GUID])


@h.requires_tables
class PhraseListTests(unittest.TestCase):
    def test_new_composition_does_not_show_the_old_phrases(self):
        for ime, keys in (("chedayi", ["x", "SPACE", "SPACE", "a"]),
                          ("checj", ["m", "f", "SPACE", "SPACE", "a"])):
            with self.subTest(ime=ime):
                service = h.make_service(ime, showPhrase=True, directShowCand=False)
                commits, _ = h.type_keys(service, keys[:-1])
                self.assertEqual(len(commits), 1)
                phrases = list(service.candidateList)
                self.assertTrue(phrases)
                h.type_keys(service, keys[-1:])
                self.assertEqual(service.compositionChar, keys[-1])
                self.assertFalse(service.showCandidates and service.candidateList == phrases)

    def test_backtick_opens_the_menu_while_the_list_is_open(self):
        # ` is also a 大易 root (巷): with the list open it became that root
        service = show_phrases_after_commit()
        commits, _ = h.type_keys(service, ["`"])
        self.assertEqual(commits, [])
        self.assertTrue(service.multifunctionmode)
        self.assertFalse(service.phrasemode)

    def test_enter_and_backspace_go_to_the_application(self):
        for key in ("ENTER", "BACK"):
            with self.subTest(key=key):
                service = show_phrases_after_commit()
                reply = h.press(service, key)
                self.assertIs(reply.get("return"), False)
                self.assertFalse(service.phrasemode)
                self.assertIs(reply.get("showCandidates"), False)

    def test_buffer_mode_keys_after_the_list(self):
        def start():
            service = h.make_service("chedayi", showPhrase=True, directShowCand=True,
                                     compositionBufferMode=True, autoCommitSingleCandidate=False)
            h.type_keys(service, ["x", "SPACE"])
            self.assertTrue(service.phrasemode)
            self.assertEqual(service.compositionBufferString, "水")
            return service
        # Enter commits the buffer (it only closed the list)
        service = start()
        commits, _ = h.type_keys(service, ["ENTER"])
        self.assertEqual(commits, ["水"])
        # = starts a 大易 symbol without dropping the buffered character
        service = start()
        h.type_keys(service, ["=", "0"])
        self.assertEqual(service.compositionBufferString, "水０")
        commits, _ = h.type_keys(service, ["ENTER", "ENTER"])   # pick ０, then commit the buffer
        self.assertEqual(commits, ["水０"])
        # Backspace edits the buffer, Esc only closes the list
        service = start()
        h.type_keys(service, ["BACK"])
        self.assertEqual(service.compositionBufferString, "")
        service = start()
        h.type_keys(service, ["ESC"])
        self.assertFalse(service.phrasemode)
        self.assertEqual(service.compositionBufferString, "水")

    def test_app_shortcut_closes_the_phrase_list(self):
        service = show_phrases_after_commit()
        reply = h._send(service, "filterKeyDown", h.key_event("s", ctrl=True), "Ctrl+S")
        self.assertFalse(reply.get("return"))
        self.assertIs(reply.get("showCandidates"), False)
        self.assertFalse(service.phrasemode)

    def test_app_shortcut_while_composing_ends_the_composition(self):
        # Ctrl+V while composing used to go to the application with the roots
        # still there: the application pasted over the composition or ended it,
        # and the typed text was lost. The roots are dropped (nothing chosen yet)
        # and the composition ends in filterKeyDown, which lets the key through: a
        # key answered as eaten never reaches the application (CUAS turns it into
        # VK_PROCESSKEY), so the C++ side applies the reply in this key's edit
        # session and hands the key on
        for ime in ("chedayi", "checj"):
            with self.subTest(ime=ime):
                service = h.make_service(ime)
                h.type_keys(service, ["a", "b"])
                self.assertTrue(service.candidateList)
                reply = h._send(service, "filterKeyDown", h.key_event("v", ctrl=True), "Ctrl+V")
                self.assertIs(reply.get("return"), False)     # the application gets Ctrl+V
                self.assertNotIn("commitString", reply)
                self.assertEqual(reply.get("compositionString"), "")
                self.assertEqual(service.compositionChar, "")
                self.assertFalse(service.showCandidates)
                commits, _ = h.type_keys(service, ["a", "SPACE"])
                self.assertEqual(len(commits), 1)

    def test_ctrl_arrow_while_composing_keeps_the_roots(self):
        # only Ctrl/Alt with a letter ends the composition
        service = h.make_service("chedayi")
        h.type_keys(service, ["a", "b"])
        reply = h._send(service, "filterKeyDown", h.key_event("LEFT", ctrl=True), "Ctrl+Left")
        self.assertFalse(reply.get("return"))
        self.assertEqual(service.compositionChar, "ab")

    def test_app_shortcut_in_buffer_mode_commits_the_chosen_characters(self):
        # 組字區模式: the characters already chosen are committed, the roots typed
        # after them dropped
        service = h.make_service("chedayi", compositionBufferMode=True)
        h.type_keys(service, ["x", "SPACE", "a", "SPACE", "b"])
        self.assertEqual(service.compositionBufferString[:2], "水人")
        reply = h._send(service, "filterKeyDown", h.key_event("v", ctrl=True), "Ctrl+V")
        self.assertIs(reply.get("return"), False)
        self.assertEqual(reply.get("commitString"), "水人")
        self.assertEqual(reply.get("compositionString"), "")
        self.assertEqual(service.compositionBufferString, "")
        self.assertFalse(service.isComposing())


@h.requires_tables
class FunctionMenuTests(unittest.TestCase):
    def test_toggle_whose_state_changed_while_the_menu_was_open(self):
        service = h.make_service("chedayi")
        for _ in range(3):
            h.press(service, "`")
            if "特殊符號" in (service.candidateList or []):
                break
        toggles = next(item for item in service.candidateList if "功能開關" in item)
        h.press(service, service.selKeys[service.candidateList.index(toggles)])
        item = next(item for item in service.candidateList if "聯想字詞" in item)
        before = service.showPhrase
        service.showPhrase = not before     # changed in the settings page meanwhile
        h.press(service, service.selKeys[service.candidateList.index(item)])   # used to raise ValueError
        self.assertEqual(service.showPhrase, before)

    def test_toggle_page_says_the_switches_are_temporary(self):
        # 開關只改這個程式、不存檔，存任何設定後也會變回設定值；以前頁面上只寫
        # 「選單 功能開關」，看起來像是改了設定卻「沒存到」
        for ime in ("chedayi", "checj"):
            with self.subTest(ime=ime):
                service = h.make_service(ime)
                for _ in range(3):
                    h.press(service, "`")
                    if "特殊符號" in (service.candidateList or []):
                        break
                toggles = next(item for item in service.candidateList if "功能開關" in item)
                reply = h.press(service, service.selKeys[service.candidateList.index(toggles)])
                header = "選單 功能開關（暫時，只影響這個程式）"
                self.assertEqual(reply.get("candidateHeader"), header)
                item = next(item for item in service.candidateList if "聯想字詞" in item)
                reply = h.press(service, service.selKeys[service.candidateList.index(item)])
                self.assertEqual(reply.get("candidateHeader"), header)
                reply = h.press(service, "BACK")
                self.assertEqual(reply.get("candidateHeader"), "選單 功能選單")

    def test_settings_item_is_not_started_by_tests(self):
        # 選單的「開啟設定視窗…」用 ShellExecuteW 執行 configtool.py，它會打開使用者的
        # 瀏覽器，而且頁面開著就不會結束。游標 fuzz 測試會按到這一項：以前每跑一次
        # 完整測試就多開兩個設定頁。IsolatedAppData 必須把它換成記錄，先確認再按
        self.assertTrue(h.launches_blocked())
        start = len(_appdata.launches)
        service = h.make_service("chedayi")
        for _ in range(3):
            h.press(service, "`")
            if "特殊符號" in (service.candidateList or []):
                break
        settings = next(item for item in service.candidateList
                        if h.cinbase.menu.mainMenuId(item) == "settings")
        h.press(service, service.selKeys[service.candidateList.index(settings)])
        launches = _appdata.launches[start:]
        self.assertEqual(len(launches), 1, launches)
        name, args = launches[0]
        self.assertEqual(name, "ShellExecuteW")
        self.assertTrue(args[3].endswith('configtool.py" config chedayi'), args)
        self.assertFalse(service.showmenu)


def open_function_menu(service):
    for _ in range(3):
        h.press(service, "`")
        if "特殊符號" in (service.candidateList or []):
            return
    raise AssertionError("function menu not shown: %r" % service.candidateList)


def pick(service, item):
    return h.press(service, service.selKeys[service.candidateList.index(item)])


def page_items(service):
    return [item for item in service.candidateList if item != h.cinbase.menu.BACK_ITEM]


class SingleSymbolLineParserTests(unittest.TestCase):
    """symbols.dat / flangs.dat 裡沒有「=」的行是直接送出的項目，不是分類。"""

    def test_lines_without_a_separator_are_items(self):
        for parser in (h.cinbase.symbols, h.cinbase.flangs):
            with self.subTest(parser=parser.__name__):
                table = parser(io.StringIO("…\n※\n常用符號=，、\n❤️\n"))
                self.assertEqual(table.getKeyNames(), ["…", "※", "常用符號", "❤️"])
                self.assertEqual([table.isLeaf(k) for k in table.getKeyNames()], [True, True, False, True])
                self.assertEqual(table.getCharDef("…"), ["…"])
                self.assertEqual(table.getCharDef("❤️"), ["❤️"])
                self.assertEqual(table.getCharDef("常用符號"), ["，", "、"])

    def test_a_category_of_the_same_name_wins(self):
        for parser in (h.cinbase.symbols, h.cinbase.flangs):
            with self.subTest(parser=parser.__name__):
                table = parser(io.StringIO("箭頭\n箭頭=←→\n"))
                self.assertFalse(table.isLeaf("箭頭"))
                self.assertEqual(table.getCharDef("箭頭"), ["←", "→"])

    def test_space_separated_lines_stay_categories(self):
        table = h.cinbase.symbols(io.StringIO("希臘 αβ\n"))
        self.assertFalse(table.isLeaf("希臘"))
        self.assertEqual(table.getCharDef("希臘"), ["α", "β"])


@h.requires_tables
class SingleSymbolMenuItemTests(unittest.TestCase):
    """內建 symbols.dat 前兩行是「…」「※」：以前當成只含自己的分類，選了只開出
    「↩ 返回、…」的子頁（標題「特殊符號 › …」），要再選一次才送出。"""

    def test_top_level_symbols_commit_at_once(self):
        for ime in ("chedayi", "checj"):
            for symbol in ("…", "※"):
                with self.subTest(ime=ime, symbol=symbol):
                    service = h.make_service(ime)
                    open_function_menu(service)
                    pick(service, "特殊符號")
                    reply = pick(service, symbol)
                    self.assertEqual(reply.get("commitString"), symbol)
                    self.assertFalse(service.showmenu)

    def test_categories_still_open_a_page(self):
        service = h.make_service("chedayi")
        open_function_menu(service)
        pick(service, "特殊符號")
        reply = pick(service, "常用符號")
        self.assertNotIn("commitString", reply)
        self.assertEqual(reply.get("candidateHeader"), "選單 特殊符號 › 常用符號")

    def test_composition_buffer_mode(self):
        service = h.make_service("chedayi", compositionBufferMode=True)
        open_function_menu(service)
        pick(service, "特殊符號")
        pick(service, "…")
        self.assertFalse(service.showmenu)
        self.assertEqual(service.compositionBufferString, "…")
        h.type_keys(service, ["LEFT", "DOWN"])      # 回到這個符號重新選
        self.assertIn("…", service.candidateList)
        h.type_keys(service, ["ESC"])
        commits, _ = h.type_keys(service, ["ENTER"])
        self.assertEqual(commits, ["…"])

    def test_user_foreign_text_item(self):
        ime_dir = _appdata.ime_dir("chedayi")
        path = os.path.join(ime_dir, "flangs.dat")
        with open(path, "w", encoding="utf-8") as f:
            f.write("ß\n德語=äöü\n")
        try:
            service = h.make_service("chedayi")
            open_function_menu(service)
            pick(service, "外語文字")
            self.assertEqual(page_items(service), ["ß", "德語"])
            reply = pick(service, "ß")
            self.assertEqual(reply.get("commitString"), "ß")
            self.assertFalse(service.showmenu)
        finally:
            os.remove(path)


@h.requires_tables
class MenuLabelTests(unittest.TestCase):
    def test_symbol_category_names(self):
        # 「Unicode」看不出是什麼（內容是 ♨☀♠♥♪☺ 等雜項符號）
        service = h.make_service("chedayi")
        open_function_menu(service)
        pick(service, "特殊符號")
        self.assertIn("其他符號", service.menucandidates)      # every page, not only the first
        self.assertNotIn("Unicode", service.menucandidates)

    def test_emoji_category_names(self):
        # 錯字「易經八掛」；「表情符號」同時是主選單項目、表情符號頁的第一類，
        # 又是「其它符號」底下 ☹☺☻ 的名稱；「其它符號」也是它自己底下的一類
        service = h.make_service("chedayi")
        open_function_menu(service)
        pick(service, "表情符號")
        self.assertNotIn("表情符號", service.menucandidates)
        pick(service, "表情與手勢")
        self.assertEqual(page_items(service)[:2], ["表情", "貓咪"])
        h.press(service, "BACK")
        pick(service, "其他符號")
        names = service.menucandidates
        self.assertIn("易經八卦", names)
        self.assertNotIn("易經八掛", names)
        self.assertNotIn("表情符號", names)
        self.assertNotIn("其他符號", names)
        emoji = h.cinbase.CinBase.emoji
        self.assertEqual(emoji.getCharDef("miscellaneous", "臉孔"), ["☹", "☺", "☻"])
        self.assertEqual(emoji.getCharDef("miscellaneous", "易經八卦")[0], "☰")
        self.assertEqual(emoji.getCharDef("miscellaneous", "雜項")[:2], ["☎", "☏"])

    def test_emoji_tree_has_no_repeated_names(self):
        # 依 menutype 7 的位置對應：表情符號頁的第 i 類開出第 i 組名稱（調色盤直接是顏色）
        base = h.cinbase.CinBase
        emoji = base.emoji
        groups = (emoji.emoticons_keynames, emoji.pictographs_keynames, emoji.miscellaneous_keynames,
                  emoji.dingbats_keynames, emoji.transport_keynames)
        self.assertNotIn("表情符號", base.emojimenulist)
        for parent, children in zip(base.emojimenulist, groups):
            with self.subTest(parent=parent):
                self.assertNotIn(parent, children)
                self.assertNotIn("表情符號", children)

    def test_other_is_spelled_one_way(self):
        # 同一個選單樹裡「其他」「其它」混著用：特殊符號頁是「其他符號」，表情符號頁是
        # 「其它符號」。一律寫成「其他」
        base = h.cinbase.CinBase
        emoji = base.emoji
        service = h.make_service("chedayi")
        names = (list(base.emojimenulist) + emoji.emoticons_keynames + emoji.pictographs_keynames
                 + emoji.miscellaneous_keynames + emoji.dingbats_keynames + emoji.transport_keynames
                 + service.symbols.getKeyNames() + service.flangs.getKeyNames())
        self.assertEqual([name for name in names if "其它" in name], [])
        self.assertIn("其他符號", base.emojimenulist)
        self.assertIn("其他", emoji.pictographs_keynames)
        self.assertIn("其他", emoji.transport_keynames)


@h.requires_tables
class SelKeysSwitchTests(unittest.TestCase):
    """大易在每個新 client 的第一個鍵、進出 ` 功能選單時會換選字鍵。以前那個鍵放開時
    重送候選清單：頁碼（1/2）被清成空字串；候選窗沒在顯示時，重送的清單沒有
    showCandidates，C++ 端照樣秀出視窗卻不記成「顯示中」，切到別的程式也收不掉。
    按下時的回覆已帶 setSelKeys（C++ 先套用再畫清單），放開時什麼都不用送。"""

    def assertNoCandidateUpdate(self, up):
        for key in ("candidateList", "candidatePageInfo", "showCandidates"):
            self.assertNotIn(key, up)

    def open_function_menu(self, service):
        # 大易三碼的 ` 是字根「巷」，連按三次才是功能選單
        for _ in range(3):
            down, up = h.press_replies(service, "`")
            if "特殊符號" in (service.candidateList or []):
                return down, up
        self.fail("function menu not shown")

    def test_first_key_keeps_the_page_info(self):
        service = h.make_service("chedayi")
        down, up = h.press_replies(service, "x")
        self.assertIn("setSelKeys", down)                  # the key that switches the keys
        self.assertIs(down.get("showCandidates"), True)
        self.assertTrue(down.get("candidateList"))
        self.assertTrue(down.get("candidatePageInfo"))      # e.g. 1/2
        self.assertNoCandidateUpdate(up)

    def test_function_menu_is_shown_on_key_down(self):
        service = h.make_service("chedayi")
        h.type_keys(service, ["x", "SPACE"])                # the 大易 keys are in use
        down, up = self.open_function_menu(service)
        self.assertEqual(down.get("setSelKeys"), "1234567890")
        self.assertIs(down.get("showCandidates"), True)
        self.assertIn("選單", down.get("candidateHeader", ""))
        self.assertNoCandidateUpdate(up)                    # used to replace the menu header

    def test_escape_from_the_function_menu_leaves_no_window(self):
        service = h.make_service("chedayi")
        self.open_function_menu(service)
        down, up = h.press_replies(service, "ESC")
        self.assertIs(down.get("showCandidates"), False)
        self.assertIn("setSelKeys", down)
        self.assertNoCandidateUpdate(up)                    # used to resend the menu page

    def test_first_key_that_commits_leaves_no_window(self):
        for key, shift in (("a", True), ("~", False), ("+", False)):
            with self.subTest(key=key):
                service = h.make_service("chedayi")
                down, up = h.press_replies(service, key, shift=shift)
                self.assertTrue(down.get("commitString"))
                self.assertNoCandidateUpdate(up)


@h.requires_tables
class DayiSymbolTests(unittest.TestCase):
    def test_backspace_clears_the_symbol_prefix(self):
        service = h.make_service("chedayi", directShowCand=True)
        h.type_keys(service, ["=", "0"])
        self.assertEqual(service.compositionChar, "=0")
        h.type_keys(service, ["BACK"])
        self.assertEqual(service.compositionChar, "=")
        self.assertEqual(service.compositionString, "＝")
        h.type_keys(service, ["BACK"])
        self.assertEqual(service.compositionChar, "")
        commits, _ = h.type_keys(service, ["x", "SPACE"])
        self.assertEqual(len(commits), 1)

    def test_backspace_in_composition_buffer_mode(self):
        service = h.make_service("chedayi", compositionBufferMode=True, directShowCand=True)
        h.type_keys(service, ["x", "SPACE"])
        first = service.compositionBufferString
        self.assertEqual(len(first), 1)
        h.type_keys(service, ["=", "0", "BACK"])
        self.assertEqual(service.compositionBufferString, first + "＝")
        h.type_keys(service, ["BACK"])
        self.assertEqual(service.compositionBufferString, first)   # the earlier character stays


@h.requires_tables
class CompositionBufferTests(unittest.TestCase):
    def test_dead_roots_are_not_committed(self):
        keys = ["b", "l", "x", "SPACE", "ENTER"]    # "bl" is not the start of any 大易 code
        plain, _ = h.type_keys(h.make_service("chedayi"), keys[:-1])
        service = h.make_service("chedayi", compositionBufferMode=True)
        commits, _ = h.type_keys(service, keys)
        self.assertEqual(commits, plain)


@h.requires_tables
@unittest.skipUnless(os.path.exists(os.path.join(h.JSON_DIR, "thphonetic.json")), "thphonetic.json missing")
class HomophoneTests(unittest.TestCase):
    # 泰瑞大易四碼 (selCinType 0): in 大易三碼, the default table, ` is the root 巷,
    # so after a root it continues the code instead of opening the homophone list
    THDAYI = {"selCinType": 0}

    def test_reading_selection_key(self):
        service = h.make_service("chedayi", user_config=self.THDAYI, homophoneQuery=True, directShowCand=True)
        hcin = h._modules["chedayi"].HCinTable
        if hcin.cin is None:
            h.cinbase.LoadHCinTable(service, hcin).run()
        # find a candidate with 3+ readings on the first page of some root
        for root in "abcdefghijklmnopqrstuvwxyz":
            service = h.make_service("chedayi", user_config=self.THDAYI, homophoneQuery=True, directShowCand=True)
            h.type_keys(service, [root])
            char = service.candidateList[0] if service.candidateList else ""
            if char and hcin.cin.isHaveKey(char) and len(hcin.cin.getKeyList(char)) >= 3:
                break
        else:
            self.skipTest("no character with 3 readings found")
        h.press(service, "`")
        self.assertTrue(service.homophoneselpinyinmode)
        h.press(service, "'")        # 大易: the key labelled on the 2nd item
        self.assertEqual(service.homophonecandidates,
                         hcin.cin.getCharDef(hcin.cin.getKeyList(char)[1]))

    def test_disabled_when_backtick_is_a_root(self):
        # 大易三碼的 ` 是字根「巷」：打一、兩碼時 ` 是字根，打滿三碼後才會查同音字，
        # 時有時無，所以三碼一律不查（設定頁也停用）
        dayi3 = {"selCinType": 2}
        service = h.make_service("chedayi", user_config=dayi3, homophoneQuery=True, directShowCand=True)
        hcin = h._modules["chedayi"].HCinTable
        if hcin.cin is None:
            h.cinbase.LoadHCinTable(service, hcin).run()
        for code in ("aaa", "aab", "abc", "abd"):
            service = h.make_service("chedayi", user_config=dayi3, homophoneQuery=True, directShowCand=True)
            h.type_keys(service, list(code))
            if service.candidateList:
                break
        else:
            self.skipTest("no full 3-root code with candidates found")
        self.assertTrue(h.cinbase.menu.homophoneKeyIsRoot(service))
        h.press(service, "`")
        self.assertFalse(service.homophonemode)
        labels, attrs = h.cinbase.menu.buildToggleItems(service)
        self.assertNotIn("homophoneQuery", attrs)


@h.requires_tables
class SmallKeyHandlingTests(unittest.TestCase):
    def test_shift_backspace_while_composing(self):
        service = h.make_service("chedayi", directShowCand=True)
        h.type_keys(service, ["x", "a"])
        reply = h.press(service, "BACK", shift=True)
        self.assertTrue(reply.get("return"))       # handled, not passed to the application
        self.assertEqual(service.compositionChar, "x")

    def test_fullshape_keeps_non_ascii_characters(self):
        service = h.make_service("chedayi")
        for ch in "£äé":
            self.assertEqual(h.cinbase.CinBase.charCodeToFullshape(service, ord(ch), 0), ch)
            self.assertEqual(h.cinbase.CinBase.SymbolscharCodeToFullshape(ord(ch)), ch)
        self.assertEqual(h.cinbase.CinBase.charCodeToFullshape(service, ord("a"), ord("A")), "ａ")

    def test_wildcard_results_have_no_duplicates(self):
        # 酷倉 p* 與 *n 以前各有 2 個重複（同一字出現在多個相符的碼）
        for ime, pattern in (("checj", "p*"), ("checj", "*n"), ("chedayi", "a*")):
            with self.subTest(ime=ime, pattern=pattern):
                cin = h.make_service(ime).cin
                result = cin.getWildcardCharDefs(pattern, "*", 100)
                self.assertEqual(len(result), len(set(result)))


def auto_commit_code(service, with_phrases=False):
    """A code (lowercase letters only) with exactly one candidate that no longer
    code starts with: typing it commits that candidate when
    autoCommitSingleCandidate is on (大易三碼 3 roots, 酷倉 5 roots...).
    with_phrases: the candidate also has 聯想字詞, so the phrase list opens."""
    cin = service.cin
    for code in sorted(cin.chardefs):
        if (len(code) >= 3 and code.isascii() and code.isalpha() and code.islower()
                and len(cin.chardefs[code]) == 1 and not cin.hasLongerCharDefPrefix(code)):
            char = cin.chardefs[code][0]
            if with_phrases and not service.cinbase.phraseSuggestions(service, char):
                continue
            return code, char
    raise unittest.SkipTest("no suitable single-candidate code")


@h.requires_tables
class SpaceAfterAutoCommitTests(unittest.TestCase):
    """只有一個候選字時自動送出後，緊接著習慣多按的空白鍵要忽略（不打出空白）；
    隔一段時間、中間按了別的鍵、或沒開自動送出時，空白照常。"""

    def auto_commit(self, ime="chedayi", with_phrases=False, **overrides):
        config = {"selCinType": 2} if ime == "chedayi" else {}
        config.update(autoCommitSingleCandidate=True, **overrides)
        service = h.make_service(ime, user_config=config)
        if with_phrases:
            h.wait_for_phrase_table()
        code, char = auto_commit_code(service, with_phrases)
        commits, _ = h.type_keys(service, list(code))
        self.assertEqual(commits, [char], code)
        return service

    def assert_space_ignored(self, service):
        down, _ = h.press_replies(service, "SPACE")
        self.assertTrue(down.get("return"), "the Space was passed to the application")
        self.assertNotIn("commitString", down)

    def assert_space_passed(self, service):
        down, _ = h.press_replies(service, "SPACE")
        self.assertEqual(down, {}, "the Space was taken by the input method")

    def test_space_right_after_auto_commit_is_ignored_once(self):
        for ime in ("chedayi", "checj"):
            with self.subTest(ime=ime):
                service = self.auto_commit(ime)
                self.assert_space_ignored(service)
                self.assert_space_passed(service)   # a second Space is a real one

    def test_another_key_first_cancels_it(self):
        service = self.auto_commit()
        h.press(service, "LEFT")
        self.assert_space_passed(service)

    def test_space_after_a_pause_is_typed(self):
        service = self.auto_commit()
        service.skipSpaceDeadline = h.cinbase.time.monotonic() - 0.01
        self.assert_space_passed(service)

    def test_shift_space_is_not_taken(self):
        service = self.auto_commit()
        h.press(service, "SPACE", shift=True)
        self.assertEqual(service.skipSpaceDeadline, 0.0)
        self.assert_space_passed(service)

    def test_focus_loss_cancels_it(self):
        service = self.auto_commit()
        h.request(service, "onKillFocus")
        self.assert_space_passed(service)

    def test_space_only_tested_does_not_stay_armed(self):
        # TSF 可能只測試按鍵（filterKeyDown）而沒有真的送 onKeyDown；放開空白鍵後
        # 就不能再留著，否則之後刻意按的空白會被吃掉
        service = self.auto_commit()
        down = h.key_event("SPACE")
        self.assertTrue(h._send(service, "filterKeyDown", down, "SPACE").get("return"))
        h._send(service, "filterKeyUp", h.key_event("SPACE", down=False), "SPACE")
        self.assert_space_passed(service)

    def test_ignored_space_does_not_pick_a_phrase(self):
        # 聯想字詞開著時，那一下空白以前會選走第一個聯想詞
        for ime in ("chedayi", "checj"):
            with self.subTest(ime=ime):
                service = self.auto_commit(ime, with_phrases=True, showPhrase=True)
                self.assertTrue(service.isShowPhraseCandidates)
                phrases = list(service.candidateList)
                self.assert_space_ignored(service)
                self.assertTrue(service.isShowPhraseCandidates)
                self.assertEqual(list(service.candidateList), phrases)

    def test_mode_switch_by_mouse_cancels_it(self):
        # 用滑鼠點語言列切換中英文或全半形不會送按鍵，也要取消
        for command in (ID_MODE_ICON, ID_SWITCH_LANG, ID_SWITCH_SHAPE):
            with self.subTest(command=command):
                service = self.auto_commit()
                h.request(service, "onCommand", id=command, type=0)
                down = h.key_event("SPACE")
                filtered = h._send(service, "filterKeyDown", down, "SPACE").get("return")
                eaten = filtered and h._send(service, "onKeyDown", down, "SPACE")
                self.assertEqual(service.skipSpaceDeadline, 0.0)
                if command == ID_SWITCH_SHAPE:   # 全形模式的空白由輸入法輸出全形空白
                    self.assertIn("commitString", eaten or {})
                else:
                    self.assertFalse(filtered)

    def test_without_auto_commit_space_still_selects(self):
        service = h.make_service("chedayi", user_config={"selCinType": 2, "autoCommitSingleCandidate": False})
        code, char = auto_commit_code(service)
        commits, _ = h.type_keys(service, list(code) + ["SPACE"])
        self.assertEqual(commits, [char])
        self.assert_space_passed(service)


if __name__ == "__main__":
    unittest.main()
