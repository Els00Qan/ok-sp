"""Offscreen checks for the glass material, including its classic fallback."""
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QAbstractAnimation, QPoint, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

import frosted_backdrop as frost
import liquid_glass as glass
from panel_kit import Button, surface, toggle


class MaterialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = root = QWidget()
        self.addCleanup(root.close)
        root.setAttribute(Qt.WA_DontShowOnScreen)
        root.resize(540, 250)
        root._glass = glass.Scene(True)
        self.strip = strip = surface('segmented')
        strip.setParent(root)
        strip.setGeometry(22, 10, 390, 44)

    def test_native_wash_replaces_pixels_and_gradient_fallback_is_opaque(self):
        for dark in (True, False):
            img = QImage(222, 127, QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.white)
            scene = glass.Scene(dark, frosted=True)
            with QPainter(img) as painter:
                scene.paint_background(painter, img.rect())
            first = img.copy()
            self.assertTrue(0 < first.pixelColor(110, 64).alpha() < 255)
            with QPainter(img) as painter:
                for _ in range(5):
                    scene.paint_background(painter, img.rect())
            self.assertEqual(first, img)
            scene.frosted = False
            with QPainter(img) as painter:
                scene.paint_background(painter, img.rect())
            self.assertEqual(img.pixelColor(110, 64).alpha(), 255)

    def test_acrylic_fallback_and_cleanup(self):
        window = Mock()
        window.isVisible.return_value = True
        window.testAttribute.return_value = False
        window.winId.return_value = 123
        with patch.object(frost, '_available', return_value=False) as supported, \
                patch.object(frost, '_apply') as apply, patch.object(frost, '_sync_caption') as caption:
            self.assertFalse(frost.configure(window, True, True, False))
            apply.assert_not_called()
            window.winId.assert_not_called()
            supported.return_value = True
            window.testAttribute.return_value = True
            self.assertFalse(frost.configure(window, True, True, False))
            apply.assert_not_called()
            window.testAttribute.return_value = False
            apply.return_value = True
            self.assertTrue(frost.configure(window, True, False, False))
            apply.assert_called_once_with(window.windowEffect, 123, False)
            caption.assert_called_once_with(window, 123, True)
            self.assertFalse(frost.configure(window, False, False, True))
            caption.assert_called_with(window, 123, False)
            window.windowEffect.removeBackgroundEffect.assert_called_once_with(123)
            window.windowEffect.disableBlurBehindWindow.assert_called_once_with(123)
            window.windowEffect.addShadowEffect.assert_called_once_with(123)
            apply.side_effect = OSError('No composition')
            self.assertFalse(frost.configure(window, True, False, False))
            self.assertEqual(window.windowEffect.removeBackgroundEffect.call_count, 2)

    def test_acrylic_keeps_resize_commands_and_restores_only_our_caption(self):
        import win32con as wc
        from types import SimpleNamespace
        window = SimpleNamespace()
        controls = wc.WS_SYSMENU | wc.WS_MINIMIZEBOX | wc.WS_MAXIMIZEBOX | wc.WS_THICKFRAME
        with patch('win32gui.GetWindowLong', side_effect=(
                controls | wc.WS_CAPTION, controls, controls | wc.WS_MAXIMIZE)) as read, \
                patch('win32gui.SetWindowLong') as write, patch('win32gui.SetWindowPos') as move:
            frost._sync_caption(window, 123, True)
            write.assert_called_once_with(123, wc.GWL_STYLE, controls)
            self.assertTrue(move.call_args.args[-1] & wc.SWP_NOACTIVATE)
            frost._sync_caption(window, 123, True)
            frost._sync_caption(window, 456, False)
            self.assertEqual(write.call_count, 1)
            frost._sync_caption(window, 123, False)
            write.assert_called_with(123, wc.GWL_STYLE, controls | wc.WS_CAPTION | wc.WS_MAXIMIZE)
            self.assertEqual(read.call_count, 3)

    def test_backdrop_is_lazy_and_repeated_draws_reuse_the_refracted_tile(self):
        root, bar = self.root, self.strip
        self.assertIsNone(root._glass._image)
        with patch.object(glass.cv2, 'remap', wraps=glass.cv2.remap) as sample:
            first = bar.grab().toImage()
            self.assertFalse(first.isNull())
            self.assertEqual(sample.call_count, 1)
            bar.grab()
            self.assertEqual(sample.call_count, 1)
            bar.move(122, 80)
            moved = bar.grab().toImage()
            self.assertNotEqual(first, moved)
            root.resize(750, 312)
            bar.grab()
            self.assertEqual(sample.call_count, 3)
            root._glass = glass.Scene(False)
            self.assertNotEqual(moved, bar.grab().toImage())
            self.assertEqual(sample.call_count, 4)

    def test_material_cache_size_is_bounded_on_wide_displays(self):
        self.strip.resize(5120, 52)
        tile = glass._tile(self.strip, self.root._glass, 23)
        self.assertLessEqual(tile.width(), 1100)
        self.assertGreater(tile.height(), 0)

    def test_quick_reselection_continues_from_current_position_and_can_stop(self):
        bar = self.strip
        buttons = []
        for i in range(3):
            b = Button('filter', str(i), tr=False)
            b.setParent(bar)
            b.setGeometry(5 + i * 115, 4, 104, 34)
            b.clicked.connect(lambda checked=False, button=b: bar.follow(button))
            buttons.append(b)
        bar.follow(buttons[0])
        self.root.show()
        self.qt.processEvents()
        QTest.mouseClick(buttons[1], Qt.LeftButton)
        slide = bar._slide
        self.assertEqual(slide.state(), QAbstractAnimation.Running)
        slide.setCurrentTime(slide.duration() // 2)
        current = slide.currentValue()
        buttons[2].click()
        self.assertEqual(slide.startValue(), current)
        self.assertIs(bar._current, buttons[2])
        self.root._glass = None
        bar.clear_material()
        buttons[0].click()
        bar.grab()
        self.assertIsNone(bar._lens)
        self.assertEqual(slide.state(), QAbstractAnimation.Stopped)
        self.assertIs(bar._current, buttons[0])

    def test_switch_and_keyboard_button_keep_native_events_in_both_styles(self):
        sw = toggle(False, '液态玻璃')
        sw.setParent(self.root)
        sw.move(20, 100)
        changes = []
        sw.checkedChanged.connect(changes.append)
        clicks = []
        b = Button('secondary', 'OK', slot=lambda: clicks.append(True), tr=False)
        b.setParent(self.root)
        b.move(50, 150)
        self.root.show()
        for scene in (self.root._glass, None):
            self.root._glass = scene
            self.qt.processEvents()
            sw.grab()
            QTest.mouseClick(sw.indicator, Qt.LeftButton, pos=QPoint(11, 10))
            QTest.keyClick(b, Qt.Key_Space)
        self.assertEqual(changes, [True, False])
        self.assertEqual(len(clicks), 2)

    def _switch(self):
        sw = toggle(False, '液态玻璃')
        sw.setParent(self.root)
        sw.move(20, 100)
        changes = []
        sw.checkedChanged.connect(changes.append)
        self.root.show()
        self.qt.processEvents()
        indicator = sw.indicator
        return indicator, indicator.findChild(glass.SwitchLens), changes

    def test_drag_changes_appearance_without_committing_until_release(self):
        button, lens, changes = self._switch()
        rest = button.grab().toImage()
        QTest.mousePress(button, Qt.LeftButton, pos=QPoint(11, 11))
        animation = lens._animation
        animation.setCurrentTime(animation.duration())
        self.assertNotEqual(button.grab().toImage(), rest)
        QTest.mouseMove(button, QPoint(21, 11))
        self.assertAlmostEqual(lens._position, .5, places=2)
        self.assertFalse(button.isChecked())
        self.assertEqual(changes, [])
        QTest.mouseRelease(button, Qt.LeftButton, pos=QPoint(32, 11))
        self.assertEqual(changes, [True])
        animation.setCurrentTime(animation.duration())
        self.assertEqual(lens._position, 1.)
        self.assertEqual(lens._lift, 0.)
        self.assertEqual(animation.state(), QAbstractAnimation.Stopped)

    def test_cancel_drag_back_and_release_outside_do_not_toggle(self):
        button, lens, changes = self._switch()
        for point in (QPoint(11, 11), QPoint(32, -6), QPoint(65, 11)):
            QTest.mousePress(button, Qt.LeftButton, pos=QPoint(11, 11))
            QTest.mouseMove(button, QPoint(31, 11))
            QTest.mouseRelease(button, Qt.LeftButton, pos=point)
            self.assertFalse(button.isDown())
        QTest.mousePress(button, Qt.LeftButton, pos=QPoint(11, 11))
        QTest.keyClick(button, Qt.Key_Escape)
        QTest.mouseRelease(button, Qt.LeftButton, pos=QPoint(32, 11))
        QTest.mouseClick(button, Qt.RightButton)
        self.assertEqual(changes, [])
        self.assertFalse(button.isChecked())

    def test_fast_reversal_starts_from_in_flight_position(self):
        button, lens, changes = self._switch()
        QTest.mouseClick(button, Qt.LeftButton)
        animation = lens._animation
        animation.setCurrentTime(42)
        old = lens._position
        self.assertGreater(old, 0.)
        self.assertLess(old, 1.)
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertAlmostEqual(old, lens._position)
        animation.setCurrentTime(animation.duration())
        self.assertEqual(lens._position, 0.)
        self.assertEqual(changes, [True, False])
        QTest.keyClick(button, Qt.Key_Space)
        self.assertEqual(changes, [True, False, True])

    def test_state_change_or_disabling_during_gesture_cancels_pending_input(self):
        button, lens, changes = self._switch()
        QTest.mousePress(button, Qt.LeftButton, pos=QPoint(31, 11))
        button.setChecked(True)
        QTest.mouseRelease(button, Qt.LeftButton, pos=QPoint(31, 11))
        self.assertTrue(button.isChecked())
        QTest.mousePress(button, Qt.LeftButton)
        button.setEnabled(False)
        QTest.mouseRelease(button, Qt.LeftButton)
        button.setEnabled(True)
        self.assertFalse(button.isDown())
        self.assertIsNone(lens._press)
        self.assertEqual(changes, [True])

    def test_esc_after_editing_and_non_left_clicks_are_safe_in_both_styles(self):
        button, lens, changes = self._switch()
        editor = QLineEdit(self.root)
        editor.show()
        for scene in (self.root._glass, None):
            self.root._glass = scene
            editor.setFocus()
            QTest.mousePress(button, Qt.LeftButton, pos=QPoint(11, 11))
            self.assertIs(self.root.focusWidget(), button)
            QTest.mouseMove(button, QPoint(32, 11))
            QTest.keyClick(self.root.focusWidget(), Qt.Key_Escape)
            QTest.mouseRelease(button, Qt.LeftButton, pos=QPoint(32, 11))
            QTest.mouseClick(button, Qt.RightButton)
            QTest.mouseClick(button.parentWidget(), Qt.MiddleButton, pos=QPoint(1, 8))
            self.assertEqual(changes, [])
            self.assertIsNone(lens._press)
            self.assertFalse(button.isDown())

    def test_focus_callback_can_cancel_a_press_before_it_is_armed(self):
        button, lens, changes = self._switch()
        # Simulate a synchronous editingFinished handler on the old focus widget.
        with patch.object(button, 'setFocus', side_effect=lambda reason: button.parentWidget().hide()):
            QTest.mousePress(button, Qt.LeftButton, pos=QPoint(11, 11))
        self.assertFalse(button.isVisible())
        self.assertIsNone(lens._press)
        self.assertFalse(button.isDown())
        button.parentWidget().show()
        QTest.mouseRelease(button, Qt.LeftButton, pos=QPoint(32, 11))
        self.assertEqual(changes, [])
