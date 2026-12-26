"""A damaged 新酷音 user dictionary must not take the backend down.

libchewing 0.13.1 panicked, or looped until memory ran out, on some damaged
chewing.dat files (found by the fuzzer: cinbase-rs/fuzz/regressions/
user_dictionary). Before, the backend died every time 新酷音 started, and every
input method with it. Two defences now:

- the libchewing submodule is fixed (omni624562/libchewing, branch
  wime/v0.13.1-trie-fix): it reads those files, skipping what is broken;
- wime-cinbase.exe reads the dictionary in a throwaway process first
  (cinbase-rs/src/chewing/dictcheck.rs). If that process crashes, hangs or runs
  out of memory, 新酷音 starts with a temporary dictionary and says so. The
  fixed libchewing no longer fails on the fuzzer's files, so the test mode's
  WIME-TEST-* files make the check fail the same three ways.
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
# dictcheck.rs simulate_failure (WIME_TEST_MODE, which driver.Backend sets)
SIMULATED = {"crash": b"WIME-TEST-CRASH\n", "hang": b"WIME-TEST-HANG\n\n", "out of memory": b"WIME-TEST-OOM\n\n\n"}


def fuzz_found_files():
    return sorted(name for name in os.listdir(REGRESSIONS) if name.startswith("trie_"))


@unittest.skipUnless(os.path.exists(RUST_BACKEND), "cinbase-rs is not built (cargo build --release)")
class DamagedUserDictionaryTests(unittest.TestCase):
    def run_backend(self, chewing_dat):
        """新酷音 with this chewing.dat, then 大易 in the same backend: the
        replies of the 新酷音 session (the backend must survive both)."""
        data = base64.b64encode(chewing_dat).decode("ascii")
        backend = driver.Backend([RUST_BACKEND], "chewing", files={"chewing.dat": {"base64": data}})
        try:
            log = []
            chewing = driver.Session(backend, "c1", "chewing", log)
            chewing.start()
            self.assertTrue(log[0]["reply"].get("success"), log[0])
            for key in ("s", "u", "3", "ENTER"):
                chewing.key(key, key)
            self.assertIn("你", "".join(str(e["reply"].get("commitString", "")) for e in log))

            dayi_log = []
            dayi = driver.Session(backend, "c2", "chedayi", dayi_log)
            dayi.start()
            for key in ("b", "t", "SPACE"):
                dayi.key(key, key)
            self.assertTrue(any(e["reply"].get("commitString") for e in dayi_log), dayi_log[-3:])
            return log
        finally:
            backend.close()

    def test_files_the_fuzzer_found_do_not_take_the_backend_down(self):
        self.assertGreaterEqual(len(fuzz_found_files()), 3)
        for name in fuzz_found_files():
            with self.subTest(name):
                with open(os.path.join(REGRESSIONS, name), "rb") as f:
                    self.run_backend(f.read())

    def test_a_dictionary_that_breaks_libchewing_is_set_aside(self):
        for how, content in SIMULATED.items():
            with self.subTest(how):
                log = self.run_backend(content)
                shown = " ".join(str(entry["reply"].get("showMessage", "")) for entry in log)
                self.assertIn(FALLBACK_NOTICE, shown)

    def test_the_fallback_notice_waits_for_a_key(self):
        # onActivate 的回覆沒有 edit session，DLL 不會顯示訊息：警告要等第一個按鍵的
        # onKeyDown 才送（只有 Rust 後端這樣做，測試模式要 WIME_TEST_LEARNED_PHRASE=1）
        old = os.environ.get("WIME_TEST_LEARNED_PHRASE")
        os.environ["WIME_TEST_LEARNED_PHRASE"] = "1"
        try:
            log = self.run_backend(SIMULATED["crash"])
        finally:
            if old is None:
                os.environ.pop("WIME_TEST_LEARNED_PHRASE", None)
            else:
                os.environ["WIME_TEST_LEARNED_PHRASE"] = old
        where = [e["method"] for e in log if FALLBACK_NOTICE in str(e["reply"].get("showMessage", ""))]
        self.assertEqual(where, ["onKeyDown"])


if __name__ == "__main__":
    unittest.main()
