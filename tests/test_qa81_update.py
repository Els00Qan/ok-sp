"""Offline regression coverage for QA81 #72 update failure prompts."""
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from pyappify import package_apply as ap, package_update as pu
import portable_update as guard
import update_sources
import update_ui


class PromptTextTest(unittest.TestCase):
    def test_blocked_messages_keep_package_and_explain_manual_migration(self):
        busy = guard.blocked_message("ok-sp.exe 正被占用，请关闭启动器")
        blocked = guard.blocked_message("无法替换 ok-sp.exe：安装目录没有写入权限")
        old_job = guard.blocked_message("当前更新任务由旧版更新器生成，旧版更新器自身无法处理此格式")
        for text in (busy, blocked, old_job):
            self.assertIn("已保留更新包", text)
            self.assertIn("无需重新下载", text)
            self.assertIn("手动迁移", text)
            self.assertIn("settings-standard.json", text)
        self.assertIn("关闭启动器", busy)
        self.assertNotIn("没有写入权限", busy)
        self.assertIn("没有写入权限", blocked)
        self.assertNotIn("关闭启动器", blocked)
        self.assertIn("旧版更新器", old_job)


@unittest.skipUnless(os.name == "nt", "Windows portable launcher")
class OldUpdaterTest(unittest.TestCase):
    @staticmethod
    def log():
        logger = logging.Logger("test-qa81")
        logger.addHandler(logging.NullHandler())
        return logger

    def test_old_updater_api_error_keeps_job_without_full_fallback(self):
        class OldUpdater:
            def sync_launcher(self, *args, **kwargs):
                return True
        old = OldUpdater()
        job = dict(package_path=str(Path("app/.update/full.zip")),
                   full_fallback={"url": "mock://full"}, cleanup=["package"])
        def apply(job, log):
            old.sync_launcher("app", {}, ())
            return True
        logger = self.log()
        with self.assertLogs(logger, "ERROR") as messages:
            with self.assertRaises(AttributeError):
                guard.run_job(old, apply, job, logger)
        output = "\n".join(messages.output)
        self.assertIn("old updater", output)
        self.assertIn("已保留更新包", output)
        self.assertIn("手动迁移", output)
        self.assertIsNone(job["full_fallback"])
        self.assertEqual(job["cleanup"], [])

    def test_old_updater_apply_failure_logs_recovery_not_redownload(self):
        class OldUpdater:
            def sync_launcher(self, *args, **kwargs):
                return True
        job = dict(package_path=str(Path("app/.update/incremental.zip")),
                   full_fallback={"url": "mock://full"}, cleanup=["package"])
        def apply(job, log):
            raise NotImplementedError("legacy updater schema")
        logger = self.log()
        with self.assertLogs(logger, "ERROR") as messages:
            with self.assertRaises(NotImplementedError):
                guard.run_job(OldUpdater(), apply, job, logger)
        output = "\n".join(messages.output)
        self.assertIn("old updater", output)
        self.assertIn("已保留更新包", output)
        self.assertIn("手动迁移", output)
        self.assertIsNone(job["full_fallback"])
        self.assertEqual(job["cleanup"], [])

    def test_missing_old_sync_hook_keeps_package_and_reports_manual_migration(self):
        class OldUpdater:
            pass
        job = dict(package_path=str(Path("app/.update/full.zip")),
                   full_fallback={"url": "mock://full"}, cleanup=["package"])
        logger = self.log()
        with self.assertLogs(logger, "ERROR") as messages:
            with self.assertRaises(guard.UpdaterUnsupported):
                guard.run_job(OldUpdater(), lambda *_: self.fail("incompatible applier ran"), job, logger)
        output = "\n".join(messages.output)
        self.assertIn("old updater", output)
        self.assertIn("已保留更新包", output)
        self.assertIn("手动迁移", output)
        self.assertIsNone(job["full_fallback"])
        self.assertEqual(job["cleanup"], [])


    def test_archive_failure_does_not_disable_normal_full_fallback(self):
        old = SimpleNamespace(sync_launcher=lambda *_: True)
        hook = old.sync_launcher
        job = dict(full_fallback={"url": "mock://full"}, cleanup=["package"])
        def unreadable(*_):
            raise zipfile.BadZipFile("invalid package")
        with self.assertRaises(zipfile.BadZipFile):
            guard.run_job(old, unreadable, job, self.log())
        self.assertEqual(job["full_fallback"]["url"], "mock://full")
        self.assertEqual(job["cleanup"], ["package"])
        self.assertIs(old.sync_launcher, hook)


class StartInstallPromptTest(unittest.TestCase):
    def test_old_updater_missing_start_hook_raises_explicit_blocked_error(self):
        with patch.object(update_sources, "prepare_applier", return_value="script"), \
             patch.object(update_ui.update_sources.pu, "_start_applier", None):
            with self.assertRaises(guard.UpdaterUnsupported) as caught:
                update_ui.start_install("job", before_start=lambda: self.fail("unexpected backup"))
        message = str(caught.exception)
        self.assertIn("旧版更新器", message)
        self.assertIn("已保留更新包", message)
        self.assertIn("手动迁移", message)

    def test_launch_permission_error_keeps_package_guidance(self):
        with patch.object(update_sources, "prepare_applier", return_value="script"), \
             patch.object(update_ui.update_sources.pu, "_start_applier",
                          side_effect=PermissionError(13, "denied")):
            with self.assertRaises(guard.UpdateBlocked) as caught:
                update_ui.start_install("job")
        message = str(caught.exception)
        self.assertIn("无法启动更新安装程序", message)
        self.assertIn("已保留更新包", message)
        self.assertIn("手动迁移", message)


@unittest.skipUnless(os.name == "nt", "Windows portable launcher")
class PortablePreflightTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "data/apps/ok-sp"
        self.stage = self.folder / ap.UPDATE_DIR
        self.stage.mkdir(parents=True)
        (self.root / "ok-sp.cmd").touch()
        self.target = self.root / "ok-sp.exe"
        self.target.write_bytes(b"old")
        self.old = {ap.PORTABLE_LAUNCHER: b"old", "status.txt": b"old"}
        self.new = {ap.PORTABLE_LAUNCHER: b"new", "status.txt": b"new"}
        for name, body in self.old.items():
            (self.folder / name).write_bytes(body)
        self.manifest = self.folder / ap.PACKAGE_FILE
        self.manifest.write_text(self.spec("v1.0.0", self.old), "utf8")
        self.job_path = self.stage / pu.JOB_FILE
        self.delta = self.stage / "incremental.zip"
        self.full = self.stage / "full.zip"
        self.job = dict(app_dir=str(self.folder), pid=os.getpid(), version="v1.0.1",
                        package_path=str(self.delta), cleanup=[str(self.delta)],
                        full_fallback={"url": "mock://full"})
        self.archives()
        self.job_path.write_text(json.dumps(self.job), "utf8")
        self.download = self.enterContext(patch.object(ap, "download", return_value=str(self.full)))
        self.restart = self.enterContext(patch.object(ap, "relaunch"))
        self.enterContext(patch.object(pu, "find_app_dir", return_value=str(self.folder)))
        self.log = logging.Logger("test-qa81-portable")
        self.log.addHandler(logging.NullHandler())

    @staticmethod
    def spec(version, files):
        return json.dumps(dict(format=1, app="ok-sp", platform="win32", profile="Standard",
                               version=version, files={
                                   k: dict(size=len(v), sha256=hashlib.sha256(v).hexdigest())
                                   for k, v in files.items()}))

    def archives(self):
        prefix = "data/apps/ok-sp/"
        for path in (self.delta, self.full):
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(prefix + ap.PACKAGE_FILE, self.spec("v1.0.1", self.new))
                for name, body in self.new.items():
                    archive.writestr(prefix + name, body)
                if path == self.delta:
                    archive.writestr(ap.CHANGES_FILE, json.dumps(dict(
                        modified=[prefix + k for k in self.new],
                        deleted=[prefix + k for k in self.old.keys() - self.new.keys()])))

    def apply(self):
        self.job["pid"] = 0
        return guard.run_job(ap, ap.run_job, self.job, self.log)

    def test_known_launcher_busy_explains_package_retained_and_manual_migration(self):
        import win32file, win32con
        handle = win32file.CreateFile(str(self.target), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                      None, win32con.OPEN_EXISTING, 0, None)
        try:
            with self.assertRaises(guard.LauncherBusy) as caught:
                update_sources.prepare_applier(self.job_path)
        finally:
            handle.Close()
        message = str(caught.exception)
        self.assertIn("占用，请关闭启动器", message)
        self.assertIn("已保留更新包", message)
        self.assertIn("无需重新下载", message)
        self.assertIn("手动迁移", message)
        self.assertIn(self.stage.name, message)
        self.assertNotIn("没有写入权限", message)
        self.assertTrue(self.delta.is_file())
        self.assertEqual(json.loads(self.manifest.read_bytes())["version"], "v1.0.0")

    def test_no_write_permission_is_not_reported_as_known_launcher_busy(self):
        import win32file
        with patch.object(win32file, "CreateFile", side_effect=PermissionError(13, "denied", None, 5)):
            with self.assertRaises(guard.UpdateBlocked) as caught:
                update_sources.prepare_applier(self.job_path)
        self.assertNotIsInstance(caught.exception, guard.LauncherBusy)
        message = str(caught.exception)
        self.assertIn("没有写入权限", message)
        self.assertIn("已保留更新包", message)
        self.assertIn("无需重新下载", message)
        self.assertIn("手动迁移", message)
        self.assertNotIn("关闭启动器", message)
        self.assertTrue(self.delta.is_file())

    def test_staging_write_permission_error_keeps_package_and_guidance(self):
        with patch.object(update_sources.tempfile, "mkstemp", side_effect=PermissionError(13, "denied")):
            with self.assertRaises(guard.UpdateBlocked) as caught:
                update_sources.prepare_applier(self.job_path)
        self.assertNotIsInstance(caught.exception, guard.LauncherBusy)
        message = str(caught.exception)
        self.assertIn("没有写入权限", message)
        self.assertIn("已保留更新包", message)
        self.assertIn("无需重新下载", message)
        self.assertIn("手动迁移", message)
        self.assertTrue(self.delta.is_file())

    def test_missing_hook_blocks_even_with_no_launcher_lock(self):
        with patch.object(ap, 'sync_launcher', None):
            with self.assertRaises(guard.UpdaterUnsupported):
                update_sources.prepare_applier(self.job_path)
        self.assertTrue(self.delta.is_file())

    def test_legacy_job_format_reports_old_updater_and_keeps_package(self):
        legacy = dict(self.job)
        legacy.pop("pid")
        self.job_path.write_text(json.dumps(legacy), "utf8")
        with self.assertRaises(guard.UpdaterUnsupported) as caught:
            update_sources.prepare_applier(self.job_path)
        message = str(caught.exception)
        self.assertIn("旧版更新器", message)
        self.assertIn("已保留更新包", message)
        self.assertIn("手动迁移", message)
        self.assertTrue(self.delta.is_file())

    def test_old_updater_missing_api_reports_old_updater(self):
        with patch.object(update_sources.package_apply, "launcher_path",
                          side_effect=AttributeError("legacy package_apply")):
            with self.assertRaises(guard.UpdaterUnsupported) as caught:
                update_sources.prepare_applier(self.job_path)
        message = str(caught.exception)
        self.assertIn("旧版更新器", message)
        self.assertIn("已保留更新包", message)
        self.assertIn("手动迁移", message)

    def test_foreign_launcher_race_keeps_zip_and_logs_manual_migration(self):
        def competing_install(*args):
            self.target.write_bytes(b"custom")
            return False
        with patch.object(ap, "sync_launcher", side_effect=competing_install), \
             self.assertLogs(self.log) as messages:
            self.assertFalse(self.apply())
        output = "\n".join(messages.output)
        self.assertIn("Manual recovery required", output)
        self.assertIn("已保留更新包", output)
        self.assertIn("手动迁移", output)
        self.assertNotIn("Close the launcher", output)
        self.download.assert_not_called()
        self.assertTrue(self.delta.is_file())
        self.assertEqual(self.target.read_bytes(), b"custom")

    def test_sync_permission_error_distinguishes_write_permission(self):
        with patch.object(guard, "_rename", side_effect=PermissionError(13, "denied", None, 5)), \
             self.assertLogs(self.log) as messages:
            self.assertFalse(self.apply())
        output = "\n".join(messages.output)
        self.assertIn("no write permission", output)
        self.assertIn("已保留更新包", output)
        self.assertIn("手动迁移", output)
        self.assertNotIn("Close the launcher", output)
        self.download.assert_not_called()
        self.assertTrue(self.delta.is_file())


class UpdatePromptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel, QPushButton, QWidget
        self.panel = p = QWidget()
        p.setAttribute(Qt.WA_DontShowOnScreen)
        p.update_button = QPushButton(p)
        p.update_status = QLabel(p)
        p.auto_update = SimpleNamespace(isChecked=lambda: True)
        p.worker = SimpleNamespace(preparing=False)
        p.running = p.entering = p.brewing = False
        p.notes = []
        p.note = p.notes.append
        self.closed = self.enterContext(patch.object(p, "close"))
        self.u = update_ui.Updates(p, True)
        self.u.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.u.shutdown)

    def test_blocked_install_keeps_staged_job_and_offers_retry(self):
        staged = ("v0.2.0", "job")
        self.u.stage = staged
        blocked = guard.UpdateBlocked(guard.blocked_message("无法写入安装目录（没有写入权限）"))
        with patch.object(self.u, "ready", return_value=True), \
             patch.object(update_ui, "start_install", side_effect=blocked), \
             patch.object(update_ui.QMessageBox, "warning",
                          return_value=update_ui.QMessageBox.Retry) as warning, \
             patch.object(self.u, "download") as fetch:
            self.u.install()
            self.assertEqual(self.u.stage, staged)
            self.assertTrue(self.u.install_timer.isActive())
            self.closed.assert_not_called()
            fetch.assert_not_called()
            warning.assert_called_once()
            self.assertIn("已保留更新包", self.panel.update_status.text())
            self.assertIn("手动迁移", self.panel.update_status.text())


if __name__ == "__main__":
    unittest.main()
