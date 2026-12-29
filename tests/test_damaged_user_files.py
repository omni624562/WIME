"""使用者資料壞掉時還要能打字：在暫存的 APPDATA 裡，把每個輸入法會讀的檔案逐一換成
空檔、亂碼、截斷的 JSON、資料夾…，再實際打一串字。只測出貨的 Rust 後端。

不比對打出來的字和正常時完全一樣（壞掉的可能就是使用者自己的字詞），但檔案壞掉的情況
目前確實都一樣，所以這裡要求相同：行為變了要有人看過。
"""

import json
import os
import random
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "diffharness"))

import driver  # noqa: E402
from test_diffharness import RUST_BACKEND  # noqa: E402

TYPED = {
    "chedayi": ("a b SPACE e v SPACE a b SPACE ESC a SPACE", "今天今人"),
    "checj": ("o i n SPACE m k SPACE o i n SPACE ESC a SPACE", "今天今日"),
    "chephonetic": ("r u p SPACE 1 w u 0 SPACE 1 ESC", "今天"),
    "chewing": ("r u p SPACE w u 0 SPACE ENTER s u 3 DOWN 1 ENTER", "今天你"),
}
CINBASE_FILES = ["config.json", "cincount.json", "excludephrase.dat", "extendtable.dat", "flangs.dat",
                 "fsymbols.dat", "swkb.dat", "symbols.dat", "userphrase.dat", "../cinbase/learned.json"]
FILES = {"chedayi": CINBASE_FILES, "checj": CINBASE_FILES, "chephonetic": CINBASE_FILES,
         "chewing": ["config.json", "chewing.dat", "swkb.dat", "symbols.dat"]}
_random = random.Random(7)
DAMAGE = {
    "empty": b"",
    "zeros": b"\0" * 4096,          # 斷電後常見
    "random": bytes(_random.randrange(256) for _ in range(5000)),
    "cut json": b'{"a": {"b": [1, 2',
    "wrong types": json.dumps({"version": -1, "entries": [1], "今": {"天": "x"}, "": []}).encode(),
    "utf-16": "{}\n今 天".encode("utf-16"),
    "folder": None,
}


def type_with(ime, prepare):
    """prepare(APPDATA) 之後打字，回傳 (打出來的字, 問題)"""
    backend = driver.Backend([RUST_BACKEND], ime, prepare=prepare)
    try:
        log = []
        session = driver.Session(backend, "client", ime, log)
        session.start()
        for index, step in enumerate(TYPED[ime][0].split()):
            session.step(index, step)
        session.stop()
        failed = [r["step"] for r in log if r["reply"].get("success") is False]
        return "".join(r["reply"].get("commitString", "") for r in log), failed
    except driver.BackendDied as e:
        return "", str(e)
    finally:
        backend.close()


def damaged(ime, name, data):
    def prepare(appdata):
        path = os.path.normpath(os.path.join(appdata, "PIME", ime, name))
        if data is None:
            os.makedirs(path)
            return
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as f:
            f.write(data)
    return prepare


def with_config(ime, config):
    return damaged(ime, "config.json", json.dumps(config).encode())


@unittest.skipUnless(os.path.exists(RUST_BACKEND), "cinbase-rs is not built (cargo build --release)")
class DamagedUserFileTests(unittest.TestCase):
    def check(self, cases):
        """cases: [(說明, 輸入法, prepare)]"""
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda case: type_with(case[1], case[2]), cases))
        wrong = ["%s %s: %r %s" % (ime, what, typed, failed)
                 for (what, ime, _), (typed, failed) in zip(cases, results)
                 if failed or typed != TYPED[ime][1]]
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_undamaged(self):
        self.check([("undamaged", ime, None) for ime in TYPED])

    def test_every_file_in_every_way(self):
        self.check([("%s %s" % (name, how), ime, damaged(ime, name, data))
                    for ime in TYPED for name in FILES[ime] for how, data in DAMAGE.items()])

    def test_data_folder_cannot_be_created(self):
        # 沒有權限時也一樣：存不了資料，但要能打字（以前大易、酷倉、注音整個碼表載入失敗）
        def prepare(appdata):
            with open(os.path.join(appdata, "PIME"), "w"):
                pass
        self.check([("no folder", ime, prepare) for ime in TYPED])

    def test_phonetic_keyboard_layout_out_of_range(self):
        # 以前注音連啟用都失敗，完全不能打字
        self.check([("keyboardLayout=%r" % (value,), "chephonetic", with_config("chephonetic", {"keyboardLayout": value}))
                    for value in (None, "", "x", -1, 4, 10 ** 12, 1e300, [], {})])

    def test_changing_a_table_setting_keeps_the_latest_counts(self):
        # 使用次數一分鐘才存一次；以前這時改碼表設定，新碼表先讀舊檔，還沒存的次數就不見了
        found = {}
        folder = []

        def prepare(appdata):
            folder.append(os.path.join(appdata, "PIME", "chedayi"))
            os.makedirs(folder[0])

        def count():
            with open(os.path.join(folder[0], "cincount.json"), encoding="utf-8") as f:
                data = json.load(f)
            return sum(e["count"] for chars in data.values() for e in chars.values())

        for change in (False, True):
            folder.clear()
            backend = driver.Backend([RUST_BACKEND], "chedayi", prepare=prepare)
            try:
                session = driver.Session(backend, "client", "chedayi", [])
                session.start()
                steps = TYPED["chedayi"][0].split()
                for index, step in enumerate(steps):
                    session.step(index, step)
                    if index == 5 and change:
                        with open(os.path.join(folder[0], "config.json"), "w", encoding="utf-8") as f:
                            json.dump({"ignorePrivateUseArea": False}, f)
                        session.step(100, {"wait": 5})
                session.stop()
                found[change] = count()
            finally:
                backend.close()
        self.assertGreater(found[False], 1)
        self.assertEqual(found[True], found[False])

    def test_chewing_numbers_too_large(self):
        # 以前啟用到一半就停住，後面的設定都沒套用
        self.check([(key, "chewing", with_config("chewing", {key: 10 ** 12}))
                    for key in ("addPhraseForward", "advanceAfterSelection", "escCleanAllBuf", "phraseChoiceRearward")])


if __name__ == "__main__":
    unittest.main()
