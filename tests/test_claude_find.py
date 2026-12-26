"""描述找字 (on 查字與補字) and 從文章整理詞庫 (cinbase-rs/src/configtool/claude_page.rs,
phrases.rs). Nothing is sent: with WIME_CONFIG_TEST_LAUNCH the tool takes
WIME_CLAUDE_TEST_ANSWER for what wime-claude.exe would print. The requests are
tested in Rust (src/bin/wime-claude/api.rs). Only in the Rust tool."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "diffharness"))

import driver  # noqa: E402
from config_tool_impls import requires, start_tool  # noqa: E402
from suites import seq  # noqa: E402
from test_backup_restore import BackupTestBase  # noqa: E402
from test_claude_page import CLAUDE_EXE, KEY  # noqa: E402
from test_diffharness import RUST_BACKEND  # noqa: E402


class ClaudeAnswerBase(BackupTestBase):
    ANSWER = {"result": []}

    def setUp(self):
        with mock.patch.dict(os.environ, WIME_CLAUDE_TEST_ANSWER=json.dumps(self.ANSWER)):
            super().setUp()

    def post(self, path, data):
        status, body = self.request(path, json.dumps(data).encode("utf-8"))
        return status, json.loads(body) if status == 200 else None

    def save_key(self):
        self.assertEqual(self.post("/claude_key", {"key": KEY})[0], 200)


@requires("rust")
class FindCharTests(ClaudeAnswerBase):
    ANSWER = {"result": [{"character": "磊", "why": "三個石"}, {"character": "磊", "why": "again"},
                         {"character": "石頭", "why": "two"}, {"character": "x", "why": ""},
                         {"why": "none"}, 5, {"character": "砳"}]}

    def test_only_single_chinese_characters_come_back(self):
        self.assertEqual(self.post("/claude_chars", {"text": "三個石頭"}),
                         (200, {"error": "還沒有儲存 API 金鑰。"}))
        self.save_key()
        before = self.tree()
        self.assertEqual(self.post("/claude_chars", {"text": "三個石頭"}),
                         (200, {"chars": [{"char": "磊", "why": "三個石"}, {"char": "砳", "why": ""}]}))
        self.assertEqual(self.tree(), before)

    def test_bad_requests(self):
        self.save_key()
        for path in ("/claude_chars", "/claude_phrases"):
            for text in ("", "  ", "今" * 10001, None, 5):
                self.assertEqual(self.post(path, {"text": text})[0], 400)
            self.assertEqual(self.request(path)[0], 405)

    def test_needs_the_login(self):
        for path in ("/claude_chars", "/claude_phrases", "/phrases_check", "/phrases_add"):
            self.assertEqual(self.request(path, b"{}", auth=False)[0], 403)
            self.assertEqual(self.request(path, b"{}", headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.request("/phrases", auth=False)[0], 403)


@requires("rust")
class FailedAnswerTests(ClaudeAnswerBase):
    ANSWER = {"error": "用量已達上限，請稍後再試。"}

    def test_the_reason_is_shown(self):
        self.save_key()
        for path in ("/claude_chars", "/claude_phrases"):
            self.assertEqual(self.post(path, {"text": "今天好"}), (200, self.ANSWER))


@requires("rust")
class PhraseTests(ClaudeAnswerBase):
    ANSWER = {"result": [{"phrase": "陽明山", "bopomofo": "ㄧㄤˊ ㄇㄧㄥˊ ㄕㄢ"},
                         {"phrase": "酷音", "bopomofo": ""}, {"phrase": "陽明山"},
                         {"phrase": "不在文章裡", "bopomofo": ""}, {"phrase": "A餐"}, {"phrase": "山"}, None]}
    TEXT = "今天去陽明山，用酷音打字，吃A餐。"

    def test_the_page_leads_back_to_the_settings(self):
        status, body = self.request("/phrases")
        self.assertEqual(status, 200)
        self.assertIn('href="/%s.html"' % self.MAIN_PAGE, body.decode("utf-8"))

    def test_only_phrases_of_the_text_come_back(self):
        self.save_key()
        status, answer = self.post("/claude_phrases", {"text": self.TEXT})
        self.assertEqual(status, 200)
        self.assertEqual([p["phrase"] for p in answer["phrases"]], ["陽明山", "酷音"])

    def test_adding_keeps_the_user_s_own_lines(self):
        self.write("chedayi/userphrase.dat", "今=天\r\n陽=光".encode("utf-8"))
        self.write("chedayi/config.json", b'{"showPhrase": false}')
        phrases = [{"phrase": p, "bopomofo": ""} for p in ("陽明山", "今天", "陽明山", "今日事")]
        status, answer = self.post("/phrases_check", {"phrases": phrases})
        self.assertEqual((status, answer), (200, {"suggestions_off": True, "items": [
            {"phrase": "陽明山", "exists": False}, {"phrase": "今天", "exists": True},
            {"phrase": "今日事", "exists": False}]}))
        self.assertEqual(self.post("/phrases_add", {"phrases": phrases}), (200, {"added": 2, "failed": []}))
        self.assertEqual(self.read("chedayi/userphrase.dat").decode("utf-8"),
                         "今=天\r\n陽=光\r\n陽=明山\r\n今=日事\r\n")
        self.assertEqual(self.post("/phrases_add", {"phrases": phrases})[1]["added"], 0)

    def test_nothing_is_changed_by_a_bad_list(self):
        self.write("chedayi/userphrase.dat", b"\xa4\xb5=\xa4\xd1")   # not UTF-8: must not be replaced
        good = [{"phrase": "陽明山"}]
        for path in ("/phrases_check", "/phrases_add"):
            self.assertEqual(self.post(path, {"phrases": good})[0], 500)
            for bad in (None, "陽明山", [{"phrase": "今=天"}], [{"phrase": "今\n天"}], [{}], good * 101):
                self.assertEqual(self.post(path, {"phrases": bad})[0], 400)
        self.assertEqual(self.read("chedayi/userphrase.dat"), b"\xa4\xb5=\xa4\xd1")


@requires("rust")
class ChewingPhraseTests(ClaudeAnswerBase):
    IME = "chewing"
    COOKIE_ID = "chewing_config_token"
    MAIN_PAGE = "config_tool"

    def test_readings_are_checked_and_phrases_added(self):
        phrases = [{"phrase": "陽明山", "bopomofo": "ㄧㄤˊ ㄇㄧㄥˊ ㄕㄢ"}, {"phrase": "好嗎", "bopomofo": "ㄏㄠˇ ˙ㄇㄚ"},
                   {"phrase": "今天好", "bopomofo": "ㄐㄧㄣ ㄊㄧㄢ ㄅㄚ"}]
        items = self.post("/phrases_check", {"phrases": phrases})[1]["items"]
        self.assertEqual([(i["bopomofo"], i["certain"], i["exists"]) for i in items[:2]],
                         [("ㄧㄤˊ ㄇㄧㄥˊ ㄕㄢ", True, False), ("ㄏㄠˇ ㄇㄚ˙", True, False)])
        self.assertFalse(items[2]["certain"])
        chosen = items[:2] + [{"phrase": "今天好", "bopomofo": "ㄐㄧㄣ ㄊㄧㄢ"}]
        self.assertEqual(self.post("/phrases_add", {"phrases": chosen}), (200, {"added": 2, "failed": ["今天好"]}))
        data = json.loads(self.request("/user_phrases")[1])["data"]
        self.assertEqual({p["phrase"] for p in data}, {"陽明山", "好嗎"})
        again = self.post("/phrases_check", {"phrases": phrases})[1]["items"]
        self.assertEqual([i["exists"] for i in again], [True, True, False])


@requires("rust")
class RunningImeTests(unittest.TestCase):
    """Phrases added while the IME runs are used without starting it again."""

    def added_while_running(self, ime, config, keys, phrase, reading):
        backend = driver.Backend([RUST_BACKEND] if isinstance(RUST_BACKEND, str) else RUST_BACKEND, ime, config)
        self.addCleanup(backend.close)
        log = []

        def typed(client):
            del log[:]
            session = driver.Session(backend, client, ime, log)
            session.start()
            for index, step in enumerate(seq(keys)):
                session.step(index, step)
            session.stop()
            return json.dumps([record["reply"] for record in log], ensure_ascii=False)

        before = typed("before")
        profile = backend._tmp.name
        proc, url = start_tool("rust", ime, "config", dict(os.environ, APPDATA=profile, LOCALAPPDATA=profile), 60)
        try:
            tool = ClaudeAnswerBase()
            tool.COOKIE_ID = "chewing_config_token" if ime == "chewing" else "cinbase_config_token"
            tool.base, tool.token = url.split("/login/")[0], url.split("token=")[1]
            self.assertEqual(tool.post("/phrases_add", {"phrases": [{"phrase": phrase, "bopomofo": reading}]}),
                             (200, {"added": 1, "failed": []}))
        finally:
            proc.kill()
            proc.communicate()
        session = driver.Session(backend, "clock", ime, log)
        session.start()
        session.step(0, {"wait": 5})
        session.stop()
        return before, typed("after")

    def test_dayi_suggests_the_rest_of_the_phrase(self):
        before, after = self.added_while_running(
            "chedayi", {"selCinType": 2, "showPhrase": True}, "w x f SPACE", "峰珉字", "")
        self.assertNotIn("珉字", before)
        self.assertIn("珉字", after)

    def test_chewing_types_the_phrase(self):
        before, after = self.added_while_running(
            "chewing", {}, "a u p 6 z / SPACE y 4", "珉峯字", "ㄇㄧㄣˊ ㄈㄥ ㄗˋ")
        self.assertNotIn("珉峯字", before)
        self.assertIn("珉峯字", after)


@requires("rust")
class ProgramTests(BackupTestBase):
    def test_without_a_key_it_does_not_connect(self):
        for what in ("find-chars", "find-phrases"):
            done = subprocess.run([CLAUDE_EXE, what], input="今天好".encode("utf-8"), stdout=subprocess.PIPE,
                                  env=dict(os.environ, APPDATA=os.path.dirname(self.pime)), timeout=20)
            self.assertEqual(json.loads(done.stdout), {"error": "還沒有儲存 API 金鑰。"})


if __name__ == "__main__":
    unittest.main()
