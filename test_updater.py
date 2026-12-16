import hashlib
from io import BytesIO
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
