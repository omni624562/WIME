"""A damaged 新酷音 user dictionary must not take the backend down.

libchewing 0.13.1 panics, or loops until memory runs out, on some damaged
chewing.dat files (found by the fuzzer: cinbase-rs/fuzz/regressions/
user_dictionary). wime-cinbase.exe reads the file in a throwaway process first
(cinbase-rs/src/chewing/dictcheck.rs): 新酷音 then starts with a temporary
dictionary and says so, and 大易 in the same backend keeps working. Before,
the backend died every time 新酷音 started, and every input method with it.
"""

import base64
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "diffharness"))
import driver  # noqa: E402
from test_diffharness import RUST_BACKEND  # noqa: E402

REGRESSIONS = os.path.join(HERE, os.pardir, "cinbase-rs", "fuzz", "regressions", "user_dictionary")
FALLBACK_NOTICE = "無法開啟新酷音使用者詞庫"


def damaged_files():
    return sorted(name for name in os.listdir(REGRESSIONS) if name.startswith("trie_"))


@unittest.skipUnless(os.path.exists(RUST_BACKEND), "cinbase-rs is not built (cargo build --release)")
class DamagedUserDictionaryTests(unittest.TestCase):
    def test_chewing_falls_back_and_the_backend_survives(self):
        self.assertGreaterEqual(len(damaged_files()), 3)
        for name in damaged_files():
            with self.subTest(name):
                with open(os.path.join(REGRESSIONS, name), "rb") as f:
                    data = base64.b64encode(f.read()).decode("ascii")
                backend = driver.Backend([RUST_BACKEND], "chewing", files={"chewing.dat": {"base64": data}})
                try:
                    log = []
                    chewing = driver.Session(backend, "c1", "chewing", log)
                    chewing.start()
                    self.assertTrue(log[0]["reply"].get("success"), log[0])
                    shown = " ".join(str(entry["reply"].get("showMessage", "")) for entry in log)
                    self.assertIn(FALLBACK_NOTICE, shown)
                    for key in ("s", "u", "3", "ENTER"):
                        chewing.key(key, key)
                    self.assertIn("你", "".join(str(e["reply"].get("commitString", "")) for e in log))

                    # the same backend still serves the other input methods
                    dayi_log = []
                    dayi = driver.Session(backend, "c2", "chedayi", dayi_log)
                    dayi.start()
                    for key in ("b", "t", "SPACE"):
                        dayi.key(key, key)
                    self.assertTrue(any(e["reply"].get("commitString") for e in dayi_log), dayi_log[-3:])
                finally:
                    backend.close()


if __name__ == "__main__":
    unittest.main()
