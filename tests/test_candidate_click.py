"""滑鼠點候選窗選字（DLL 送 selectCandidate，再補一次放開按鍵）：結果要和按選字鍵一樣。

只有 Rust 後端有這個請求（cinbase-rs/src/textservice.rs），所以直接驅動 wime-cinbase.exe。
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "diffharness"))

import driver  # noqa: E402
from suites import seq  # noqa: E402
from test_diffharness import RUST_BACKEND  # noqa: E402
from test_learned_phrase import CJ_TYPED, DAYI_TYPED, OWN, run  # noqa: E402

BUILTIN = {"showPhrase": True}
SPACE_PAGES = {"showPhrase": True, "switchPageWithSpace": True}


def click(index, commits=True):
    """PIMETextService.cpp onCandidateClicked()：選字、送字時 TSF 結束組字、放開按鍵"""
    up = driver.keys.key_event("ENTER", "", down=False)
    steps = [{"request": "selectCandidate", "index": index}]
    if commits:
        steps.append({"request": "onCompositionTerminated", "forced": False})
    return steps + [dict(up, request="filterKeyUp"), dict(up, request="onKeyUp")]


def result(transcript):
    """送出的字，和最後畫面上的清單、組字字串"""
    text, show, shown, composition = "", None, None, None
    for record in transcript[:-1]:  # 最後一個是 onDeactivate
        reply = record["reply"]
        text += reply.get("commitString", "")
        if record["method"] == "onCompositionTerminated":
            continue  # 沒有 edit session 的回覆，DLL 不更新畫面
        show = reply.get("showCandidates", show)
        shown = reply.get("candidateList", shown)
        composition = reply.get("compositionString", composition)
    return text, show, shown if show else None, composition


@unittest.skipUnless(os.path.exists(RUST_BACKEND), "cinbase-rs is not built (cargo build --release)")
class CandidateClickTests(unittest.TestCase):
    def check(self, ime, typed, key, index, config=None, commits=True):
        by_key = result(run(ime, seq(typed) + [key], config=config))
        by_click = result(run(ime, seq(typed) + click(index, commits), config=config))
        self.assertEqual(by_click, by_key)
        return by_click

    def test_dayi_candidates(self):
        self.assertEqual(self.check("chedayi", "a", "'", 1, OWN)[0], "入")
        self.check("chedayi", "a", "SPACE", 0, OWN)
        self.check("chedayi", "a PGDN", "[", 2, OWN)

    def test_dayi_builtin_phrase_list(self):
        # 送字後結束組字會清掉後端的 candidate_list，清單還在畫面上
        self.assertEqual(self.check("chedayi", "a SPACE", "'", 1, BUILTIN)[0], "人士")
        self.check("chedayi", "a SPACE PGDN", "'", 1, BUILTIN)
        # 設定成空白翻頁時，點選仍然是選字
        self.assertEqual(self.check("chedayi", "a '", "'", 1, SPACE_PAGES)[0], "入侵")

    def test_learned_phrase_list(self):
        self.assertTrue(self.check("chedayi", DAYI_TYPED + " a b SPACE", "SPACE", 0, OWN)[0].endswith("今天好"))
        self.assertTrue(self.check("checj", CJ_TYPED + " o i n SPACE", ["1", "S"], 0, OWN)[0].endswith("今天好"))

    def test_cangjie(self):
        self.assertEqual(self.check("checj", "o i n", "1", 0, OWN)[0], "今")
        self.assertEqual(self.check("checj", "o SPACE", ["2", "S"], 1, BUILTIN)[0], "人士")

    def test_menu(self):
        self.check("checj", "` `", "2", 1, OWN)

    def test_chewing(self):
        self.assertEqual(self.check("chewing", "s u 3 DOWN", "2", 1, commits=False)[3], "妳")
        self.check("chewing", "h k 4 g 4 HOME DOWN", "2", 1, commits=False)
        self.check("chewing", "s u 3 DOWN PGDN", "2", 1, commits=False)

    def test_click_on_nothing_changes_nothing(self):
        for ime, typed in (("chedayi", ""), ("chedayi", "a"), ("checj", ""), ("chewing", ""), ("chewing", "s u 3")):
            for index in (-1, 50):
                with self.subTest(ime=ime, typed=typed, index=index):
                    steps = seq(typed) + [{"request": "selectCandidate", "index": index}]
                    reply = [r for r in run(ime, steps, config=OWN if ime != "chewing" else None)
                             if r["method"] == "selectCandidate"][0]["reply"]
                    self.assertFalse(reply.get("return"))
                    self.assertNotIn("commitString", reply)


@unittest.skipUnless(os.path.exists(RUST_BACKEND), "cinbase-rs is not built (cargo build --release)")
class ShiftHintTests(unittest.TestCase):
    """酷倉的聯想清單要按 Shift+數字：標頭寫出來；大易直接按選字鍵，不用寫"""

    def header(self, ime, typed, config):
        headers = [r["reply"]["candidateHeader"] for r in run(ime, seq(typed), config=config)
                   if r["reply"].get("candidateHeader")]
        return headers[-1]

    def test_cangjie_lists_say_shift(self):
        self.assertIn("Shift+數字", self.header("checj", "o SPACE", BUILTIN))
        self.assertIn("Shift+數字", self.header("checj", CJ_TYPED + " o i n SPACE", OWN))

    def test_dayi_lists_do_not(self):
        self.assertNotIn("Shift", self.header("chedayi", "a SPACE", BUILTIN))
        self.assertNotIn("Shift", self.header("chedayi", DAYI_TYPED + " a b SPACE", OWN))


if __name__ == "__main__":
    unittest.main()
