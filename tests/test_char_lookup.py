"""查字與補字 (cinbase-rs/src/configtool/lookup.rs): the codes of a character in
every table, and adding one the selected table lacks to extendtable.dat.

Only in the Rust tool, like the backup page."""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "diffharness"))

import driver  # noqa: E402
from config_tool_impls import requires, start_tool  # noqa: E402
from suites import seq  # noqa: E402
from test_backup_restore import BackupTestBase  # noqa: E402
from test_diffharness import RUST_BACKEND  # noqa: E402

DAYI4, DAYI3 = 1, 2   # selCinType: 大易四碼, 大易三碼


class LookupTestBase(BackupTestBase):
    def post(self, path, data):
        status, body = self.request(path, json.dumps(data).encode("utf-8"),
                                    headers={"Content-Type": "application/json"})
        return status, json.loads(body) if status == 200 else None

    def lookup(self, text):
        status, answer = self.post("/lookup_chars", {"text": text})
        self.assertEqual(status, 200)
        return answer

    def set_config(self, **values):
        self.write("%s/config.json" % self.IME, json.dumps(values).encode("utf-8"))

    def config(self):
        return json.loads(self.read("%s/config.json" % self.IME))


@requires("rust")
class DayiLookupTests(LookupTestBase):
    def test_needs_the_login(self):
        self.assertEqual(self.request("/lookup", auth=False)[0], 403)
        for path in ("/lookup_chars", "/lookup_add"):
            self.assertEqual(self.request(path, b"{}", auth=False)[0], 403)
            self.assertEqual(self.request(path, b"{}", headers={"Origin": "http://evil.example"})[0], 403)

    def test_the_page_leads_back_to_the_settings(self):
        status, body = self.request("/lookup")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn('href="/config.html"', html)
        self.assertNotIn("{style}", html)

    def test_codes_in_every_table_and_a_suggestion(self):
        self.set_config(selCinType=DAYI4)
        answer = self.lookup("今珉 今\n")
        self.assertEqual(answer["tables"], ["泰瑞大易四碼", "大易四碼", "大易三碼", "泰瑞大易三碼"])
        self.assertEqual(answer["selected"], DAYI4)
        now, min_ = answer["chars"]   # each character once, no blanks
        self.assertEqual((now["char"], min_["char"]), ("今", "珉"))
        self.assertEqual([[c["code"] for c in codes] for codes in now["codes"]], [["ab"]] * 4)
        self.assertIsNone(now["suggestion"])
        self.assertEqual([[c["code"] for c in codes] for codes in min_["codes"]], [["5rj5"], [], ["5r5"], ["5r5"]])
        self.assertEqual(min_["codes"][2][0]["roots"], "王工王")
        self.assertEqual(min_["suggestion"]["code"], "5rj5")

    def test_a_four_key_code_is_shortened_for_a_three_key_table(self):
        # a character only the four-key tables have
        self.set_config(selCinType=DAYI3)
        with open(os.path.join(HERE, "..", "python", "cinbase", "json", "thdayi.json"), encoding="utf-8") as f:
            four = json.load(f)["chardefs"]
        with open(os.path.join(HERE, "..", "python", "cinbase", "json", "dayi3.json"), encoding="utf-8") as f:
            three = {c for chars in json.load(f)["chardefs"].values() for c in chars}
        code, char = next((k, c) for k, chars in four.items() if len(k) == 4 for c in chars if c not in three)
        found = self.lookup(char)["chars"][0]
        self.assertEqual(found["codes"][DAYI3], [])
        self.assertEqual(found["suggestion"]["code"], code[:2] + code[-1])

    def test_unknown_characters_and_limits(self):
        self.assertIsNone(self.lookup("😀")["chars"][0]["suggestion"])
        self.assertEqual(self.lookup("")["chars"], [])
        self.assertEqual(len(self.lookup("".join(chr(0x4E00 + i) for i in range(50)))["chars"]), 20)

    def test_adding_keeps_the_user_s_own_lines_and_settings(self):
        self.set_config(selCinType=DAYI4, candPerRow=3)
        self.write("chedayi/extendtable.dat", "aaaa 今天好".encode("utf-8"))   # no line break at the end
        status, reply = self.post("/lookup_add", {"char": "珉", "code": " 5RJ5 "})
        self.assertEqual((status, reply["woken"]), (200, 1))
        self.assertEqual(self.read("chedayi/extendtable.dat").decode("utf-8"), "aaaa 今天好\r\n5rj5 珉\r\n")
        config = self.config()
        self.assertEqual((config["userExtendTable"], config["reLoadTable"], config["selCinType"], config["candPerRow"]),
                         (True, True, DAYI4, 3))
        added = self.lookup("珉")["chars"][0]
        self.assertEqual(added["codes"][DAYI4], [{"code": "5rj5", "roots": "王工月王", "custom": True}])
        self.assertIsNone(added["suggestion"])
        # once more: refused, nothing written twice
        self.assertEqual(self.post("/lookup_add", {"char": "珉", "code": "5rj5"})[0], 409)
        self.assertEqual(self.read("chedayi/extendtable.dat").decode("utf-8").count("珉"), 1)

    def test_codes_that_cannot_be_typed_change_nothing(self):
        self.set_config(selCinType=DAYI3)
        before = self.tree()
        for char, code in (("珉", ""), ("珉", "5rj5"), ("珉", "5 r"), ("珉", "王"), ("珉", "5r!"),
                           ("", "5r"), ("今天", "5r"), ("\n", "5r")):
            self.assertEqual(self.post("/lookup_add", {"char": char, "code": code})[0], 400, (char, code))
        self.assertEqual(self.post("/lookup_add", {"char": "今", "code": "ab"})[0], 409)   # in the table already
        self.assertEqual(self.tree(), before)

    def test_an_unreadable_extend_table_is_not_overwritten(self):
        data = "aaa 今".encode("utf-16")
        self.write("chedayi/extendtable.dat", data)
        self.assertEqual(self.post("/lookup_add", {"char": "😀", "code": "5r"})[0], 500)
        self.assertEqual(self.read("chedayi/extendtable.dat"), data)


@requires("rust")
class OtherImeLookupTests(LookupTestBase):
    IME = "checj"

    def test_cangjie_tables(self):
        answer = self.lookup("珉")
        self.assertEqual(len(answer["tables"]), 11)
        self.assertEqual(answer["chars"][0]["codes"][0][0]["code"], "mgrvp")


@requires("rust")
@unittest.skipUnless(os.path.exists(RUST_BACKEND), "cinbase-rs is not built (cargo build --release)")
class TypeAddedCharacterTests(unittest.TestCase):
    def test_a_character_added_while_the_ime_runs_can_be_typed(self):
        backend = driver.Backend([RUST_BACKEND] if isinstance(RUST_BACKEND, str) else RUST_BACKEND,
                                 "chedayi", {"selCinType": DAYI4})
        self.addCleanup(backend.close)
        log = []

        def typed(client):
            del log[:]
            session = driver.Session(backend, client, "chedayi", log)
            session.start()
            for index, step in enumerate(seq("5 r j 5 SPACE")):
                session.step(index, step)
            session.stop()
            return "".join(record["reply"].get("commitString", "") for record in log)

        self.assertNotIn("珉", typed("before"))
        profile = backend._tmp.name
        proc, url = start_tool("rust", "chedayi", "config", dict(os.environ, APPDATA=profile, LOCALAPPDATA=profile), 60)
        try:
            tool = LookupTestBase()
            tool.base, tool.token = url.split("/login/")[0], url.split("token=")[1]
            suggested = tool.lookup("珉")["chars"][0]["suggestion"]["code"]
            self.assertEqual(tool.post("/lookup_add", {"char": "珉", "code": suggested})[0], 200)
        finally:
            proc.kill()
            proc.communicate()
        session = driver.Session(backend, "clock", "chedayi", log)
        session.start()
        session.step(0, {"wait": 5})
        session.stop()
        self.assertIn("珉", typed("after"))


if __name__ == "__main__":
    unittest.main()
