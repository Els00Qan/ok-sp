"""Offline checks for the launcher, settings, game prompt and exit boundaries."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
import app
import daily
from entry import Cue
from screen import Capture
import update_ui as ui


class ManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        base=tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root=Path(base.name)

    def test_native_version_controls(self):
        with (patch('app.CONFIG',self.root),patch('app.Worker.loop'),
              patch('app.locate',return_value=0),patch('app.read_only',return_value=False),
              patch.object(ui.pyappify,'open_updater') as updater,
              patch.object(ui.pyappify,'show_pyappify',return_value=123) as launcher,
              patch.object(ui.pyappify,'can_show_updater',return_value=True),
              patch.object(ui.pyappify,'is_package_install',return_value=True)):
            for managed in (False,True):
                with self.subTest(managed=managed),patch('pyappify.updates.uses_launcher',return_value=managed):
                    p=app.Panel()
                    try:
                        p.updates.job=object()
                        p.manage_version.click()
                        updater.assert_not_called()
                        launcher.assert_not_called()
                        p.updates.job=None
                        p.manage_version.click()
                        (launcher if managed else updater).assert_called_once_with()
                        (updater if managed else launcher).assert_not_called()
                    finally:
                        p.updates.job=None
                        p.close()
                        launcher.reset_mock()
                        updater.reset_mock()

    def test_preferences_and_tasks(self):
        with (patch('app.CONFIG',self.root),patch('app.Worker.loop'),
              patch('app.locate',return_value=0),patch('app.read_only',return_value=False),
              patch.object(Capture,'preferred','WGC')):
            p=app.Panel()
            try:
                p.timer.stop()
                p.window_monitor.stop()
                p.setAttribute(Qt.WA_DontShowOnScreen)
                p.show()
                p.switchTo(p.pages['settings'])
                self.qt.processEvents()
                self.assertTrue(p.monthly_prompt.isChecked())
                self.assertFalse(p.daily_exit.isChecked())
                p.theme_selector.group.button(1).click()
                p.auto_update.setChecked(False)

                p.monthly_prompt.setChecked(False)
                p.vine_restore.setChecked(False)
                self.assertFalse(p.vine_cursor.isChecked())
                p.vine_cursor.setChecked(True)
                self.assertTrue(p.vine_restore.isChecked())
                p.vine_cursor.setChecked(False)
                p.window_panel.refresh()
                p.window_panel.capture['WGC HDR'].click()
                self.assertEqual(Capture.preferred,'WGC HDR')
                self.assertEqual(p.method.text(),'WGC_HDR')
                p.window_panel.interact[False].click()
                self.assertFalse(p.buttons['background'].isChecked())
                p.daily_exit.setChecked(True)
                cfg=json.loads(p.cfgpath.read_text(encoding='utf-8'))
                self.assertEqual(cfg['theme'],'light')
                self.assertFalse(cfg['vine_restore'] or cfg['monthly_prompt'] or cfg['check_updates'])
                self.assertNotIn('skip_manager',cfg)
                self.assertNotIn('daily_exit',cfg)
                with patch.object(p.daily,'begin') as begin:
                    p.start_daily()
                    plan=begin.call_args.args[0]
                    self.assertFalse(plan.monthly_prompt or p.monthly_prompt.isEnabled())
                    self.assertTrue(plan.exit_after)
                    p.entry_done('模拟结束')
                    self.assertFalse(p.daily_exit.isChecked())
                    self.assertTrue(p.monthly_prompt.isEnabled())
                self.assertFalse(p.running or p.entering or p.brewing)
            finally:
                p.close()

    def test_login_prompt(self):
        flow=daily.Daily()
        with patch('daily.Entry.detect',return_value=Cue('reward',(100,200))) as detect:
            self.assertEqual(flow.detect(None,True,None).kind,'reward')
            flow.plan=app.DailyPlan(monthly_prompt=False)
            self.assertEqual(flow.detect(None,True,None).kind,'manual_reward')
            detect.return_value=Cue('auth')
            self.assertEqual(flow.detect(None,True,None).kind,'auth')

    def test_exit_once_only_when_safe(self):
        flow=daily.Daily()
        flow.stop=Mock()
        flow.stop.wait.return_value=False
        with (patch('daily.w') as windows,patch('daily.owner',return_value=7),
              patch('daily.down',return_value=False) as down,patch('daily.is_game',return_value=True),
              patch('daily.read_only',return_value=False)):
            flow.finish(20,7,'结束')
            flow.plan=app.DailyPlan(exit_after=True)
            flow.finish(20,8,'结束')
            down.return_value=True
            flow.finish(20,7,'结束')
            windows.PostMessage.assert_not_called()
            self.assertFalse(flow.close_assistant)
            down.return_value=False
            windows.IsWindow.return_value=False
            flow.finish(20,7,'结束')
            windows.PostMessage.assert_called_once_with(20,0x0010,0,0)
            self.assertTrue(flow.close_assistant)
