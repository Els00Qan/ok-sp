"""Status overlay task, transparency options and running-only lifecycle."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
import app
from overlay import DEFAULT_OPACITY, MAX_OPACITY, MIN_OPACITY, alpha_values
from screen import Capture


class OverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        base=tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root=Path(base.name)

    def panel(self):
        with patch('app.CONFIG',self.root),patch('app.Worker.loop'), \
             patch('app.locate',return_value=0),patch('app.read_only',return_value=False), \
             patch.object(Capture,'preferred','WGC'):
            p=app.Panel()
            p.timer.stop()
            p.window_monitor.stop()
            return p

    def test_alpha_keeps_background_transparent_and_text_optional(self):
        for opacity in (MIN_OPACITY, DEFAULT_OPACITY, MAX_OPACITY):
            bg, ink = alpha_values(opacity, False)
            self.assertLess(bg, 255)
            self.assertEqual(ink, 255)
            bg2, ink2 = alpha_values(opacity, True)
            self.assertEqual(bg2, bg)
            self.assertLessEqual(ink2, 255)
        self.assertLess(alpha_values(30, False)[0], alpha_values(100, False)[0])
        self.assertLess(alpha_values(30, True)[1], alpha_values(100, True)[1])

    def test_overlay_task_defaults_off_and_persists_settings(self):
        p=self.panel()
        try:
            self.assertIn('overlay',p.tasks.spec)
            self.assertEqual(p.tasks.spec['overlay'].group,'trigger')
            self.assertFalse(p.buttons['overlay'].isChecked())
            self.assertEqual(p.overlay_opacity.value(),DEFAULT_OPACITY)
            self.assertFalse(p.overlay_text_fade.isChecked())
            self.assertIsNotNone(p.overlay)
            self.assertFalse(p.overlay.enabled)
            self.assertFalse(p.overlay.body.isVisible())
            p.buttons['overlay'].setChecked(True)
            p.overlay_opacity.setValue(50)
            p.overlay_text_fade.setChecked(True)
            self.assertEqual(p.overlay.opacity,50)
            self.assertTrue(p.overlay.text_fade)
            saved=json.loads((self.root/'settings-standard.json').read_text(encoding='utf8'))
            self.assertTrue(saved['overlay'])
            self.assertEqual(saved['overlay_opacity'],50)
            self.assertTrue(saved['overlay_text_fade'])
            self.assertTrue(p.overlay.enabled)
            self.assertEqual(p.overlay.opacity,50)
            self.assertTrue(p.overlay.text_fade)
        finally:p.close()

        p=self.panel()
        try:
            self.assertTrue(p.buttons['overlay'].isChecked())
            self.assertEqual(p.overlay_opacity.value(),50)
            self.assertTrue(p.overlay_text_fade.isChecked())
            self.assertTrue(p.overlay.enabled)
            p.tasks.reset['overlay'].click()
            saved=json.loads((self.root/'settings-standard.json').read_text(encoding='utf8'))
            self.assertTrue(saved['overlay'])
            self.assertEqual(saved['overlay_opacity'],DEFAULT_OPACITY)
            self.assertFalse(saved['overlay_text_fade'])
        finally:p.close()

    def test_overlay_visible_only_while_running(self):
        p=self.panel()
        try:
            p.buttons['overlay'].setChecked(True)
            p.sync()
            self.assertFalse(p.overlay.body.isVisible())
            p.set_status('任务运行中')
            self.assertEqual(p.overlay.text,'任务运行中')
            with patch.object(p.overlay,'_game_visible',return_value=True):
                p.running=True
                p.refresh_power()
                self.assertTrue(p.overlay.body.isVisible())
                p.running=False
                p.refresh_power()
                self.assertFalse(p.overlay.body.isVisible())
            p.overlay.close()
            self.assertFalse(p.overlay.body.isVisible())
        finally:p.close()

    def test_position_clamps_and_persists_only_after_drag(self):
        p=self.panel()
        try:
            path=self.root/'settings-overlay.json'
            self.assertFalse(path.exists())
            area=QApplication.primaryScreen().availableGeometry()
            p.overlay.move_to(area.x()-500,area.y()-500)
            self.assertEqual(p.overlay.position,(area.x(),area.y()))
            p.overlay.move_to(area.x()+99999,area.y()+99999)
            self.assertEqual(p.overlay.position[0],area.x()+area.width()-p.overlay.body.width())
            self.assertFalse(path.exists())
            p.overlay.save_position()
            data=json.loads(path.read_text(encoding='utf8'))
            self.assertIn('screen',data)
            self.assertIn('left',data)
            self.assertIn('top',data)
        finally:p.close()

    def test_adjust_mode_white_and_resize_and_reset(self):
        p=self.panel()
        try:
            p.buttons['overlay'].setChecked(True)
            p.sync()
            p.set_status('任务运行中')
            p.overlay_adjust.click()
            self.assertTrue(p.overlay.adjusting)
            self.assertTrue(p.overlay.body.adjusting)
            self.assertEqual(p.overlay.body._bg, __import__('PySide6.QtGui', fromlist=['QColor']).QColor(255,255,255,255))
            self.assertEqual(p.overlay_adjust.text(),'保存')
            p.overlay.resize_to(100, 80, 600, 60)
            self.assertEqual(p.overlay.size,(600,60))
            self.assertEqual(p.overlay.body.size().__str__(), 'PySide6.QtCore.QSize(600, 60)')
            p.overlay_adjust.click()
            self.assertFalse(p.overlay.adjusting)
            self.assertEqual(p.overlay_adjust.text(),'调整位置和大小')
            data=json.loads((self.root/'settings-overlay.json').read_text(encoding='utf8'))
            self.assertEqual((data['width'],data['height']),(600,60))
            p.overlay_reset.click()
            self.assertEqual(p.overlay.size,(420,34))
            data=json.loads((self.root/'settings-overlay.json').read_text(encoding='utf8'))
            self.assertEqual((data['width'],data['height']),(420,34))
        finally:p.close()

    def test_overlay_only_shown_when_game_active_or_exposed(self):
        p=self.panel()
        try:
            p.buttons['overlay'].setChecked(True)
            p.sync()
            p.set_status('任务运行中')
            p.running=True
            p.refresh_power()
            p.overlay.tick(0)
            self.assertFalse(p.overlay.body.isVisible())
            p.overlay.tick(12345)
            self.assertFalse(p.overlay.body.isVisible())
            # Adjust mode always shows the white editing box
            p.overlay.start_adjust()
            self.assertTrue(p.overlay.body.isVisible())
        finally:p.close()

    def test_adjust_mode_receives_clicks_and_is_visible_when_game_background(self):
        import win32con, win32gui
        p=self.panel()
        try:
            p.buttons['overlay'].setChecked(True)
            p.sync()
            p.set_status('后台运行 · WGC · 等待探索界面')
            p.running=True
            p.refresh_power()
            p.overlay.tick(0)
            body=p.overlay.body
            hwnd=int(body.winId())
            p.overlay.start_adjust()
            # Adjust mode must be visible even with the game in the background
            self.assertTrue(body.isVisible())
            ex=win32gui.GetWindowLong(hwnd,win32con.GWL_EXSTYLE)
            self.assertFalse(bool(ex & win32con.WS_EX_TRANSPARENT),
                             'adjust mode must accept clicks, not be click-through')
            # Hit-test: center moves, edges/corners resize
            self.assertEqual(body._hit(body.width()//2,body.height()//2),win32con.HTCAPTION)
            self.assertEqual(body._hit(1,1),win32con.HTTOPLEFT)
            self.assertEqual(body._hit(body.width()-2,body.height()-2),win32con.HTBOTTOMRIGHT)
            self.assertEqual(body._hit(1,body.height()//2),win32con.HTLEFT)
            self.assertEqual(body._hit(body.width()//2,1),win32con.HTTOP)
            p.overlay.save_adjust()
            ex=win32gui.GetWindowLong(hwnd,win32con.GWL_EXSTYLE)
            self.assertTrue(bool(ex & win32con.WS_EX_TRANSPARENT),
                            'normal mode must go back to click-through')
        finally:p.close()

    def test_overlay_binds_to_game_window_owner(self):
        import win32con, win32gui
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget
        p=self.panel()
        try:
            game=QWidget(None,Qt.FramelessWindowHint)
            game.resize(900,600)
            game.show()
            self.qt.processEvents()
            game_hwnd=int(game.winId())
            self.assertTrue(win32gui.IsWindowVisible(game_hwnd))
            p.buttons['overlay'].setChecked(True)
            p.sync()
            p.set_status('任务运行中')
            p.running=True
            p.refresh_power()
            p.overlay.tick(game_hwnd)
            hwnd=int(p.overlay.body.winId())
            self.assertTrue(p.overlay.body.isVisible())
            owner=int(win32gui.GetWindow(hwnd,win32con.GW_OWNER) or 0)
            self.assertEqual(owner,game_hwnd)
            # Normal mode must not be topmost; the owner link keeps it above the game.
            ex=win32gui.GetWindowLong(hwnd,win32con.GWL_EXSTYLE)
            self.assertFalse(bool(ex & win32con.WS_EX_TOPMOST))
            p.overlay.close()
            # Window is destroyed by close(); the owner link must not leak.
            self.assertFalse(win32gui.IsWindow(hwnd))
            game.close()
        finally:p.close()

    def test_validation_modes_do_not_create_overlay_windows(self):

        for flag in ('--check-config','--self-test'):
            with self.subTest(flag=flag),patch('app.sys.argv',['app.py',flag]):
                p=self.panel()
                try:
                    self.assertIsNone(p.overlay)
                finally:p.close()


if __name__=='__main__':
    unittest.main()
