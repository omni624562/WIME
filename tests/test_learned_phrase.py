"""個人聯想詞：大易、酷倉從打過的字學「這個字後面接什麼」（cinbase-rs/src/learned.rs、
cinbase/learned_list.rs）。只有 Rust 後端有，所以直接驅動 wime-cinbase.exe。

測試模式下這個功能預設關著（差異測試要和 Python 參考後端一致），這裡設
WIME_TEST_LEARNED_PHRASE=1 打開。每組情境用新的暫存 APPDATA，學到的東西留給同一組後面的情境。

打過「今天好」之後再打「今」，候選窗列出「天好」「天」；清單不吃 Enter、字根等其他鍵。

和真的 TSF 一樣，送字的按鍵在 onKeyDown 之後、放開之前會收到不是被迫的
onCompositionTerminated（送字時結束組字），清單要等放開按鍵（onKeyUp）才顯示。
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "diffharness"))

import driver  # noqa: E402
from suites import seq  # noqa: E402
from test_diffharness import RUST_BACKEND  # noqa: E402

# 大易：今 ab、天 ev、好 lbg（第一個候選字，空白送出）
DAYI_TYPED = "a b SPACE e v SPACE l b g SPACE"
# 酷倉：今 oin、天 mk、好 vnd
CJ_TYPED = "o i n SPACE m k SPACE v n d SPACE"


# 使用者的設定：內建聯想詞關著（出廠預設大易、酷倉是開的，另外測）
OWN = {"showPhrase": False}


def tsf_key(self, label, key, mods=""):
    """driver.Session.key，加上 TSF 送字後結束組字的 onCompositionTerminated(false)"""
    down, up = driver.keys.key_event(key, mods, down=True), driver.keys.key_event(key, mods, down=False)
    if self.call(label, "filterKeyDown", **down).get("return"):
        reply = self.call(label, "onKeyDown", **down)
        if reply.get("commitString"):
            self.call(label, "onCompositionTerminated", forced=False)
    if self.call(label, "filterKeyUp", **up).get("return"):
        self.call(label, "onKeyUp", **up)


def run(ime, steps, config=OWN, learned=True, metro=False):
    old = os.environ.get("WIME_TEST_LEARNED_PHRASE")
    original_key = driver.Session.key
    original_call = driver.Session.call
    driver.Session.key = tsf_key

    def call(self, label, method, **fields):
        if method == "init":
            fields["isMetroApp"] = metro
        return original_call(self, label, method, **fields)

    driver.Session.call = call
    if learned:
        os.environ["WIME_TEST_LEARNED_PHRASE"] = "1"
    else:
        os.environ.pop("WIME_TEST_LEARNED_PHRASE", None)
    try:
        suite = {"ime": ime, "config": config, "scenarios": [{"name": "s", "steps": steps}]}
        transcript = driver.run_suite(suite, [RUST_BACKEND])
    finally:
        driver.Session.key = original_key
        driver.Session.call = original_call
        if old is None:
            os.environ.pop("WIME_TEST_LEARNED_PHRASE", None)
        else:
            os.environ["WIME_TEST_LEARNED_PHRASE"] = old
    for record in transcript:
        if record["step"] == "backend died":
            raise AssertionError(record["reply"])
    return transcript


def replies(transcript, step_index, method):
    return [r["reply"] for r in transcript
            if r["step"].startswith("%d:" % step_index) and r["method"] == method]


def shown(transcript, step_index):
    """這一步最後顯示的清單（onKeyUp 的回覆）"""
    ups = replies(transcript, step_index, "onKeyUp")
    return ups[-1] if ups else {}


def commits(transcript):
    return "".join(r["reply"].get("commitString", "") for r in transcript)


@unittest.skipUnless(os.path.exists(RUST_BACKEND), "cinbase-rs is not built (cargo build --release)")
class LearnedPhraseTests(unittest.TestCase):
    def test_dayi_suggests_what_followed_before(self):
        steps = seq(DAYI_TYPED, "ENTER", "a b SPACE")
        t = run("chedayi", steps)
        last_space = len(steps) - 1
        down = replies(t, last_space, "onKeyDown")[0]
        self.assertEqual(down.get("commitString"), "今")
        up = shown(t, last_space)
        self.assertEqual(up.get("candidateList"), ["天好", "天"])
        self.assertTrue(up.get("showCandidates"))
        self.assertEqual(up.get("candidateHeader"), "大易 聯想")

    def test_dayi_selection_keys_pick_and_chain(self):
        # ' 選第 2 個「天」，接著提示「好」，空白選它
        steps = seq(DAYI_TYPED, "ENTER", "a b SPACE", "'", "SPACE")
        t = run("chedayi", steps)
        pick = replies(t, len(steps) - 2, "onKeyDown")[0]
        self.assertEqual(pick.get("commitString"), "天")
        self.assertEqual(shown(t, len(steps) - 2).get("candidateList"), ["好"])
        last = replies(t, len(steps) - 1, "onKeyDown")[0]
        self.assertEqual(last.get("commitString"), "好")
        self.assertFalse(last.get("showCandidates", False))
        self.assertFalse(shown(t, len(steps) - 1).get("showCandidates", False))
        self.assertTrue(commits(t).endswith("今天好"))

    def test_hint_sent_with_the_commit_drops_the_old_list(self):
        # In Windows Terminal and store apps (isMetroApp) the hint comes with the commit
        # reply. The DLL shows a message by keeping its window open, so a list in the same
        # reply stayed behind the hint and came back when the hint was hidden.
        cases = (("chephonetic", {}, "r u p SPACE 1", 4, "今"),
                 ("chedayi", {"showPhrase": False, "imeReverseLookup": True, "selRCinType": 0}, "a b SPACE", 2, "今"),
                 ("checj", {"showPhrase": False, "imeReverseLookup": True, "selRCinType": 19}, "o n f SPACE", 3, "你"))
        for ime, config, keys, step, char in cases:
            with self.subTest(ime=ime):
                reply = replies(run(ime, seq(keys), config=config, metro=True), step, "onKeyDown")[0]
                self.assertEqual(reply.get("commitString"), char)
                self.assertIn(char, reply["showMessage"]["message"])
                self.assertFalse(reply["showCandidates"])
                self.assertEqual(reply.get("candidateList"), [])
                self.assertEqual(reply.get("candidateHeader"), "")
                self.assertEqual(reply.get("candidatePageInfo"), "")

    def test_enter_closes_the_list_and_reaches_the_application(self):
        steps = seq(DAYI_TYPED, "ENTER", "a b SPACE", "ENTER")
        t = run("chedayi", steps)
        enter = replies(t, len(steps) - 1, "filterKeyDown")[0]
        self.assertFalse(enter.get("return"))
        self.assertFalse(enter.get("showCandidates", True))
        self.assertEqual(enter.get("compositionString"), "")
        self.assertEqual(replies(t, len(steps) - 1, "onKeyDown"), [])

    def test_paste_ends_the_empty_composition_first(self):
        # 清單開著時 TSF 有空的組字範圍；Ctrl+V 交給程式前要先結束它（回覆帶空的
        # compositionString，DLL 結束組字後再把鍵送回），不然 Chromium 把貼上的字
        # 包進範圍，下一個鍵就刪掉
        steps = seq(DAYI_TYPED, "ENTER", "a b SPACE", "C+v")
        t = run("chedayi", steps)
        paste = replies(t, len(steps) - 1, "filterKeyDown")[-1]
        self.assertFalse(paste.get("return"))
        self.assertFalse(paste.get("showCandidates", True))
        self.assertEqual(paste.get("compositionString"), "")

    def test_a_root_closes_the_list_and_starts_composing(self):
        steps = seq(DAYI_TYPED, "ENTER", "a b SPACE", "e")
        t = run("chedayi", steps)
        down = replies(t, len(steps) - 1, "onKeyDown")[0]
        self.assertNotIn("commitString", down)
        self.assertTrue(down.get("compositionString") or down.get("candidateHeader"))
        self.assertNotEqual(down.get("candidateList"), ["天好", "天"])

    def test_backspaced_characters_are_not_learned(self):
        # 今天「好」被 Backspace 刪掉，換成「今」：天 後面接的是 今
        steps = seq("a b SPACE e v SPACE l b g SPACE BACK a b SPACE ENTER", "e v SPACE")
        t = run("chedayi", steps)
        self.assertEqual(shown(t, len(steps) - 1).get("candidateList"), ["今"])

    def test_cangjie_picks_with_shift_digits(self):
        steps = seq(CJ_TYPED, "ENTER", "o i n SPACE", "S+2")
        t = run("checj", steps)
        self.assertEqual(shown(t, len(steps) - 2).get("candidateList"), ["天好", "天"])
        self.assertTrue(commits(t).endswith("今天"))

    def test_cangjie_digits_are_still_typed(self):
        steps = seq(CJ_TYPED, "ENTER", "o i n SPACE", "2")
        t = run("checj", steps)
        key = replies(t, len(steps) - 1, "filterKeyDown")[0]
        self.assertFalse(key.get("showCandidates", True))
        self.assertNotIn("天", commits(t)[-2:])

    def test_off_in_the_settings(self):
        steps = seq(DAYI_TYPED, "ENTER", "a b SPACE")
        t = run("chedayi", steps, config={"showPhrase": False, "learnedPhrase": False})
        self.assertNotEqual(shown(t, len(steps) - 1).get("candidateList"), ["天好", "天"])

    def test_off_in_test_mode_without_the_switch(self):
        steps = seq(DAYI_TYPED, "ENTER", "a b SPACE")
        t = run("chedayi", steps, learned=False)
        self.assertNotEqual(shown(t, len(steps) - 1).get("candidateList"), ["天好", "天"])

    def test_comes_before_the_builtin_phrases(self):
        # 出廠預設：內建聯想詞開著；個人的排在前面，接著內建的
        steps = seq(DAYI_TYPED, "ENTER", "a b SPACE")
        t = run("chedayi", steps, config=None)
        down = replies(t, len(steps) - 1, "onKeyDown")[0]
        self.assertEqual(down.get("candidateList")[:3], ["天好", "天", "年"])

    def test_builtin_phrases_space_picks_after_the_commit(self):
        # 出廠預設、沒學過東西：送字時 TSF 結束組字（onCompositionTerminated(false)）後，
        # 內建聯想詞清單照樣能用，空白選第一個
        steps = seq("a SPACE", "SPACE")
        t = run("chedayi", steps, config=None, learned=False)
        self.assertTrue(shown(t, len(steps) - 2).get("showCandidates"))
        self.assertEqual(commits(t), "人員")

    def test_builtin_phrases_backspace_ends_the_empty_composition_first(self):
        # 清單開著時 TSF 有空的組字範圍；Windows Terminal 在組字中不把鍵交給程式。
        # Backspace、Enter、Delete、Tab 關清單交給程式時，回覆帶空的 compositionString，
        # DLL 結束組字後再把鍵送回
        # Ctrl／Alt 快捷鍵、功能鍵、Insert、NumLock 開著的數字鍵盤也一樣
        for key in ("BACK", "ENTER", "DEL", "TAB", ["v", "C"], ["c", "C"], ["f", "A"], "F5", "INS", "NUM1"):
            with self.subTest(key=key):
                steps = seq("a SPACE") + [key]
                t = run("chedayi", steps, config=None)
                down = replies(t, len(steps) - 1, "filterKeyDown")[0]
                self.assertFalse(down.get("return"))
                self.assertFalse(down.get("showCandidates", True))
                self.assertEqual(down.get("compositionString"), "")
                self.assertEqual(replies(t, len(steps) - 1, "onKeyDown"), [])

    def test_builtin_phrases_ctrl_symbol_keys_still_type_symbols(self):
        # 清單開著時 Ctrl+逗號仍是符號輸入（不關清單交給程式）
        steps = seq("a SPACE") + [[",", "C"]]
        t = run("chedayi", steps, config=None)
        self.assertTrue(replies(t, len(steps) - 1, "filterKeyDown")[0].get("return"))

    def test_clear_from_the_menu(self):
        steps = seq(DAYI_TYPED, "ENTER", {"request": "onCommand", "id": 14, "type": 0}, "a b SPACE")
        t = run("chedayi", steps)
        self.assertNotEqual(shown(t, len(steps) - 1).get("candidateList"), ["天好", "天"])

    def test_clearing_from_the_menu_takes_a_second_click(self):
        # 主選單的項目只打開子選單，子選單的「確定全部清除」才帶命令；沒東西可清時停用
        def clear_item(t, index):
            menu = replies(t, index, "onMenu")[0]["return"]
            return next(i for i in menu if "清除個人聯想詞" in i.get("text", ""))

        open_menu = {"request": "onMenu", "id": "settings"}
        steps = [open_menu] + seq(DAYI_TYPED, "ENTER") + [
            open_menu, {"request": "onCommand", "id": 14, "type": 0}, open_menu]
        t = run("chedayi", steps)
        self.assertFalse(clear_item(t, 0)["enabled"])
        item = clear_item(t, len(steps) - 3)
        self.assertNotIn("id", item)
        self.assertEqual([i["id"] for i in item["submenu"]], [14])
        self.assertRegex(item["submenu"][0]["text"], r"確定全部清除（[1-9]\d* 個）")
        self.assertFalse(clear_item(t, len(steps) - 1)["enabled"])


class ChewingDeleteTests(unittest.TestCase):
    """新酷音 Ctrl+Del 刪除使用者詞：同一個詞按兩次才刪"""

    TYPE = "h k 4 g 4 ENTER h k 4 g 4 HOME DOWN"  # 打過「測試」，候選清單第一個就是它
    DEL = ["DEL", "C"]

    def messages(self, tail):
        steps = seq(self.TYPE) + tail
        t = run("chewing", steps, config=None)
        return [r["reply"]["showMessage"]["message"] for r in t if "showMessage" in r["reply"]]

    def test_the_second_press_deletes(self):
        self.assertEqual(self.messages([self.DEL]), ["再按 Ctrl+Del 刪除「測試」"])
        self.assertEqual(self.messages([self.DEL, self.DEL]),
                         ["再按 Ctrl+Del 刪除「測試」", "刪除「測試」成功"])

    def test_another_key_in_between_starts_over(self):
        self.assertEqual(self.messages([self.DEL, "RIGHT", "LEFT", self.DEL]),
                         ["再按 Ctrl+Del 刪除「測試」"] * 2)

    def test_holding_the_key_does_not_delete(self):
        # 按住不放：只有重複的按下，沒有放開
        down = driver.keys.key_event("DEL", "C", down=True)
        hold = [dict(down, request=m) for m in ("filterKeyDown", "onKeyDown")] * 3
        shown_messages = self.messages(hold)
        self.assertEqual(set(shown_messages), {"再按 Ctrl+Del 刪除「測試」"})


if __name__ == "__main__":
    unittest.main()
