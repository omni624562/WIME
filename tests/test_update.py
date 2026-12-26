"""檢查更新 (cinbase-rs/src/configtool/update.rs): the page's endpoints and the
daily check, against a local folder instead of GitHub (WIME_UPDATE_TEST_FEED).
Nothing is started: with WIME_CONFIG_TEST_LAUNCH=print the tool prints what it
would run. Only in the Rust tool."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_tool_impls import PYTHON_DIR, ROOT, RUST_CONFIG_EXE, requires  # noqa: E402
from test_backup_restore import BackupTestBase  # noqa: E402

NEW = "99.0.0-beta1"
FILE = "WIME-%s-dayi-chewing-checj-setup.exe" % NEW
INSTALLER = b"MZ not really an installer" * 5000

with open(os.path.join(ROOT, "version.txt"), encoding="utf-8") as f:
    INSTALLED = f.read().strip()


def release(version=NEW, data=INSTALLER):
    name = "WIME-%s-dayi-chewing-checj-setup.exe" % version
    return {"tag_name": "v" + version, "draft": False, "prerelease": True, "assets": [{
        "name": name, "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        "browser_download_url": "https://github.com/omni624562/WIME/releases/download/v%s/%s" % (version, name)}]}


class Feed:
    def make_feed(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.feed = temp.name
        os.environ["WIME_UPDATE_TEST_FEED"] = temp.name
        self.addCleanup(os.environ.pop, "WIME_UPDATE_TEST_FEED", None)

    def publish(self, *releases, installer=INSTALLER):
        with open(os.path.join(self.feed, "releases.json"), "w", encoding="utf-8") as f:
            json.dump(releases, f)
        with open(os.path.join(self.feed, FILE), "wb") as f:
            f.write(installer)


@requires("rust")
class UpdatePageTests(Feed, BackupTestBase):
    def setUp(self):
        self.make_feed()
        super().setUp()
        self.downloads = os.path.join(os.path.dirname(os.path.dirname(self.pime)), "Local", "PIME", "update")

    def post(self, path, data=None):
        status, body = self.request(path, json.dumps(data or {}).encode("utf-8"))
        return status, json.loads(body) if status == 200 else None

    def finish(self, path):
        """Start a job and wait for its end"""
        self.assertEqual(self.post(path)[0], 200)
        deadline = time.time() + 20
        while time.time() < deadline:
            state = json.loads(self.request("/update_state")[1])
            if state["state"] not in ("checking", "downloading", "starting"):
                return state
            time.sleep(0.05)
        self.fail("still busy: %r" % state)

    def test_needs_the_login(self):
        self.assertEqual(self.request("/update_state", auth=False)[0], 403)
        for path in ("/update_check", "/update_install", "/update_auto"):
            self.assertEqual(self.request(path, b"{}", auth=False)[0], 403)
            self.assertEqual(self.request(path, b"{}", headers={"Origin": "http://evil.example"})[0], 403)
            self.assertEqual(self.request(path)[0], 405)

    def test_the_page_and_the_first_state(self):
        status, body = self.request("/update")
        self.assertEqual(status, 200)
        self.assertIn('href="/%s.html"' % self.MAIN_PAGE, body.decode("utf-8"))
        state = json.loads(self.request("/update_state")[1])
        self.assertEqual((state["installed"], state["state"], state["auto"]), (INSTALLED, "idle", False))
        self.assertNotIn("update.json", self.tree())   # looking writes nothing

    def test_download_check_and_start(self):
        self.publish(release(INSTALLED), release())
        self.assertEqual(self.post("/update_install")[0], 409)   # nothing found yet
        state = self.finish("/update_check")
        self.assertEqual((state["state"], state["version"], state["size"]), ("available", NEW, len(INSTALLER)))
        os.makedirs(self.downloads)
        for name in ("WIME-1.0.0-dayi-chewing-checj-setup.exe", "other.txt"):
            open(os.path.join(self.downloads, name), "w").close()
        self.assertEqual(self.finish("/update_install")["state"], "started")
        path = os.path.join(self.downloads, FILE)
        self.assertEqual(self.proc.stdout.readline().strip(), "RUN " + path)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), INSTALLER)
        self.assertEqual(sorted(os.listdir(self.downloads)), [FILE, "other.txt"])   # the old installer is gone

    def test_a_file_with_another_hash_is_deleted_not_started(self):
        self.publish(release(), installer=INSTALLER[:-1] + b"!")
        self.finish("/update_check")
        state = self.finish("/update_install")
        self.assertEqual((state["state"], state["error"]), ("failed", "mismatch"))
        self.assertEqual(os.listdir(self.downloads), [])
        self.proc.kill()
        self.assertNotIn("RUN", self.proc.stdout.read())

    def test_nothing_newer_and_no_answer(self):
        self.publish(release(INSTALLED), release("1.0.0"))
        self.assertEqual(self.finish("/update_check")["state"], "current")
        os.remove(os.path.join(self.feed, "releases.json"))
        state = self.finish("/update_check")
        self.assertEqual((state["state"], state["error"]), ("failed", "check"))
        with open(os.path.join(self.feed, "releases.json"), "w") as f:
            f.write('{"message": "API rate limit exceeded"}')
        self.assertEqual(self.finish("/update_check")["error"], "check")

    def test_the_daily_check_switch(self):
        self.write("update.json", b'{"notified": "1.0.0"}')
        self.assertTrue(self.post("/update_auto", {"auto": True})[1]["auto"])
        self.assertEqual(json.loads(self.read("update.json")), {"notified": "1.0.0", "auto": True})
        self.assertFalse(self.post("/update_auto", {"auto": False})[1]["auto"])
        self.assertEqual(self.post("/update_auto", {"auto": "yes"})[0], 400)


@requires("rust")
class ChewingUpdatePageTests(UpdatePageTests):
    IME = "chewing"
    COOKIE_ID = "chewing_config_token"
    MAIN_PAGE = "config_tool"


@requires("rust")
class DailyCheckTests(Feed, unittest.TestCase):
    def setUp(self):
        self.make_feed()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.appdata = temp.name
        self.settings = os.path.join(temp.name, "PIME", "update.json")
        os.makedirs(os.path.dirname(self.settings))

    def check(self, **settings):
        if settings:
            with open(self.settings, "w", encoding="utf-8") as f:
                json.dump(settings, f)
        env = dict(os.environ, APPDATA=self.appdata, LOCALAPPDATA=self.appdata, WIME_PY_DIR=PYTHON_DIR,
                   WIME_CONFIG_TEST_LAUNCH="print")
        done = subprocess.run([RUST_CONFIG_EXE, "update-check"], env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=30)
        return done.returncode, done.stdout.strip()

    def saved(self):
        with open(self.settings, encoding="utf-8") as f:
            return json.load(f)

    def test_off_by_default(self):
        # no feed: any attempt to look would fail with exit code 1
        self.assertEqual(self.check(), (0, ""))
        self.assertEqual(self.check(auto=False), (0, ""))
        self.assertEqual(self.check(auto=False, checked=0), (0, ""))
        self.assertEqual(self.saved(), {"auto": False, "checked": 0})

    def test_one_notification_per_version_and_one_look_per_day(self):
        self.publish(release())
        self.assertEqual(self.check(auto=True), (0, "NOTIFY %s chedayi" % NEW))
        saved = self.saved()
        self.assertEqual((saved["auto"], saved["notified"]), (True, NEW))
        self.assertAlmostEqual(saved["checked"], time.time(), delta=60)
        self.assertEqual(self.check(auto=True, checked=0, notified=NEW), (0, ""))
        self.assertEqual(self.check(auto=True, checked=0, notified="98.0.0"), (0, "NOTIFY %s chedayi" % NEW))
        os.remove(os.path.join(self.feed, "releases.json"))
        self.assertEqual(self.check(auto=True, checked=time.time() - 3600), (0, ""))   # does not look

    def test_a_failed_look_is_tried_again(self):
        self.assertEqual(self.check(auto=True), (1, ""))
        self.assertEqual(self.saved(), {"auto": True})

    def test_nothing_newer(self):
        self.publish(release(INSTALLED))
        self.assertEqual(self.check(auto=True), (0, ""))
        self.assertIn("checked", self.saved())


if __name__ == "__main__":
    unittest.main()
