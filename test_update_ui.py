"""End-to-end Qt process tests using a local stand-in for a stalled remote server."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

import update_ui as ui
import updater


class UpdateWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "cache").mkdir()
        self.stub = self.root / "check.py"
        self.stub.write_text("import time; time.sleep(40)", encoding="utf8")
        self.enterContext(patch.object(updater, "__file__", str(self.stub)))
        self.helper = self.enterContext(patch.object(updater, "start_helper"))
        self.panel = p = QWidget()
        p.setAttribute(Qt.WA_DontShowOnScreen)
        p.update_button = QPushButton(p)
        p.update_status = QLabel(p)
        p.auto_update = SimpleNamespace(isChecked=lambda: True)
        p.worker = SimpleNamespace(preparing=False)
        p.running = p.entering = p.brewing = False
        p.note = lambda msg: None
        self.release = updater.Release("v9.0.0", 100, "f"*64, "")
        self.u = ui.Updates(p, self.root, True)
        self.u.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.closing = self.enterContext(patch.object(p, "close"))

    def wait_until(self, condition, ms=3500):
        loop = QEventLoop()
        timer = QTimer(loop)
        timer.timeout.connect(lambda: loop.quit() if condition() else None)
        timer.start(10)
        deadline = QTimer(loop)
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(ms)
        try:
            if not condition():
                loop.exec()
        finally:
            timer.stop()
            deadline.stop()
            loop.deleteLater()
        self.assertTrue(condition(), self.panel.update_status.text())

    def tearDown(self):
        self.u.shutdown()
        self.wait_until(lambda: self.u.job is None and not list((self.root / "cache").iterdir()))
        self.panel.deleteLater()
        self.qt.processEvents()

    def check_idle(self):
        self.wait_until(lambda: self.u.job is None)
        self.assertIsNone(self.u.stage)
        self.assertFalse(self.u.dialog.isVisible())
        self.assertTrue(self.panel.update_button.isEnabled())
        self.assertFalse(self.u.installing or self.u.watch.isActive())
        self.helper.assert_not_called()
        self.closing.assert_not_called()

    def test_offline_startup_and_retry(self):
        with patch.object(ui, "CHECK_MS", 180):
            self.u.startup()
            self.assertFalse(self.u.dialog.isVisible())
            self.check_idle()
            self.assertIn("检查更新超时", self.panel.update_status.text())
        self.stub.write_text('print(\'{"release":null}\')', encoding="utf8")
        self.u.check()
        self.check_idle()
        self.assertIn("最新正式版", self.panel.update_status.text())

    def test_connection_timeout_not_modal(self):
        with patch.object(ui, "CONNECT_MS", 200):
            self.u.begin_download(self.release)
            self.assertTrue(self.u.dialog.isVisible())
            self.assertFalse(self.u.dialog.isModal())
            self.assertTrue(self.panel.isEnabled())
            self.assertFalse(self.u.installing)
            self.check_idle()
            self.assertIn("连接 GitHub 超时", self.panel.update_status.text())

    def test_progress_then_stall(self):
        self.stub.write_text("""import time
open('partial.zip','wb').close()
print('{"progress": 19}', flush=True)
time.sleep(40)
""", encoding="utf8")
        with patch.object(ui, "STALL_MS", 300):
            self.u.begin_download(self.release)
            self.wait_until(lambda: self.u.bar.value() == 19)
            self.assertEqual(self.u.watch.interval(), 300)
            self.check_idle()
            self.assertIn("没有进度", self.panel.update_status.text())

    def test_cancel_button_and_title_close(self):
        for stop in (self.u.cancel_button.click, self.u.dialog.close):
            self.u.begin_download(self.release)
            self.wait_until(lambda: self.u.job.state() == ui.QProcess.Running)
            stop()
            self.assertFalse(self.u.dialog.isVisible())
            self.check_idle()
            self.assertIn("已取消更新", self.panel.update_status.text())

    def test_shutdown_and_late_success_cannot_install(self):
        self.stub.write_text("""import time
print('{"ready":true}',flush=True)
time.sleep(40)
""", encoding="utf8")
        self.u.begin_download(self.release)
        self.wait_until(lambda: self.u.result.get("ready"))
        self.u.shutdown()
        self.check_idle()

    def test_prepared_while_busy_can_still_cancel(self):
        self.stub.write_text("""print('{"progress":null}')
print('{"ready":true}')
""", encoding="utf8")
        self.panel.running = True
        self.u.begin_download(self.release)
        self.wait_until(lambda: self.u.job is None)
        self.assertTrue(self.u.prompt_timer.isActive())
        self.assertIsNotNone(self.u.stage)
        self.u.cancel_button.click()
        self.panel.running = False
        self.u.offer()
        self.check_idle()

    def test_idle_foreground_handoff_once(self):
        self.stub.write_text("""print('{"progress":null}')
print('{"ready":true}')
""", encoding="utf8")
        with patch.object(self.panel, "isActiveWindow", return_value=True):
            self.u.begin_download(self.release)
            stage = self.u.stage
            self.wait_until(lambda: self.u.job is None)
            self.helper.assert_called_once_with(stage)
            self.closing.assert_called_once()
            self.assertIsNone(self.u.stage)
            stage.rmdir()

    def test_failed_worker_start_recovers(self):
        with patch.object(ui.sys, "executable", str(self.root / "missing.exe")):
            self.u.check()
            self.check_idle()
            self.assertIn("无法启动", self.panel.update_status.text())
