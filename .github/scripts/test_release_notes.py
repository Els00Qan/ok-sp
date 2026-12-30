import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from release_notes import changes, filenames, render, write_checksums


class ReleaseNotesTests(unittest.TestCase):
    repo = "Els00Qan/ok-sp"
    tag = "v0.2.0"
    assets = [
        "ok-sp-win32-Standard-setup-0.2.0-http-update.exe",
        "ok-sp-win32-Standard-setup-0.2.0.exe",
        "ok-sp-win32-Standard-full-v0.2.0.zip",
        "ok-sp-win32-Standard-update.json",
    ]

    def test_announcement_contains_only_changelog_bullets(self):
        log = (
            "# 更新记录\n\n"
            "## OK-SP v0.2.0 · 测试版本\n\n"
            "- 第一项更新\n"
            "- 第二项更新\n\n"
            "[完整更新记录](https://example.invalid/)\n\n"
            "## OK-SP v0.1.9\n\n"
            "- 旧版本内容\n"
        )
        notes = render(self.repo, self.tag, self.assets, log)
        self.assertTrue(notes.startswith("- 第一项更新\n- 第二项更新\n"))
        self.assertTrue(notes.rstrip().endswith(
            "可在发条雀「设置 → 应用启动器」填写）。"))
        self.assertIn("https://mirrorchyan.com/zh/projects?rid=ok-sp", notes)
        self.assertIn("Mirror酱", notes)
        for unwanted in ("安装", "风险", "旧版本内容"):
            self.assertNotIn(unwanted, notes)

    def test_checksums_cover_exact_release_bytes_without_changing_the_notes(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        (folder / "other.bin").write_bytes(b"not published")
        expected = []
        for i, name in enumerate(filenames(self.tag)):
            data = bytes([i]) * (1024 * 1024 + 3)
            (folder / name).write_bytes(data)
            expected.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
        report = write_checksums(folder, self.tag)
        self.assertEqual(report.name, "SHA256SUMS.txt")
        self.assertEqual(report.read_bytes(), "".join(expected).encode("ascii"))
        self.assertEqual(write_checksums(folder, self.tag).read_bytes(), "".join(expected).encode("ascii"))

    def test_empty_release_asset_cannot_get_a_checksum_report(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        for name in filenames(self.tag):
            (folder / name).write_bytes(b"asset")
        (folder / filenames(self.tag)[0]).write_bytes(b"")
        with self.assertRaises(ValueError):
            write_checksums(folder, self.tag)
        self.assertFalse((folder / "SHA256SUMS.txt").exists())

    def test_missing_asset(self):
        for name in self.assets:
            with self.subTest(name=name), self.assertRaises(ValueError):
                render(self.repo, self.tag, set(self.assets) - {name}, "## OK-SP v0.2.0\n- 更新")

    def test_missing_notes(self):
        with self.assertRaises(ValueError):
            render(self.repo, self.tag, self.assets, "## OK-SP v0.1.9\n- 旧版本内容")

    def test_prerelease(self):
        tag = "v0.2.0-beta.1"
        assets = [name.replace("0.2.0", "0.2.0-beta.1") for name in self.assets]
        notes = render(self.repo, tag, assets, "## OK-SP v0.2.0-beta.1\n- 测试版更新")
        self.assertTrue(notes.startswith("- 测试版更新\n"))
        self.assertIn("https://mirrorchyan.com/zh/projects?rid=ok-sp", notes)

    def test_only_current_notes(self):
        log = "## OK-SP v0.2.0-beta.1\n- beta\n## OK-SP v0.2.0 · 版本说明\n\n- 本次更新\n## OK-SP v0.1.17\n- old"
        self.assertEqual(changes(self.tag, log), "- 本次更新")
        self.assertEqual(changes("v0.2.1", log), "")
        self.assertEqual(
            changes("v1.0.0", "## 发条雀 · SilverPinion v1.0.0 · 正式版\n\n- 品牌升级\n## OK-SP v0.2.29\n- old"),
            "- 品牌升级",
        )

    def test_invalid_label(self):
        with self.assertRaises(ValueError):
            filenames("v0.2.0/test")


if __name__ == "__main__":
    unittest.main()
