"""Offline startup paths. Never launch a game, installer or network request."""
import threading
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from package_launcher import PackageLauncher, needs_launcher
from task_plan import command


class PackageStartup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def launcher(self):
        w=PackageLauncher()
        self.addCleanup(w.close)
        return w

    def test_only_interactive_packages(self):
        with patch('package_launcher.uses_launcher',return_value=False) as managed, \
             patch('pyappify.is_package_install',return_value=True) as package:
            self.assertTrue(needs_launcher(True,None,'',[]))
            self.assertFalse(needs_launcher(False,None,'',[]))
            for args in (['--test'],['--self-test']):
                self.assertFalse(needs_launcher(True,None,'',args))
            for task in range(1,6):
                args=['-t',str(task),'-e','--headless']
                self.assertFalse(needs_launcher(True,command(args),'',args))
            self.assertFalse(needs_launcher(True,None,'timer',[]))
            managed.return_value=True
            self.assertFalse(needs_launcher(True,None,'',[]))
            managed.return_value=False
            package.return_value=False
            self.assertFalse(needs_launcher(True,None,'',[]))

    def test_close_does_not_launch(self):
        w=self.launcher()
        QTimer.singleShot(0,w.close)
        self.assertFalse(w.choose_start())
        self.assertTrue(w.updates.closing)

    def test_launch_cancels_check_and_respects_close_preference(self):
        for close in (True,False):
            w=self.launcher()
            cancel=w.updates.check_job=threading.Event()
            QTimer.singleShot(0,w.start.click)
            self.assertTrue(w.choose_start())
            self.assertTrue(cancel.is_set())
            panel=Mock()
            panel.close_launcher_after_start.isChecked.return_value=close
            panel.isMinimized.return_value=False
            w.attached(panel)
            self.assertEqual(w.isVisible(),not close)
            if not close:
                self.assertFalse(w.update_button.isEnabled())
                w.start.click()
                panel.show.assert_called_once()
                w.close()
                panel.close.assert_not_called()

    def test_update_before_start(self):
        w=self.launcher()
        with patch.object(w.updates,'manage_versions') as settings:
            w.settings.click()
            settings.assert_called_once()
        w.updates.available={'v9.9.9':dict(version='v9.9.9',update_note=['新版本'])}
        w.refresh_versions(w.updates.available,'v9.9.9')
        self.assertTrue(w.install.isEnabled())
        self.assertIn('新版本',w.notes.toPlainText())
        w.updates.job=threading.Event()
        w.start.click()
        self.assertFalse(w.updates.closing)
        w.updates.cancel()
        self.assertTrue(w.install.isEnabled())
