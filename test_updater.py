import hashlib
import json
from contextlib import redirect_stdout, chdir
from io import BytesIO, StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import updater as u


def metadata():
    return dict(tag_name="v1.10.0", draft=False, prerelease=False, assets=[
        dict(name=u.PACKAGE, state="uploaded", size=3, digest="sha256:" + hashlib.sha256(b"abc").hexdigest(),
             browser_download_url=f"{u.RELEASES}/download/v1.10.0/{u.PACKAGE}")])


class UpdateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stage = self.root / "cache/upgrade-test"
        self.stage.mkdir(parents=True)

    def test_stable_newer_only(self):
        self.assertEqual(u.parse_release(metadata(), "v1.9.9").tag, "v1.10.0")
        for current in ("v1.10.0", "v2.0.0"):
            self.assertIsNone(u.parse_release(metadata(), current))
        for key in ("prerelease", "draft"):
            self.assertIsNone(u.parse_release(dict(metadata(), **{key: True}), "v0.0.1"))
        with self.assertRaises(ValueError):
            u.version("v1.10.0/../bad")

    def test_require_standard_and_digest(self):
        for key, bad in (("name", "other.zip"), ("browser_download_url", "https://invalid.example/"),
                         ("digest", None), ("size", 0), ("state", "pending")):
            data = metadata()
            data["assets"][0][key] = bad
            with self.assertRaises(ValueError):
                u.parse_release(data, "v0.0.1")

    def test_reject_untrusted_redirect(self):
        for url in ("http://github.com/foo", "https://github.com.bad.example/test"):
            with self.assertRaises(ValueError):
                u.GithubRedirect().redirect_request(None, None, 302, "", {}, url)

    def test_download(self):
        release = u.parse_release(metadata(), "v0.0.1")
        for i, bad in enumerate((b"ab", b"xyz", b"abcd")):
            with patch.object(u, "request", return_value=BytesIO(bad)), self.assertRaises(ValueError):
                u.download(release, self.stage / str(i), lambda _: None)
        with patch.object(u, "request", return_value=BytesIO(b"abc")):
            u.download(release, self.stage / "good", lambda _: None)
        self.assertEqual((self.stage / "good").read_bytes(), b"abc")

    def test_network_worker_reports_offline(self):
        out = StringIO()
        with patch.object(u, "request", side_effect=u.URLError("offline")), redirect_stdout(out):
            self.assertEqual(u.worker(["--check"]), 1)
        self.assertIn("无法连接", json.loads(out.getvalue())["error"])

    def test_worker_stages_only_after_verify(self):
        archive = self.bundle()
        content = archive.read_bytes()
        archive.unlink()
        (self.root / "data/python").mkdir(parents=True)
        args = ["--prepare", "v1.10.0", str(len(content)), hashlib.sha256(content).hexdigest()]
        out = StringIO()
        with chdir(self.stage), redirect_stdout(out), patch.object(u, "request", return_value=BytesIO(content)):
            self.assertEqual(u.worker(args), 0)
        updates = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(updates[-3:], [{"progress":100}, {"progress":None}, {"ready":True}])
        self.assertTrue((self.stage / "apply.py").is_file())
        self.assertFalse((self.root / "ok-sp.exe").exists())

    def test_worker_incomplete_download_never_signals_ready(self):
        out = StringIO()
        args = ["--prepare", "v1.10.0", "500", "0"*64]
        with chdir(self.stage), redirect_stdout(out), patch.object(u, "request", return_value=BytesIO(b"abc")):
            self.assertEqual(u.worker(args), 1)
        self.assertNotIn("ready", out.getvalue())
        self.assertIn("error", json.loads(out.getvalue().splitlines()[-1]))
        self.assertFalse((self.stage / "apply.py").exists())

    def bundle(self, extra=None):
        archive = self.stage / u.PACKAGE
        with ZipFile(archive, "w") as z:
            for path in u.REQUIRED:
                z.writestr("ok-sp/" + path, 'VERSION = "v1.10.0"\n')
            if extra:
                z.writestr(extra, b"unexpected")
        return archive

    def test_reject_path_escape_or_settings(self):
        for path in ("../file", "ok-sp/data/config/settings-standard.json", "ok-sp/logs/foo",
                     "ok-sp/data/app/../../test", "ok-sp/data/app/x:ads", "ok-sp/data/app/CON",
                     "ok-sp/data/app/APP.py", "ok-sp/data/app/..\\config\\test"):
            with self.assertRaises(ValueError):
                u.unpack(self.bundle(path), self.stage, "v1.10.0")
        with self.assertRaises(ValueError):
            u.unpack(self.bundle(), self.stage, "v1.11.0")
        self.assertFalse((self.stage / "ok-sp").exists())

    def create_old(self):
        for path in (*u.REQUIRED, "data/config/user", "logs/preserved"):
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("old")
        u.unpack(self.bundle(), self.stage, "v1.10.0")

    def test_swap_keeps_state(self):
        self.create_old()
        u.swap(self.root, self.stage, lambda _: None)
        for path in u.REQUIRED:
            self.assertEqual((self.stage / "previous" / path).read_text(), "old")
            self.assertIn("v1.10.0", (self.root / path).read_text())
        for path in ("data/config/user", "logs/preserved"):
            self.assertEqual((self.root / path).read_text(), "old")

    def test_rollback_after_failed_self_test(self):
        self.create_old()

        def fail(_):
            raise RuntimeError("test failed")

        with self.assertRaises(RuntimeError):
            u.swap(self.root, self.stage, fail)
        for path in u.REQUIRED:
            self.assertEqual((self.root / path).read_text(), "old")

    def test_rollback_partial_install(self):
        self.create_old()
        (self.stage / "ok-sp/data/repo").rename(self.stage / "missing")
        with self.assertRaises(OSError):
            u.swap(self.root, self.stage, lambda _: None)
        for path in u.REQUIRED:
            self.assertEqual((self.root / path).read_text(), "old")
