"""備份與還原 (cinbase-rs/src/configtool/backup.rs), served by both settings tools.

Only in the Rust tool: python/config_server.py has no such page."""

import base64
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_tool_impls import PYTHON_DIR, ROOT, requires, start_tool  # noqa: E402

LEARNED = '{"version":1,"entries":{"今":[["天",2,1.0]]}}'


class BackupTestBase(unittest.TestCase):
    IME = "chedayi"
    COOKIE_ID = "cinbase_config_token"
    MAIN_PAGE = "config"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pime = os.path.join(temp.name, "Roaming", "PIME")
        env = dict(os.environ, APPDATA=os.path.join(temp.name, "Roaming"),
                   LOCALAPPDATA=os.path.join(temp.name, "Local"))
        os.makedirs(self.pime)
        os.makedirs(env["LOCALAPPDATA"])
        self.proc, url = start_tool("rust", self.IME, "config", env, 60)
        self.addCleanup(self._stop)
        self.base, self.token = url.split("/login/")[0], url.split("token=")[1]

    def _stop(self):
        self.proc.kill()
        self.proc.communicate()

    def request(self, path, body=None, auth=True, headers=None):
        headers = dict(headers or {})
        if auth:
            headers["Cookie"] = "%s=%s" % (self.COOKIE_ID, self.token)
        request = urllib.request.Request(self.base + path, data=body, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, reply.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()

    def backup(self):
        status, body = self.request("/backup_file")
        self.assertEqual(status, 200)
        return json.loads(body)

    def restore(self, files, **changes):
        backup = {"format": "wime-backup", "version": 1, "created": 1, "files": files}
        backup.update(changes)
        status, body = self.request("/backup_file", json.dumps(backup).encode("utf-8"))
        return status, json.loads(body) if status == 200 else None

    def write(self, name, data):
        path = os.path.join(self.pime, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def read(self, name):
        with open(os.path.join(self.pime, *name.split("/")), "rb") as f:
            return f.read()

    def tree(self):
        out = {}
        for folder, _, names in os.walk(self.pime):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as f:
                    out[os.path.relpath(path, self.pime).replace("\\", "/")] = f.read()
        return out


@requires("rust")
class BackupRestoreTests(BackupTestBase):
    def test_needs_the_login(self):
        self.write("cinbase/learned.json", LEARNED.encode("utf-8"))
        for path, body in (("/backup", None), ("/backup_file", None), ("/backup_file", b"{}")):
            self.assertEqual(self.request(path, body, auth=False)[0], 403)
        self.assertEqual(self.request("/backup_file", b"{}", headers={"Origin": "http://evil.example"})[0], 403)

    def test_the_page_leads_back_to_the_settings(self):
        status, body = self.request("/backup")
        self.assertEqual(status, 200)
        back = '/%s.html' % self.MAIN_PAGE
        self.assertIn('href="%s"' % back, body.decode("utf-8"))
        self.assertEqual(self.request(back)[0], 200)

    def test_every_page_has_the_look_and_menu_of_the_settings(self):
        """The menu is taken from the settings page in the browser (menu.html):
        what it reads there has to exist, and every page has to be in it."""
        cinbase = self.MAIN_PAGE == "config"
        status, body = self.request("/config.htm" if cinbase else "/config_tool.html")
        settings = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn('id="navbar_top"' if cinbase else 'id="chewingSidebar"', settings)
        if cinbase:
            self.assertIn('imeFolderName = "%s"' % self.IME, self.request("/config.js")[1].decode("utf-8"))
        for name in ("phrases", "claude", "backup", "update") + (("lookup",) if cinbase else ()):
            page = self.request("/" + name)[1].decode("utf-8")
            self.assertIn("window.location.href = '/%s'" % name, settings)
            self.assertIn('id="pageMenu"', page)
            self.assertIn('<body class="%s">' % self.MAIN_PAGE, page)
            self.assertEqual(page.count("<h1>"), 1, name)
            for left in ("{style}", "{menu}", "{main_page}"):
                self.assertNotIn(left, page)
            for css in ("/css/bootstrap.min.css", "/css/config.css"):
                self.assertIn('href="%s"' % css, page)
                self.assertEqual(self.request(css)[0], 200)

    def test_round_trip_on_another_computer(self):
        files = {
            "chedayi/config.json": '{"selCinType": 2, "字": "今天好"}'.encode("utf-8"),
            "chedayi/cincount.json": b'{"a": {"\xe4\xbb\x8a": {"count": 1, "last": 1.5, "prev": {}}}}',
            "checj/userphrase.dat": "今=天\r\n".encode("utf-8"),
            "chephonetic/swkb.dat": "A 今\r\n".encode("big5"),   # not UTF-8: kept byte for byte
            "cinbase/learned.json": LEARNED.encode("utf-8"),
            "chewing/symbols.dat": "\ufeff★\r\n".encode("utf-8"),
        }
        for name, data in files.items():
            self.write(name, data)
        self.write("Rime/PIME.yaml", b"not ours")
        self.write("chedayi/config.json.bak-20261207", b"not a setting")
        backup = self.backup()
        self.assertEqual(set(backup["files"]), set(files))
        self.assertEqual(backup["files"]["checj/userphrase.dat"], "今=天\r\n")
        for name in files:
            os.remove(os.path.join(self.pime, *name.split("/")))
        status, reply = self.restore(backup["files"])
        self.assertEqual(status, 200)
        self.assertEqual((set(reply["restored"]), reply["skipped"]), (set(files), []))
        for name, data in files.items():
            self.assertEqual(self.read(name), data, name)

    def test_what_was_there_is_kept_and_can_be_restored(self):
        self.write("chedayi/config.json", b'{"selCinType": 2}')
        self.write("checj/swkb.dat", b"A x")
        status, reply = self.restore({"chedayi/config.json": '{"selCinType": 0}'})
        self.assertEqual(status, 200)
        self.assertEqual(self.read("chedayi/config.json"), b'{"selCinType": 0}')
        self.assertEqual(self.read("checj/swkb.dat"), b"A x")   # not in the backup: left alone
        with open(reply["undo"], encoding="utf-8") as f:
            undo = json.load(f)
        self.assertEqual(self.restore(undo["files"])[0], 200)
        self.assertEqual(self.read("chedayi/config.json"), b'{"selCinType": 2}')

    def test_files_that_are_not_backups_change_nothing(self):
        self.write("chedayi/config.json", b'{"selCinType": 2}')
        before = self.tree()
        good = {"chedayi/config.json": "{}"}
        for body in (b"", b"[1]", b"{}", b"\xff\xfe"):
            self.assertEqual(self.request("/backup_file", body)[0], 400, body)
        self.assertEqual(self.restore(good, format="x")[0], 400)
        self.assertEqual(self.restore(good, version=2)[0], 409)
        self.assertEqual(self.restore(good, version="1")[0], 400)
        self.assertEqual(self.restore([1])[0], 400)
        self.assertEqual(self.restore({"chedayi/config.json": "{broken"})[0], 400)
        self.assertEqual(self.tree(), before)

    def test_unknown_names_and_broken_parts_are_left_out(self):
        self.write("checj/config.json", b'{"old": 1}')
        bad = {"../evil.dat": "x", "chedayi/../../evil.dat": "x", "C:/evil.dat": "x", "chedayi/evil.exe": "x",
               "checj/config.json": "[1]", "cinbase/learned.json": 5,
               "chewing/chewing.dat": {"base64": base64.b64encode(b"not a dictionary").decode()}}
        status, reply = self.restore(dict(bad, **{"chedayi/config.json": '{"selCinType": 1, "curdir": "C:/evil"}'}))
        self.assertEqual(status, 200)
        self.assertEqual(reply["restored"], ["chedayi/config.json"])
        self.assertEqual(set(reply["skipped"]), set(bad))
        self.assertEqual(json.loads(self.read("chedayi/config.json")), {"selCinType": 1})   # no internal keys
        self.assertEqual(self.read("checj/config.json"), b'{"old": 1}')
        self.assertFalse([n for n in self.tree() if "evil" in n or n.endswith("chewing.dat")])

    def test_a_big_backup_is_accepted(self):
        status, reply = self.restore({"chedayi/userphrase.dat": "今=天\n" * 700000})   # over 4 MB
        self.assertEqual((status, reply["restored"]), (200, ["chedayi/userphrase.dat"]))


@requires("rust")
class ChewingBackupTests(BackupTestBase):
    IME = "chewing"
    COOKIE_ID = "chewing_config_token"
    MAIN_PAGE = "config_tool"

    def phrases(self):
        return [p["phrase"] for p in json.loads(self.request("/user_phrases")[1])["data"]]

    def edit(self, **changes):
        self.assertEqual(json.loads(self.request("/user_phrases", json.dumps(changes).encode("utf-8"))[1]),
                         {"result": 1})

    def test_the_page_leads_back_to_the_settings(self):
        status, body = self.request("/backup")
        self.assertEqual(status, 200)
        self.assertIn('href="/config_tool.html"', body.decode("utf-8"))
        self.assertEqual(self.request("/config_tool.html")[0], 200)

    def test_the_user_dictionary_is_restored_and_the_ime_told(self):
        phrase = {"phrase": "今天好", "bopomofo": "ㄐㄧㄣ ㄊㄧㄢ ㄏㄠˇ"}
        self.edit(add=[phrase])
        self.assertIn("今天好", self.phrases())
        backup = self.backup()
        self.edit(remove=[phrase])
        self.assertNotIn("今天好", self.phrases())
        stamp = os.path.join(self.pime, "chewing", "chewing-userphrase.stamp")
        os.utime(stamp, (1, 1))
        status, reply = self.restore(backup["files"])
        self.assertEqual((status, reply["skipped"]), (200, []))
        self.assertIn("chewing/chewing.dat", reply["restored"])
        self.assertIn("今天好", self.phrases())
        self.assertGreater(os.path.getmtime(stamp), time.time() - 60)


class BackupLinkTests(unittest.TestCase):
    def test_both_settings_pages_lead_to_the_backup_page(self):
        for parts in (("cinbase", "config", "config.htm"), ("input_methods", "chewing", "config_tool.html")):
            with open(os.path.join(PYTHON_DIR, *parts), encoding="utf-8") as f:
                self.assertEqual(f.read().count("window.location.href = '/backup'"), 1, parts)

    def test_the_page_names_every_file_a_backup_can_hold(self):
        folder = os.path.join(ROOT, "cinbase-rs", "src", "configtool")
        with open(os.path.join(folder, "backup.rs"), encoding="utf-8") as f:
            source = f.read()
        with open(os.path.join(folder, "backup.html"), encoding="utf-8") as f:
            page = f.read()
        names = source.split("const CINBASE_FILES")[1].split("];")[0].split('"')[1::2] + ["chewing.dat"]
        self.assertGreater(len(names), 5)
        for name in names:
            self.assertIn('"%s": "' % name, page)
        for ime in ("chedayi", "checj", "chephonetic", "chewing"):
            self.assertIn('%s: "' % ime, page)


if __name__ == "__main__":
    unittest.main()
