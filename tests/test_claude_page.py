"""The settings page of Claude 改寫與翻譯 (cinbase-rs/src/configtool/claude_page.rs).
Nothing is started and nothing connects: with WIME_CONFIG_TEST_LAUNCH the tool
leaves wime-claude.exe alone. The requests themselves are tested in Rust
(src/bin/wime-claude/api.rs). Only in the Rust tool."""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_tool_impls import RUST_CONFIG_EXE, requires  # noqa: E402
from test_backup_restore import BackupTestBase  # noqa: E402

KEY = "sk-test-0123456789abcdefghij"
CLAUDE_EXE = os.path.join(os.path.dirname(RUST_CONFIG_EXE), "wime-claude.exe")


@requires("rust")
class ClaudePageTests(BackupTestBase):
    def post(self, path, data):
        status, body = self.request(path, json.dumps(data).encode("utf-8"))
        return status, json.loads(body) if status == 200 else None

    def state(self):
        status, body = self.request("/claude_state")
        self.assertEqual(status, 200)
        self.assertNotIn(KEY.encode(), body)
        return json.loads(body)

    def test_needs_the_login(self):
        self.assertEqual(self.request("/claude_state", auth=False)[0], 403)
        for path in ("/claude_save", "/claude_key", "/claude_test"):
            self.assertEqual(self.request(path, b"{}", auth=False)[0], 403)
            self.assertEqual(self.request(path, b"{}", headers={"Origin": "http://evil.example"})[0], 403)
            self.assertEqual(self.request(path)[0], 405)

    def test_off_by_default(self):
        status, body = self.request("/claude")
        self.assertEqual(status, 200)
        self.assertIn('href="/%s.html"' % self.MAIN_PAGE, body.decode("utf-8"))
        state = self.state()
        self.assertEqual((state["enabled"], state["has_key"], state["model"], state["hotkey"]),
                         (False, False, "claude-opus-5-6", "Ctrl+Alt+W"))
        self.assertFalse([name for name in self.tree() if name.startswith("claude")])

    def test_settings_are_saved_and_unknown_ones_are_not(self):
        wanted = {"enabled": True, "model": "claude-haiku-5-5", "hotkey": "Ctrl+Alt+J"}
        self.assertEqual(self.post("/claude_save", wanted)[0], 200)
        self.assertEqual(json.loads(self.read("claude.json")), wanted)
        self.assertEqual({k: self.state()[k] for k in wanted}, wanted)
        self.post("/claude_save", {"enabled": "yes", "model": "x", "hotkey": "Win+L"})
        self.assertEqual(json.loads(self.read("claude.json")),
                         {"enabled": False, "model": "claude-opus-5-6", "hotkey": "Ctrl+Alt+W"})

    def test_the_key_is_encrypted_and_stays_here(self):
        self.assertEqual(self.post("/claude_test", {})[1], {"result": "no_key"})
        status, state = self.post("/claude_key", {"key": "  %s\n" % KEY})
        self.assertEqual((status, state["has_key"]), (200, True))
        self.assertTrue(self.state()["has_key"])
        self.assertEqual(self.post("/claude_test", {})[1], {"result": "ok"})
        for name, data in self.tree().items():
            self.assertNotIn(KEY.encode(), data, name)
            self.assertNotIn(KEY.encode("utf-16-le"), data, name)
        self.assertNotIn("claude", json.dumps(self.backup()))
        for bad in ("short", KEY + "\r\nX-Header: 1", "今天好" * 10):
            self.assertEqual(self.post("/claude_key", {"key": bad})[0], 400)
        self.assertEqual(self.request("/claude_key", b'{"key": "' + KEY.encode())[0], 400)
        self.assertTrue(self.state()["has_key"])   # the good one is still there
        self.assertFalse(self.post("/claude_key", {"key": ""})[1]["has_key"])
        self.assertNotIn("claude.key", self.tree())
        self.proc.kill()
        self.assertNotIn(KEY, self.proc.stderr.read())


@requires("rust")
class ChewingClaudePageTests(ClaudePageTests):
    IME = "chewing"
    COOKIE_ID = "chewing_config_token"
    MAIN_PAGE = "config_tool"


@requires("rust")
class ProgramTests(BackupTestBase):
    def run_program(self, *args):
        appdata = os.path.dirname(self.pime)
        return subprocess.run([CLAUDE_EXE, *args], env=dict(os.environ, APPDATA=appdata), timeout=20).returncode

    def test_it_ends_at_once_when_switched_off(self):
        self.assertEqual(self.run_program(), 0)

    def test_without_a_key_it_does_not_connect(self):
        self.assertEqual(self.run_program("test-key"), 10)


if __name__ == "__main__":
    unittest.main()
