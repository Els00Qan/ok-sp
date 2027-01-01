"""QA81-S #65: offline regression checks for window resizing and multi-monitor placement."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, QRect, QSize, Signal
from PySide6.QtWidgets import QApplication

import frosted_backdrop as frost
import panel_kit
import window_placement as wp
from window_placement import WindowPlacement


class FakeScreen(QObject):
    availableGeometryChanged=Signal(QRect)

    def __init__(self, name, rect):
        super().__init__()
        self._name = name
        self._rect = QRect(rect)


    def name(self):
        return self._name

    def availableGeometry(self):
        return QRect(self._rect)


class FakeHandle(QObject):
    screenChanged=Signal(object)
    def __init__(self):
        super().__init__()


class FakeGuiApplication:
    def __init__(self, screens, primary, screen_at=None):
        self._screens = list(screens)
        self._primary = primary
        self._screen_at = screen_at or (lambda point: None)

    def screens(self):
        return list(self._screens)

    def primaryScreen(self):
        return self._primary

    def screenAt(self, point):
        return self._screen_at(point)


class FakePanel(QObject):
    """Minimal panel surface for WindowPlacement without a native window."""

    def __init__(self, screen, cfgpath):
        super().__init__()
        self.cfgpath = cfgpath
        self.collapsed = False
        self._screen = screen
        self._geometry = QRect()
        self._minimum = QSize()
        self.screen_calls = []
        self.window_state = None
        self.fit_calls = 0
        self.handle = FakeHandle()

    def screen(self):
        return self._screen

    def setScreen(self, screen):
        # Keep _screen unchanged: QWidget may retain the old screen until show.
        self.screen_calls.append(screen)

    def setGeometry(self, rect):
        self._geometry = QRect(rect)

    def geometry(self):
        return QRect(self._geometry)

    def normalGeometry(self):
        return QRect(self._geometry)

    def setMinimumSize(self, size):
        self._minimum = QSize(size)

    def minimumSize(self):
        return QSize(self._minimum)

    def setWindowState(self, state):
        self.window_state = state

    def windowHandle(self):
        return self.handle

    def fit_sidebar(self):
        self.fit_calls += 1

    def isMaximized(self):
        return False

    def isMinimized(self):
        return False

    def isFullScreen(self):
        return False


class WindowPlacementResizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_restore_applies_target_monitor_minimum_before_geometry(self):
        with TemporaryDirectory() as folder:
            primary = FakeScreen('primary', QRect(0, 0, 1920, 1040))
            secondary = FakeScreen('secondary', QRect(-853, 12, 853, 432))
            gui = FakeGuiApplication([primary, secondary], primary,
                                     screen_at=lambda point: secondary)
            panel = FakePanel(primary, Path(folder) / 'settings-standard.json')
            path = panel.cfgpath.with_name('settings-window.json')
            path.write_text(json.dumps(dict(
                screen='secondary', left=0, top=0, width=853, height=432,
                maximized=False, collapsed=False)), encoding='utf8')
            with patch.object(wp, 'QGuiApplication', gui):
                WindowPlacement(panel)
            self.assertEqual(panel.screen_calls, [secondary])
            self.assertEqual(panel.minimumSize(), QSize(853, 432))
            self.assertEqual(panel.geometry(), QRect(-853, 12, 853, 432))

    def test_save_fits_against_monitor_at_window_center(self):
        with TemporaryDirectory() as folder:
            primary = FakeScreen('primary', QRect(0, 0, 1280, 680))
            secondary = FakeScreen('secondary', QRect(-1920, 0, 1920, 1040))
            gui = FakeGuiApplication(
                [primary, secondary], primary,
                screen_at=lambda point: secondary if secondary.availableGeometry().contains(point) else primary)
            panel = FakePanel(primary, Path(folder) / 'settings-standard.json')
            with patch.object(wp, 'QGuiApplication', gui):
                manager = WindowPlacement(panel)
                panel.setGeometry(QRect(-1820, 100, 1220, 800))
                manager.shown = True
                manager.fit_pending = True
                manager.save()
            data = json.loads(panel.cfgpath.with_name('settings-window.json').read_text(encoding='utf8'))
            self.assertEqual(data, dict(
                screen='secondary', left=100, top=100, width=1220, height=800,
                maximized=False, collapsed=False))
            self.assertFalse(manager.fit_pending)

    def test_watch_screen_moves_minimum_and_disconnects_old_monitor(self):
        with TemporaryDirectory() as folder:
            primary = FakeScreen('primary', QRect(0, 0, 1920, 1040))
            gui = FakeGuiApplication([primary], primary,
                                     screen_at=lambda point: primary)
            panel = FakePanel(primary, Path(folder) / 'settings-standard.json')
            with patch.object(wp, 'QGuiApplication', gui):
                manager = WindowPlacement(panel)
                secondary = FakeScreen('secondary', QRect(0, 0, 1280, 680))
                tertiary = FakeScreen('tertiary', QRect(0, 0, 800, 500))
                manager.watch_screen(secondary)
                self.assertEqual(panel.minimumSize(), QSize(900, 620))
                secondary.availableGeometryChanged.emit(QRect(0,0,750,400))
                self.assertEqual(panel.minimumSize(),QSize(750,400))
                manager.watch_screen(tertiary)
                secondary.availableGeometryChanged.emit(QRect(0,0,600,380))
                self.assertEqual(panel.minimumSize(), QSize(800, 500))


class WindowChromeTests(unittest.TestCase):
    def test_caption_sync_preserves_resize_bits_and_restores_caption(self):
        import win32con as wc
        controls = (wc.WS_SYSMENU | wc.WS_MINIMIZEBOX | wc.WS_MAXIMIZEBOX
                    | wc.WS_THICKFRAME)
        window = SimpleNamespace()
        with patch('win32gui.GetWindowLong', side_effect=(
                controls | wc.WS_CAPTION, controls)) as read, \
                patch('win32gui.SetWindowLong') as write, \
                patch('win32gui.SetWindowPos') as move:
            frost._sync_caption(window, 123, True)
            self.assertEqual(write.call_args.args, (123, wc.GWL_STYLE, controls))
            self.assertTrue(move.call_args.args[-1] & wc.SWP_FRAMECHANGED)
            frost._sync_caption(window, 123, False)
            write.assert_called_with(123, wc.GWL_STYLE, controls | wc.WS_CAPTION)
            self.assertEqual(read.call_count, 2)

    def test_page_stack_does_not_propagate_height_for_width_drag_limit(self):
        app = QApplication.instance() or QApplication([])
        stack = panel_kit._PageStack()
        self.addCleanup(stack.deleteLater)
        self.assertFalse(stack.hasHeightForWidth())
        self.assertEqual(stack.heightForWidth(640), -1)


if __name__ == '__main__':
    unittest.main()
