"""Offscreen checks of the overlay's own transparent Qt surface."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

import i18n
from liquid_glass import Scene
from task_overlay import DEFAULT_OPACITY, MAX_LOG_LINES, MIN_WIDTH, OverlayManager


def pixel(image, x, y):
    scale = image.devicePixelRatio()
    return image.pixelColor(round(x * scale), round(y * scale))


def contrast(ink, surface, opacity, backdrop):
    # Composite each layer against a solid desktop opposite the chosen theme.
    def luminance(color):
        def linear(channel):
            value = backdrop + (channel - backdrop) * color.alphaF() * opacity
            return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
        return sum(weight * linear(channel) for weight, channel in
                   zip((.2126, .7152, .0722), color.getRgbF()[:3]))
    lo, hi = sorted((luminance(ink), luminance(surface)))
    return (hi + .05) / (lo + .05)


class OverlayGlassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        if QApplication.platformName() != 'offscreen':
            self.skipTest('Overlay tests require offscreen Qt')
        self.addCleanup(i18n.set_language, i18n.get_language())
        self.panel = SimpleNamespace(_glass=None, isActiveWindow=lambda: True, save_config=Mock())
        self.manager = OverlayManager(self.panel, dict(overlay_width=MIN_WIDTH))
        self.addCleanup(self.manager.shutdown)

    def render(self, scene):
        self.panel._glass = scene
        self.manager.recolor()
        self.qt.processEvents()
        return self.manager.widget.grab().toImage()

    def test_classic_round_trip_and_glass_without_native_effects_or_sampling(self):
        self.manager.set_enabled(True)
        widget = self.manager.widget
        classic = self.render(None)
        with patch('frosted_backdrop.configure') as native, patch.object(Scene, 'image') as sample:
            for dark in (True, False):
                image = self.render(Scene(dark, frosted=True))
                self.assertIs(self.manager.widget, widget)
                self.assertEqual(image.size(), classic.size())
                self.assertEqual(pixel(image, 0, 0).alpha(), 0)
                self.assertEqual(pixel(image, 3, 3).alpha(), 0)
                # The thin rim can land between physical pixels at 150% scaling.
                edge = max(pixel(image, 22, y).lightness() for y in (0., .5, 1.))
                left, middle = pixel(image, 22, 7), pixel(image, widget.width() // 2, 7)
                self.assertNotEqual(left, middle)
                self.assertGreater(edge, left.lightness())
                self.assertEqual(middle.lightness() < 128, dark)
            self.assertEqual(self.render(None), classic)
            native.assert_not_called()
            sample.assert_not_called()

    def test_default_contrast_and_both_opacity_modes(self):
        self.manager.set_enabled(True)
        widget = self.manager.widget
        for dark in (True, False):
            scene = Scene(dark)
            for fade in (True, False):
                for percent in (20, DEFAULT_OPACITY, 100):
                    with self.subTest(dark=dark, fade=fade, opacity=percent):
                        self.manager.set_text_fade(fade)
                        self.manager.set_opacity(percent)
                        image = self.render(scene)
                        self.assertAlmostEqual(widget.windowOpacity(), percent / 100 if fade else 1., delta=.01)
                        for x in (20, widget.width() // 2, widget.width() - 20):
                            surface = pixel(image, x, 7)
                            self.assertAlmostEqual(surface.alpha(), 232 if fade else 232 * percent / 100, delta=2)
                            if percent != DEFAULT_OPACITY:
                                continue
                            for label in (widget.title_label, widget.status_label, widget.goal_label, widget.log_label):
                                ink = label.palette().windowText().color()
                                self.assertGreaterEqual(contrast(ink, surface, widget.windowOpacity(), int(dark)), 4.5)

    def test_recolor_stays_lazy_and_preserves_drag_and_visibility(self):
        self.panel._glass = Scene(False)
        self.manager.recolor()
        self.assertIsNone(self.manager.widget)
        self.panel.save_config.assert_not_called()
        self.manager.set_enabled(True)
        widget = self.manager.widget
        self.assertGreater(pixel(widget.grab().toImage(), 20, 7).lightness(), 180)
        self.manager.set_adjust_position(True)
        self.assertTrue(widget._start_drag(widget.pos() + QPoint(5, 5)))
        position = widget.pos()
        saved = self.panel.save_config.call_count
        self.render(Scene(True))
        self.assertEqual(widget.pos(), position)
        self.assertTrue(widget.interactive)
        self.assertFalse(widget.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(widget.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertEqual(widget.focusPolicy(), Qt.NoFocus)
        self.assertEqual(self.panel.save_config.call_count, saved)
        self.assertTrue(widget._finish_drag())
        self.assertEqual(self.panel.save_config.call_count, saved + 1)
        self.manager.set_adjust_position(False)
        self.panel.isActiveWindow = lambda: False
        self.assertFalse(self.manager.sync())
        self.manager.recolor()
        self.assertFalse(widget.isVisible())
        self.assertTrue(widget.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(widget.testAttribute(Qt.WA_TransparentForMouseEvents))

    def test_narrow_window_keeps_wrapping_and_latest_log_in_both_languages(self):
        self.manager.set_enabled(True)
        widget = self.manager.widget
        self.manager.set_status('Daily tasks · Checking the rewards page')
        self.manager.set_goal('Complete two more rounds of Target Practice')
        for i in range(MAX_LOG_LINES):
            self.manager.add_log(f'#{i} ' + '很长的记录 ' * 12)
        before = self.manager.log_lines
        for language, scene in (('en_US', Scene(False)), ('zh_CN', Scene(True)), ('en_US', None)):
            i18n.set_language(language)
            self.render(scene)
            self.assertEqual(widget.width(), MIN_WIDTH)
            self.assertEqual(widget.title_label.text(), i18n.t('任务状态'))
            self.assertEqual(self.manager.log_lines, before)
            self.assertEqual(len(widget.log_label.text().splitlines()), MAX_LOG_LINES)
            self.assertIn(f'#{MAX_LOG_LINES-1}', widget.log_label.text().splitlines()[-1])
            self.assertLessEqual(widget.log_label.sizeHint().height(), widget.log_label.height())
            for label in (widget.status_label, widget.goal_label):
                self.assertTrue(label.wordWrap())
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
