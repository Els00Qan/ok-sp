"""Settings corruption, read failure and atomic replacement safety tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import app
from screen import Capture
from tests.test_game_mute import FakeBackend


class ConfigSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        base=tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root=Path(base.name)
        self.audio_target=self.enterContext(patch('automation_ui.audio_target',return_value=None))

    def panel(self):
        with patch('app.CONFIG',self.root),patch('app.Worker.loop'), \
             patch('app.locate',return_value=0),patch('app.read_only',return_value=False), \
             patch.object(Capture,'preferred','WGC'):
            p=app.Panel()
            self.addCleanup(app.dispose_closed_panel,p)
            p.timer.stop()
            p.window_monitor.stop()
            return p

    def test_background_sprint_persists_and_is_always_free(self):
        p=self.panel()
        try:
            for name in ('background','hotel_start','hotel_route','hotel_claim'):
                p.buttons[name].setChecked(True)
            p.hotel_budget.setValue(180)
            def set_choice(name,value):
                box=p.hotel_choices[name]
                box.setCurrentIndex(box.findData(value))
            set_choice('hotel_mode','weekly')
            set_choice('hotel_runs',3)
            set_choice('hotel_free','claim')
            p.sync()
            self.assertTrue(p.hotel_choices['hotel_runs'].isEnabled())
            self.assertFalse(p.hotel_budget.isEnabled())
            self.assertEqual(p.suite.caps('hotel',True),{'energy':0})
            p.toggle_hotel()
            self.assertTrue(p.worker.cfg['background'])
            self.assertFalse(p.worker.cfg['hotel_claim'])
            self.assertEqual(p.worker.cfg['hotel_budget'],0)
            p.toggle_hotel()
        finally:p.close()
        p=self.panel()
        try:
            self.assertEqual([p.hotel_choices[k].currentData() for k in ('hotel_mode','hotel_runs','hotel_free')],
                             ['weekly',3,'claim'])
            p.hotel_choices['hotel_mode'].setCurrentIndex(0)
            p.sync()
            self.assertTrue(p.hotel_budget.isEnabled())
            self.assertEqual(p.hotel_budget.value(),180)
            self.assertFalse(p.hotel_choices['hotel_free'].isEnabled())
        finally:p.close()

    def test_rotation_is_saved_and_hotel_only_overrides_it_temporarily(self):
        p=self.panel()
        try:
            self.assertEqual(p.combat_mode.currentData(),'simple')
            p.combat_mode.setCurrentIndex(1)
            p.buttons['auto_combat'].setChecked(True)
            p.running=True
            p.sync()
            self.assertTrue(p.worker.cfg['assume_combat'])
            self.assertEqual(len(p.worker.cfg['team_rotation']['plans']),3)
            p.running=False
            p.sync()
            p.toggle_hotel()
            self.assertTrue(p.hotel_active)
            self.assertFalse(p.combat_mode.isEnabled())
            self.assertEqual(p.combat_mode.currentData(),'simple')
            self.assertFalse(p.worker.cfg['assume_combat'])
            self.assertNotIn('team_rotation',p.worker.cfg)
            saved=json.loads(p.cfgpath.read_text(encoding='utf8'))
            self.assertEqual(saved['combat_mode'],'rotation')
            self.assertFalse(saved['assume_combat'])
            p.toggle_hotel()
            self.assertTrue(p.combat_mode.isEnabled())
            self.assertEqual(p.combat_mode.currentData(),'rotation')
        finally:p.close()
        p=self.panel()
        try:
            self.assertEqual(p.combat_mode.currentData(),'rotation')
            self.assertFalse(p.buttons['assume_combat'].isChecked())
            p.combat_mode.setCurrentIndex(0)
            self.assertFalse(p.worker.cfg['assume_combat'])
        finally:p.close()

    def test_missing_mute_defaults_on_in_existing_settings_and_manager(self):
        path=self.root/'settings-standard.json'
        path.write_text('{"daily_spend":false}',encoding='utf8')
        with patch('app.sys.argv',['app.py','-t','1','-e','--headless']):
            p=self.panel()
            try:
                self.assertTrue(p.suite.audio.silent.isChecked())
                self.assertTrue(p.suite.audio._focus_timer.isActive())
                self.assertFalse(p.suite.audio.observe.isChecked())
                self.assertIs(json.loads(path.read_text(encoding='utf8'))['background_mute'],True)
            finally:p.close()

    def test_mute_persists_immediately_and_survives_other_saves_and_restart(self):
        path=self.root/'settings-standard.json'
        def settings():
            return json.loads(path.read_text(encoding='utf8'))
        p=self.panel()
        try:
            self.assertTrue(p.suite.audio.silent.isChecked())
            baseline=settings()
            with patch.object(p.worker,'configure') as configure:
                p.suite.audio.silent.setChecked(False)
                self.assertEqual(settings(),dict(baseline,background_mute=False))
                p.suite.audio.silent.setChecked(True)
                configure.assert_not_called()
            self.assertEqual(settings(),dict(baseline,background_mute=True))
            p.suite.audio.observe.setChecked(True)
            p.window_panel.guard.setChecked(not p.mouse_guard)
            self.assertIs(settings()['background_mute'],True)
        finally:p.close()

        backend=FakeBackend()
        game=backend.add(123,'game')
        self.audio_target.return_value=(8,123,1.)
        with patch('game_mute._CoreAudio',return_value=backend), \
             patch('automation_ui.win32process.GetWindowThreadProcessId',return_value=(1,456)), \
             patch('automation_ui.w') as windows:
            windows.IsIconic.return_value=False
            p=self.panel()
            try:
                audio=p.suite.audio
                self.assertTrue(audio.silent.isChecked())
                self.assertFalse(audio.observe.isChecked())
                self.assertNotEqual(p.mouse_guard,baseline['mouse_guard'])
                for foreground in (9,8,9):
                    windows.GetForegroundWindow.return_value=foreground
                    audio.tick(8)
                    self.assertEqual(game.muted,foreground!=8)
            finally:p.close()
            self.assertFalse(game.muted)
            self.assertIs(settings()['background_mute'],True)
        self.audio_target.return_value=None
        p=self.panel()
        try:
            p.suite.audio.silent.setChecked(False)
            self.assertIs(settings()['background_mute'],False)
        finally:p.close()
        p=self.panel()
        try:self.assertFalse(p.suite.audio.silent.isChecked())
        finally:p.close()

    def test_focus_changes_do_not_wait_for_capture_or_mute_other_windows(self):
        backend=FakeBackend()
        game=backend.add(123,'game')
        other=backend.add(456,'other')
        self.audio_target.return_value=(8,123,1.)
        with patch('game_mute._CoreAudio',return_value=backend),patch('automation_ui.w') as windows, \
             patch('automation_ui.win32process.GetWindowThreadProcessId',side_effect=lambda h:(1,123 if h==9 else 456)):
            windows.IsIconic.return_value=False
            windows.GetForegroundWindow.return_value=10
            p=self.panel()
            try:
                audio=p.suite.audio
                self.assertTrue(audio.silent.isChecked())
                self.assertTrue(game.muted and audio._focus_timer.isActive())
                windows.GetForegroundWindow.return_value=9
                audio._focus_timer.timeout.emit()
                self.assertFalse(game.muted)
                windows.IsIconic.return_value=True
                audio._focus_timer.timeout.emit()
                self.assertTrue(game.muted)
                p.child_mode=True
                audio._focus_timer.timeout.emit()
                self.assertFalse(game.muted)
                p.child_mode=False
                audio.tick(0)
                self.assertTrue(game.muted)
                self.audio_target.return_value=(8,456,2.)
                audio._focus_timer.timeout.emit()
                self.assertFalse(game.muted or other.muted)
                self.audio_target.return_value=(8,123,1.)
                audio.tick(0)
                self.assertTrue(game.muted)
                audio.silent.setChecked(False)
                self.assertFalse(game.muted or audio._focus_timer.isActive())
                self.assertTrue(all(key=='game' for key,_ in backend.set_calls))
            finally:p.close()

    def test_audio_device_return_rescans_next_tick_without_waiting_for_backoff(self):
        import ctypes
        from ctypes.wintypes import MSG
        from types import SimpleNamespace
        from game_mute import _NoOutput
        from panel_kit import FramelessWindow
        backend=FakeBackend()
        game=backend.add(123,'game')
        with patch('game_mute._CoreAudio',return_value=backend), \
                patch('game_mute.time',SimpleNamespace(monotonic=lambda:1.)), \
                patch.object(FramelessWindow,'nativeEvent',return_value=(False,0)):
            panel=self.panel()
            try:
                mute=panel.suite.audio.mute
                with patch.object(backend,'sessions',side_effect=_NoOutput):
                    mute.update(123,True)
                msg=MSG()
                msg.message=0x000F
                panel.nativeEvent(b'windows_generic_MSG',ctypes.addressof(msg))
                mute.update(123,True)
                self.assertFalse(game.muted)
                msg.message=0x0219
                panel.nativeEvent(b'windows_generic_MSG',ctypes.addressof(msg))
                self.assertFalse(game.muted)
                mute.update(123,True)
                self.assertTrue(game.muted)
                mute.update(123,False)
                self.assertFalse(game.muted)
            finally:
                panel.close()

    def test_mute_during_rotation_does_not_commit_temporary_plan(self):
        p=self.panel()
        try:
            baseline=json.loads(p.cfgpath.read_text(encoding='utf8'))
            p.suite.rotation_ui.original={}
            p.daily_spend.setChecked(not baseline['daily_spend'])
            p.suite.audio.silent.setChecked(False)
            self.assertEqual(json.loads(p.cfgpath.read_text(encoding='utf8')),
                             dict(baseline,background_mute=False))
        finally:
            p.suite.rotation_ui.original=None
            p.close()

    def test_manager_budget_opt_in_persists_and_reset_disables_it(self):
        path=self.root/'settings-standard.json'
        path.write_text('{"manager_daily_budget":"true","daily_spend":true}',encoding='utf8')
        p=self.panel()
        try:
            self.assertFalse(p.manager_daily_budget.isChecked())
            p.manager_daily_budget.setChecked(True)
            self.assertTrue(json.loads(path.read_text(encoding='utf8'))['manager_daily_budget'])
        finally:p.close()
        p=self.panel()
        try:
            self.assertTrue(p.manager_daily_budget.isChecked())
            p.tasks.reset['daily'].click()
            self.assertFalse(p.manager_daily_budget.isChecked())
            self.assertFalse(json.loads(path.read_text(encoding='utf8'))['manager_daily_budget'])
        finally:p.close()

    def test_mute_invalid_type_defaults_off(self):
        path=self.root/'settings-standard.json'
        path.write_text('{"background_mute":"false"}',encoding='utf8')
        p=self.panel()
        try:
            self.assertFalse(p.suite.audio.silent.isChecked())
            self.assertIs(json.loads(path.read_text(encoding='utf8'))['background_mute'],False)
        finally:p.close()

    def test_cafe_claim_toggle_persists_immediately_and_gates_quick_start(self):
        p=self.panel()
        try:
            p.cafe_reserve.setValue(23)
            p.cafe_claim.setChecked(True)
            saved=json.loads(p.cfgpath.read_text(encoding='utf8'))
            self.assertIs(saved.get('cafe_claim'),True)
        finally:p.close()
        p=self.panel()
        try:
            self.assertTrue(p.cafe_claim.isChecked())
            self.assertTrue(p.cafe_reserve.isEnabled())
            self.assertEqual(p.cafe_reserve.value(),23)
            with patch.object(p.coffee,'start') as start:
                p.tasks.quick['coffee'].click()
                start.assert_not_called()
            p.cafe_claim.setChecked(False)
            self.assertIs(json.loads(p.cfgpath.read_text(encoding='utf8'))['cafe_claim'],False)
        finally:p.close()
        p=self.panel()
        try:
            self.assertFalse(p.cafe_claim.isChecked() or p.cafe_reserve.isEnabled())
            self.assertEqual(p.cafe_reserve.value(),23)
        finally:p.close()

    def test_invalid_coffee_settings_never_default_to_unreserved_claims(self):
        path=self.root/'settings-standard.json'
        for v in ({'cafe_reserve':None},{'cafe_reserve':True},{'cafe_reserve':-1},
                  {'cafe_reserve':2**31},{'cafe_claim':1},{'cafe_mode':'unknown'}):
            data=dict(cafe_reserve=40,cafe_mode='peak',cafe_claim=True)
            data.update(v)
            path.write_text(json.dumps(data),encoding='utf8')
            p=self.panel()
            try:self.assertFalse(p.cafe_claim.isChecked(),v)
            finally:p.close()

    def test_task_preferences_survive_restart_without_vine_claim_or_exit(self):
        p=self.panel()
        expected=dict(cafe_mode='peak',cafe_reserve=350,cafe_claim=True,vine_mode='advance',vine_rounds=0,vine_retry=False)
        try:
            p.cafe_claim.setChecked(True)
            p.vine_claim.setChecked(True)
            p.daily_exit.setChecked(True)
            for key,value in expected.items():
                p.suite.plans.set_widgets({key:value},apply=True)
                stored=json.loads(p.cfgpath.read_text(encoding='utf8'))
                self.assertEqual(stored[key],value)
                self.assertFalse({'vine_claim','daily_exit'} & stored.keys())
        finally:p.close()
        p=self.panel()
        try:
            self.assertEqual(p.suite.plans.preferences(),expected)
            self.assertTrue(p.cafe_claim.isChecked())
            self.assertFalse(p.vine_claim.isChecked() or p.daily_exit.isChecked())
            p.tasks.reset['coffee'].click()
            p.tasks.reset['vine'].click()
            stored=json.loads(p.cfgpath.read_text(encoding='utf8'))
            self.assertEqual({key:stored[key] for key in expected},app.TASK_PREFERENCES)
        finally:p.close()

    def test_invalid_task_preferences_default_individually(self):
        path=self.root/'settings-standard.json'
        data=dict(cafe_mode='bad',cafe_reserve=-1,vine_mode='advance',vine_rounds=-1,vine_retry=1)
        path.write_text(json.dumps(data),encoding='utf8')
        p=self.panel()
        try:self.assertEqual(p.suite.plans.preferences(),dict(app.TASK_PREFERENCES,vine_mode='advance'))
        finally:p.close()

    def test_failed_mute_save_keeps_last_valid_settings_and_reports_error(self):
        p=self.panel()
        try:
            previous=p.cfgpath.read_bytes()
            with patch('app._atomic_write_text',side_effect=OSError('disk full')):
                p.suite.audio.silent.setChecked(False)
            self.assertIn('配置保存失败',p.config_warning)
            p.save_config()
            self.assertEqual(previous,p.cfgpath.read_bytes())
        finally:p.close()

    def test_checks_read_mute_without_controlling_audio_or_saving(self):
        path=self.root/'settings-standard.json'
        original=b'{"background_mute":true}'
        path.write_bytes(original)
        for flag in ('--check-config','--self-test'):
            with self.subTest(flag=flag),patch('app.sys.argv',['app.py',flag]), \
                 patch('automation_ui.Audio.tick') as tick:
                p=self.panel()
                try:
                    self.assertTrue(p.suite.audio.silent.isChecked())
                    p.suite.audio.silent.setChecked(False)
                    p.refresh_window()
                    tick.assert_not_called()
                finally:p.close()
                self.assertEqual(path.read_bytes(),original)

    def test_corrupt_json_is_backed_up_and_not_overwritten_before_confirm(self):
        path=self.root/'settings-standard.json'
        broken='{"daily_name": "实战锻炼", '
        path.write_text(broken,encoding='utf8')
        p=self.panel()
        try:
            backups=list(self.root.glob('settings-standard.corrupt-*.json'))
            self.assertEqual(len(backups),1)
            self.assertEqual(backups[0].read_text(encoding='utf8'),broken)
            self.assertIn('已备份',p.config_warning)
            self.assertTrue(p.config_write_blocked)
            self.assertEqual(path.read_text(encoding='utf8'),broken)
            p.config_write_blocked=False
            p.save_config()
            self.assertIsInstance(json.loads(path.read_text(encoding='utf8')),dict)
        finally:
            p.close()

    def test_unreadable_config_is_not_overwritten(self):
        path=self.root/'settings-standard.json'
        path.mkdir()
        p=self.panel()
        try:
            self.assertTrue(p.config_write_blocked)
            self.assertIn('读取失败',p.config_warning)
            self.assertTrue(path.is_dir())
        finally:
            p.close()

    def test_undecodable_config_is_backed_up(self):
        path=self.root/'settings-standard.json'
        raw=b'{"daily_name":"\xff\xfe"}'
        path.write_bytes(raw)
        p=self.panel()
        try:
            backup=list(self.root.glob('settings-standard.corrupt-*.json'))
            self.assertEqual(len(backup),1)
            self.assertEqual(backup[0].read_bytes(),raw)
            self.assertIn('无法解码',p.config_warning)
            self.assertTrue(p.config_write_blocked)
            self.assertEqual(path.read_bytes(),raw)
        finally:
            p.close()

    def test_atomic_write_keeps_previous_json_on_replace_failure(self):
        path=self.root/'settings.json'
        path.write_text('{"old": 1}',encoding='utf8')
        with patch('app.os.replace',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                app._atomic_write_text(path,'{"new": 2}')
        self.assertEqual(json.loads(path.read_text(encoding='utf8')),{'old':1})
        app._atomic_write_text(path,'{"new": 2}')
        self.assertEqual(json.loads(path.read_text(encoding='utf8')),{'new':2})


if __name__=='__main__':
    unittest.main()
