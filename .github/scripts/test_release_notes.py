import unittest

from release_notes import changes, filenames, render


class ReleaseNotesTests(unittest.TestCase):
    repo = "Els00Qan/ok-sp"
    tag = "v0.2.0"
    assets = [
        "ok-sp-win32-Standard-setup-0.2.0-http-update.exe",
        "ok-sp-win32-Standard-setup-0.2.0.exe",
        "ok-sp-win32-Standard-full-v0.2.0.zip",
        "ok-sp-win32-Standard-update.json",
    ]

    def test_bilingual_links(self):
        notes = render(self.repo, self.tag, self.assets, "")
        self.assertEqual(notes.count("| --- | --- |"), 2)
        for name in self.assets:
            url = f"https://github.com/{self.repo}/releases/download/{self.tag}/{name}"
            self.assertEqual(notes.count(url), 0 if name.endswith(".json") else 2)
        self.assertIn("rid=ok-sp&", notes)
        self.assertIn("自定义脚本", notes)
        self.assertNotIn("内置项目", notes)
        self.assertNotIn("Global", notes)

    def test_missing_asset(self):
        for name in self.assets:
            with self.subTest(name=name), self.assertRaises(ValueError):
                render(self.repo, self.tag, set(self.assets) - {name}, "")

    def test_prerelease(self):
        tag = "v0.2.0-beta.1"
        assets = [name.replace("0.2.0", "0.2.0-beta.1") for name in self.assets]
        notes = render(self.repo, tag, assets, "")
        self.assertIn("setup-0.2.0-beta.1-http-update.exe", notes)
        self.assertNotIn("mirrorchyan.com", notes)
        self.assertNotIn("releases/latest/download", notes)

    def test_only_current_notes(self):
        log = "## OK-SP v0.2.0-beta.1\n- beta\n## OK-SP v0.2.0 · 版本说明\n\n- 本次更新\n## OK-SP v0.1.17\n- old"
        self.assertEqual(changes(self.tag, log), "- 本次更新")
        self.assertEqual(changes("v0.2.1", log), "")

    def test_invalid_label(self):
        with self.assertRaises(ValueError):
            filenames("v0.2.0/test")
