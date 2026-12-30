"""Offline tests for the opt-in transparent task status overlay.

Widget tests require the offscreen Qt platform and never map a window on a
real desktop. No game window, capture or input path is exercised.
"""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication

import app
from screen import Capture
import i18n
import task_overlay
from task_overlay import (
    DEFAULT_OPACITY,
    DEFAULT_POSITION_MODE,
    MAX_LOG_LINES,
    MAX_OPACITY,
    MIN_OPACITY,
    OverlayManager,
    POSITION_MODE_LABELS,
    TaskOverlay,
    normalize_settings,
    resolve_position,
    sanitize,
    should_show,
)

CJK_RE = re.compile(r'[\u4e00-\u9fff]')


class DummyPanel:
    def __init__(self):
        self.headless = False
        self.managed_task = False
        self.child_mode = False
        self.executor = False
        self.config_check = False
        self._game_minimized = False
        self._game_foreground = False
        self.visible = True
        self.active = True
        self.minimized = False
        self.saves = 0

    def isVisible(self):
        return self.visible

    def isActiveWindow(self):
        return self.active

    def isMinimized(self):
        return self.minimized

    def save_config(self):
        self.saves += 1


class OverlaySettingsAndPolicyTest(unittest.TestCase):
    def test_defaults_are_off_and_invalid_values_fall_back(self):
        defaults = normalize_settings({})
        self.assertIs(defaults['overlay_enabled'], False)
        self.assertEqual(defaults['overlay_opacity'], DEFAULT_OPACITY)
        self.assertEqual(defaults['overlay_width'], 360)
        self.assertIs(defaults['overlay_text_fade'], True)
        self.assertEqual(normalize_settings({'overlay_width': True})['overlay_width'], 360)
        self.assertIs(normalize_settings({'overlay_text_fade': 0})['overlay_text_fade'], True)
        self.assertEqual(normalize_settings({'overlay_width': 1})['overlay_width'], task_overlay.MIN_WIDTH)
        self.assertEqual(normalize_settings({'overlay_width': 99999})['overlay_width'], task_overlay.MAX_WIDTH)
        self.assertEqual(defaults['overlay_position_mode'], DEFAULT_POSITION_MODE)
        self.assertEqual((defaults['overlay_x'], defaults['overlay_y']), (0, 0))

        values = normalize_settings({
            'overlay_enabled': 'true',
            'overlay_opacity': 999,
            'overlay_position_mode': 'somewhere',
            'overlay_x': True,
            'overlay_y': '12',
        })
        self.assertIs(values['overlay_enabled'], False)
        self.assertEqual(values['overlay_opacity'], MAX_OPACITY)
        self.assertEqual(values['overlay_position_mode'], DEFAULT_POSITION_MODE)
        self.assertEqual((values['overlay_x'], values['overlay_y']), (0, 0))

        low = normalize_settings({'overlay_opacity': 1})
        self.assertEqual(low['overlay_opacity'], MIN_OPACITY)
        bad_type = normalize_settings({'overlay_opacity': '50'})
        self.assertEqual(bad_type['overlay_opacity'], DEFAULT_OPACITY)

    def test_visibility_requires_opt_in_and_attended_foreground(self):
        base = dict(enabled=True, main_visible=True, assistant_foreground=True)
        self.assertTrue(should_show(**base))
        self.assertFalse(should_show(**dict(base, enabled=False)))
        for flag in ('headless', 'managed', 'child_mode', 'executor',
                     'main_minimized', 'game_minimized'):
            with self.subTest(flag=flag):
                self.assertFalse(should_show(**dict(base, **{flag: True})))
        self.assertFalse(should_show(**dict(base, main_visible=False)))
        # Neither the game nor the assistant is in front: another app is active.
        other = dict(enabled=True, main_visible=True,
                     game_foreground=False, assistant_foreground=False)
        self.assertFalse(should_show(**other))
        # Game foreground works while the assistant stays in the background.
        game = dict(enabled=True, main_visible=True,
                    game_foreground=True, assistant_foreground=False)
        self.assertTrue(should_show(**game))
        self.assertFalse(should_show(**dict(game, game_minimized=True)))

    def test_position_resolution_clamps_to_available_screen(self):
        screen = QRect(0, 0, 1920, 1080)
        self.assertEqual(resolve_position('top_left', 0, 0, screen, 360, 120), (16, 16))
        self.assertEqual(resolve_position('top_right', 0, 0, screen, 360, 120), (1544, 16))
        self.assertEqual(resolve_position('bottom_left', 0, 0, screen, 360, 120), (16, 944))
        self.assertEqual(resolve_position('bottom_right', 0, 0, screen, 360, 120), (1544, 944))
        self.assertEqual(resolve_position('saved', 200, 300, screen, 360, 120), (200, 300))
        # A saved position beyond a smaller/new resolution stays visible.
        self.assertEqual(resolve_position('saved', 4000, 3000, screen, 360, 120), (1560, 960))
        self.assertEqual(resolve_position('saved', -400, -300, screen, 360, 120), (0, 0))
        # A second monitor to the left may have negative coordinates.
        left = QRect(-1920, 0, 1920, 1080)
        self.assertEqual(resolve_position('saved', -1800, 100, left, 360, 120), (-1800, 100))
        self.assertEqual(resolve_position('bottom_right', 0, 0, left, 360, 120), (-376, 944))
        # Oversized overlay is anchored at the top-left rather than off-screen.
        self.assertEqual(resolve_position('saved', 100, 100, QRect(0, 0, 200, 100), 360, 120), (0, 0))

    def test_sanitize_redacts_private_values_and_bounds_text(self):
        raw = '账号：alice123 手机 13800138000 邮箱 alice@example.com\nUID 1234567890'
        cleaned = sanitize(raw)
        for private in ('alice123', '13800138000', 'alice@example.com', '1234567890'):
            self.assertNotIn(private, cleaned)
        self.assertNotIn('\n', cleaned)
        self.assertIn('***', cleaned)
        long = sanitize('x' * 1000)
        self.assertEqual(len(long), task_overlay.MAX_LINE_CHARS)
        self.assertEqual(sanitize(''), '')
        self.assertEqual(sanitize(None), '')

    def test_overlay_catalog_strings_exist_and_have_no_cjk(self):
        self.addCleanup(i18n.set_language, 'zh_CN')
        i18n.set_language('en_US')
        keys = [
            '悬浮窗', '任务状态悬浮窗', '不透明度', '位置模式', '调整位置',
            '任务状态', '等待任务', '等待任务目标',
            *POSITION_MODE_LABELS.values(),
        ]
        for key in keys:
            translated = i18n.t(key)
            self.assertNotEqual(translated, key, key)
            self.assertFalse(CJK_RE.search(translated), (key, translated))


class TaskOverlayWidgetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        if QApplication.platformName() != 'offscreen':
            self.skipTest('overlay widget tests require the offscreen Qt platform')
        self.addCleanup(i18n.set_language, 'zh_CN')

    def make(self, **kwargs):
        widget = TaskOverlay(**kwargs)
        widget.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.addCleanup(widget.deleteLater)
        return widget

    def test_window_is_frameless_topmost_click_through_and_no_focus(self):
        widget = self.make()
        flags = widget.windowFlags()
        self.assertTrue(flags & Qt.WindowStaysOnTopHint)
        self.assertTrue(flags & Qt.FramelessWindowHint)
        self.assertTrue(flags & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(flags & Qt.WindowTransparentForInput)
        self.assertTrue(flags & Qt.Tool)
        self.assertTrue(widget.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(widget.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertEqual(widget.focusPolicy(), Qt.NoFocus)
        self.assertFalse(widget.interactive)
        self.assertFalse(widget._start_drag(QPoint(10, 10)))

        widget.set_interactive(True)
        self.assertTrue(widget.interactive)
        self.assertFalse(bool(widget.windowFlags() & Qt.WindowTransparentForInput))
        self.assertFalse(widget.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(bool(widget.windowFlags() & Qt.WindowDoesNotAcceptFocus))
        self.assertTrue(widget.testAttribute(Qt.WA_ShowWithoutActivating))

        widget.set_interactive(False)
        self.assertFalse(widget.interactive)
        self.assertTrue(bool(widget.windowFlags() & Qt.WindowTransparentForInput))
        self.assertTrue(widget.testAttribute(Qt.WA_TransparentForMouseEvents))

    def test_opacity_is_applied_and_clamped(self):
        widget = self.make(opacity=50)
        self.assertEqual(widget.opacity_percent, 50)
        self.assertAlmostEqual(widget.windowOpacity(), 0.50, delta=0.02)
        widget.set_opacity(1)
        self.assertEqual(widget.opacity_percent, MIN_OPACITY)
        self.assertAlmostEqual(widget.windowOpacity(), MIN_OPACITY / 100.0, delta=0.02)
        widget.set_opacity(999)
        self.assertEqual(widget.opacity_percent, MAX_OPACITY)
        self.assertAlmostEqual(widget.windowOpacity(), 1.0, delta=0.02)

    def test_background_can_fade_without_fading_text_or_intercepting_clicks(self):
        widget = self.make()
        widget.set_status("Daily")
        widget.show()
        for percentage in (20, 65, 100):
            widget.set_opacity(percentage, text_fade=False)
            self.qt.processEvents()
            panel = widget.grab().toImage()
            scale = panel.devicePixelRatio()
            alpha = panel.pixelColor(round(20 * scale), round(7 * scale)).alpha()
            self.assertAlmostEqual(alpha, 232 * percentage / 100, delta=2)
            self.assertEqual(widget.windowOpacity(), 1.0)
        widget.set_interactive(True)
        widget.set_width(420)
        widget.set_opacity(30, text_fade=True)
        widget.set_interactive(False)
        self.assertAlmostEqual(widget.windowOpacity(), .30, delta=.02)
        self.assertTrue(widget.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(widget.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(widget.windowFlags() & Qt.WindowDoesNotAcceptFocus)

    def test_width_reflows_logs_and_recovers_when_a_wide_screen_returns(self):
        widget = self.make()
        widget.show()
        widget.add_log('ABC ' * 50, '12:34:56')
        with patch.object(widget, '_available_rect', return_value=QRect(0, 0, 940, 680)) as area:
            widget.set_width(620)
            self.assertEqual(widget.width(), 620)
            wide = widget.log_label.text()
            self.assertEqual(widget.x(), 940 - 620 - task_overlay.EDGE_MARGIN)
            area.return_value = QRect(0, 0, 372, 680)
            widget.configure_position('top_right')
            self.assertLessEqual(widget.width(), 372)
            self.assertTrue(area.return_value.contains(widget.geometry()))
            self.assertLess(len(widget.log_label.text()), len(wide))
            area.return_value = QRect(0, 0, 940, 680)
            widget.configure_position('top_right')
            self.assertEqual(widget.width(), 620)
            self.assertEqual(widget.log_label.text(), wide)
            self.assertEqual(len(widget.logs), 1)

    def test_status_uses_plain_text_over_a_visible_backdrop(self):
        widget = self.make()
        widget.set_status('<b>daily</b>')
        widget.set_goal('<i>combat</i>')
        widget.show()
        self.qt.processEvents()
        for label in (widget.status_label, widget.goal_label, widget.log_label):
            self.assertEqual(label.textFormat(), Qt.PlainText)
        panel = widget.grab().toImage()
        # Sample the 10-DIP top margin even on fractional scale factors.
        scale = panel.devicePixelRatio()
        background = panel.pixelColor(round(20 * scale), round(7 * scale))
        self.assertGreater(background.alpha(), 180)
        self.assertLess(background.lightness(), 80)
        self.assertEqual(panel.pixelColor(0, 0).alpha(), 0)

    def test_five_long_messages_do_not_push_the_latest_one_offscreen(self):
        widget = self.make()
        widget.show()
        for n in range(MAX_LOG_LINES):
            widget.add_log(f'line{n} ' + 'a very long message ' * 12, '12:00:00')
        self.qt.processEvents()
        label = widget.log_label
        lines = label.text().splitlines()
        self.assertEqual(len(lines), MAX_LOG_LINES)
        self.assertIn('line4', lines[-1])
        self.assertTrue(all(label.fontMetrics().horizontalAdvance(line) <= label.width() for line in lines))
        self.assertLessEqual(label.sizeHint().height(), label.height())

    def test_status_and_logs_are_limited_and_redacted(self):
        widget = self.make(max_lines=3)
        widget.set_status('手机 13800138000 邮箱 alice@example.com 账号：secret123')
        self.assertNotIn('13800138000', widget.status_label.text())
        self.assertNotIn('alice@example.com', widget.status_label.text())
        self.assertNotIn('secret123', widget.status_label.text())
        widget.set_goal('目标 UID 1234567890')
        self.assertNotIn('1234567890', widget.goal_label.text())
        for index in range(10):
            widget.add_log(f'日志 {index} 账号：private{index}')
        self.assertEqual(len(widget.logs), 3)
        lines = widget.log_label.text().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn('日志 9', lines[-1])
        self.assertNotIn('private9', widget.log_label.text())
        self.assertFalse(widget.log_label.isHidden())

    def test_drag_saves_position_and_clamps_to_screen(self):
        widget = self.make()
        widget.configure_position('top_right', 0, 0)
        widget.resize(360, 120)
        widget.configure_position('saved', 100, 100)
        moved = []
        widget.positionChanged.connect(lambda x, y: moved.append((x, y)))
        widget.set_interactive(True)
        widget.move(100, 100)
        start = QPoint(110, 110)
        self.assertTrue(widget._start_drag(start))
        self.assertTrue(widget._update_drag(QPoint(250, 260)))
        self.assertEqual(widget.pos(), QPoint(240, 250))
        self.assertTrue(widget._finish_drag())
        self.assertEqual(widget.position_mode, 'saved')
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0], (widget.x(), widget.y()))
        rect = widget._available_rect()
        self.assertGreaterEqual(widget.x(), rect.left())
        self.assertLessEqual(widget.x() + widget.width(), rect.right() + 1)
        self.assertGreaterEqual(widget.y(), rect.top())
        self.assertLessEqual(widget.y() + widget.height(), rect.bottom() + 1)

        widget._start_drag(QPoint(widget.x() + 5, widget.y() + 5))
        widget._update_drag(QPoint(rect.right() + 500, rect.bottom() + 500))
        widget._finish_drag()
        self.assertEqual(len(moved), 2)
        self.assertLessEqual(moved[-1][0] + widget.width(), rect.right() + 1)
        self.assertLessEqual(moved[-1][1] + widget.height(), rect.bottom() + 1)

    def test_restore_left_monitor_and_clamp_if_disconnected(self):
        widget = self.make()
        left = QRect(-1600, 0, 1600, 900)
        monitor = Mock()
        monitor.availableGeometry.return_value = left
        with patch('task_overlay.QApplication.screens', return_value=[monitor]) as screens:
            widget.configure_position('saved', -1000, 173)
            self.assertEqual(widget.pos(), QPoint(-1000, 173))
            screens.return_value = []
            primary = widget.screen().availableGeometry()
            widget.configure_position('saved', -1000, 173)
            self.assertTrue(primary.contains(widget.geometry()))

    def test_static_labels_follow_language_change(self):
        i18n.set_language('en_US')
        widget = self.make()
        self.assertEqual(widget.title_label.text(), 'Task Status')
        self.assertEqual(widget.status_label.text(), i18n.t('等待任务'))
        self.assertEqual(widget.goal_label.text(), i18n.t('等待任务目标'))
        self.assertFalse(CJK_RE.search(widget.title_label.text()))
        i18n.set_language('zh_CN')
        self.assertEqual(widget.title_label.text(), '任务状态')


class OverlayManagerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        if QApplication.platformName() != 'offscreen':
            self.skipTest('overlay manager tests require the offscreen Qt platform')
        self.addCleanup(i18n.set_language, 'zh_CN')

    def make_manager(self, cfg=None, panel=None):
        panel = panel or DummyPanel()
        manager = OverlayManager(panel, cfg or {})
        self.addCleanup(manager.shutdown)
        return panel, manager

    def test_disabled_overlay_is_lazy_and_never_shows(self):
        panel, manager = self.make_manager()
        self.assertFalse(manager.enabled)
        self.assertFalse(manager.sync())
        self.assertIsNone(manager.widget)

    def test_enable_show_opacity_position_and_adjust_persist(self):
        panel, manager = self.make_manager()
        self.assertTrue(manager.set_enabled(True))
        self.assertEqual(panel.saves, 1)
        self.assertTrue(manager.sync())
        widget = manager.widget
        self.assertIsNotNone(widget)
        self.assertTrue(widget.isVisible())
        self.assertTrue(bool(widget.windowFlags() & Qt.WindowTransparentForInput))
        self.assertTrue(widget.testAttribute(Qt.WA_TransparentForMouseEvents))

        self.assertTrue(manager.set_adjust_position(True))
        self.assertTrue(manager.adjust_position)
        self.assertTrue(widget.interactive)
        self.assertFalse(bool(widget.windowFlags() & Qt.WindowTransparentForInput))
        self.assertFalse(manager.set_adjust_position(True))

        self.assertEqual(manager.set_opacity(5), MIN_OPACITY)
        self.assertEqual(widget.opacity_percent, MIN_OPACITY)
        self.assertEqual(manager.set_opacity(250), MAX_OPACITY)
        self.assertEqual(widget.opacity_percent, MAX_OPACITY)
        self.assertEqual(manager.set_position_mode('bottom_left'), 'bottom_left')
        self.assertEqual(widget.position_mode, 'bottom_left')
        self.assertEqual(manager.set_position_mode('invalid'), 'bottom_left')

        self.assertFalse(manager.set_enabled(False))
        self.assertFalse(manager.enabled)
        self.assertFalse(manager.adjust_position)
        self.assertFalse(widget.interactive)
        self.assertFalse(widget.isVisible())

    def test_visibility_policy_hides_for_headless_manager_child_and_other_apps(self):
        panel, manager = self.make_manager()
        manager.set_enabled(True)
        self.assertTrue(manager.sync())
        widget = manager.widget
        self.assertTrue(widget.isVisible())

        cases = [
            ('headless', {'headless': True}),
            ('managed_task', {'managed_task': True}),
            ('child_mode', {'child_mode': True}),
            ('executor', {'executor': True}),
            ('config_check', {'config_check': True}),
            ('minimized', {'minimized': True}),
            ('hidden_main', {'visible': False}),
            ('game_minimized', {'_game_minimized': True, '_game_foreground': True}),
            ('other_app', {'active': False, '_game_foreground': False}),
        ]
        for name, changes in cases:
            with self.subTest(case=name):
                saved = {key: getattr(panel, key) for key in changes}
                for key, value in changes.items():
                    setattr(panel, key, value)
                self.assertFalse(manager.sync())
                self.assertFalse(widget.isVisible())
                for key, value in saved.items():
                    setattr(panel, key, value)

        panel.active = False
        panel._game_foreground = True
        self.assertTrue(manager.sync())
        self.assertTrue(widget.isVisible())
        panel.active = True
        panel._game_foreground = False
        self.assertTrue(manager.sync())
        self.assertTrue(widget.isVisible())

        with patch.object(task_overlay.sys, 'argv', ['app.py', '--headless']):
            self.assertFalse(manager.sync())
            self.assertFalse(widget.isVisible())
        self.assertTrue(manager.sync())
        self.assertTrue(widget.isVisible())

    def test_logs_are_bounded_redacted_and_replayed_when_widget_created(self):
        panel, manager = self.make_manager()
        manager.set_status('状态 手机 13800138000')
        manager.set_goal('目标 账号：secret')
        for index in range(10):
            manager.add_log(f'记录 {index} 账号：private{index}')
        self.assertIsNone(manager.widget)
        self.assertEqual(len(manager.log_lines), MAX_LOG_LINES)
        self.assertNotIn('13800138000', manager.status_text)
        self.assertNotIn('secret', manager.goal_text)
        self.assertNotIn('private9', manager.log_lines[-1])

        manager.set_enabled(True)
        self.assertTrue(manager.sync())
        widget = manager.widget
        self.assertIsNotNone(widget)
        self.assertIn('状态', widget.status_label.text())
        self.assertNotIn('13800138000', widget.status_label.text())
        self.assertIn('目标', widget.goal_label.text())
        self.assertEqual(len(widget.logs), MAX_LOG_LINES)
        self.assertIn('记录 9', widget.log_label.text())
        self.assertNotIn('private9', widget.log_label.text())

        for index in range(10, 20):
            manager.add_log(f'新记录 {index}')
        self.assertEqual(len(manager.log_lines), MAX_LOG_LINES)
        self.assertEqual(len(widget.logs), MAX_LOG_LINES)
        self.assertIn('新记录 19', widget.log_label.text())

    def test_dragging_persists_position_mode_and_saves_once(self):
        panel, manager = self.make_manager()
        manager.set_enabled(True)
        manager.set_position_mode('top_right')
        self.assertTrue(manager.sync())
        widget = manager.widget
        manager.set_adjust_position(True)
        saves_before = panel.saves
        widget.move(100, 100)
        widget._start_drag(QPoint(110, 110))
        widget._update_drag(QPoint(240, 250))
        widget._finish_drag()
        self.assertEqual(manager.position_mode, 'saved')
        self.assertEqual((manager.x, manager.y), (widget.x(), widget.y()))
        self.assertEqual(panel.saves, saves_before + 1)
        self.assertTrue(manager.adjust_position)
        self.assertTrue(widget.interactive)

    def test_shutdown_hides_and_releases_widget(self):
        panel, manager = self.make_manager()
        manager.set_enabled(True)
        self.assertTrue(manager.sync())
        widget = manager.widget
        self.assertIsNotNone(widget)
        manager.shutdown()
        self.assertIsNone(manager.widget)
        self.assertFalse(widget.isVisible())


class OverlayPanelIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        if QApplication.platformName() != 'offscreen':
            self.skipTest('overlay panel tests require the offscreen Qt platform')
        self.addCleanup(i18n.set_language, 'zh_CN')
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root = Path(base.name)

    def make_panel(self):
        with patch('app.CONFIG', self.root), \
             patch('app.Worker.loop'), \
             patch('app.locate', return_value=0), \
             patch('app.read_only', return_value=False), \
             patch('launcher_ui.discover', return_value=r'D:\Games\SilverPalaceLauncherCN.exe'), \
             patch.object(Capture, 'preferred', 'WGC'):
            panel = app.Panel()
            panel.timer.stop()
            panel.window_monitor.stop()
            return panel

    def test_default_off_persists_overlay_settings_per_account(self):
        panel = self.make_panel()
        try:
            self.assertFalse(panel.overlay.enabled)
            self.assertFalse(panel.overlay_enabled.isChecked())
            self.assertIsNone(panel.overlay.widget)
            saved = json.loads(panel.cfgpath.read_text(encoding='utf8'))
            self.assertIs(saved['overlay_enabled'], False)
            self.assertEqual(saved['overlay_opacity'], DEFAULT_OPACITY)
            self.assertEqual(saved['overlay_position_mode'], DEFAULT_POSITION_MODE)

            panel.overlay_enabled.setChecked(True)
            panel.overlay_opacity.setValue(40)
            panel.overlay_width.setValue(520)
            panel.overlay_text_fade.setChecked(False)
            panel.overlay_position.setCurrentIndex(panel.overlay_position.findData('bottom_left'))
            self.assertTrue(panel.overlay.enabled)
            self.assertEqual(panel.overlay.opacity, 40)
            self.assertEqual(panel.overlay.position_mode, 'bottom_left')
            saved = json.loads(panel.cfgpath.read_text(encoding='utf8'))
            self.assertIs(saved['overlay_enabled'], True)
            self.assertEqual(saved['overlay_opacity'], 40)
            self.assertEqual(saved['overlay_width'], 520)
            self.assertIs(saved['overlay_text_fade'], False)
            self.assertEqual(saved['overlay_position_mode'], 'bottom_left')
            self.assertTrue(panel.overlay_adjust.isEnabled())
            panel.overlay_adjust.setChecked(True)
            self.assertTrue(panel.overlay.adjust_position)
            saved = json.loads(panel.cfgpath.read_text(encoding='utf8'))
            self.assertNotIn('overlay_adjust_position', saved)
        finally:
            panel.close()

        reloaded = self.make_panel()
        try:
            self.assertTrue(reloaded.overlay.enabled)
            self.assertTrue(reloaded.overlay_enabled.isChecked())
            self.assertEqual(reloaded.overlay.opacity, 40)
            self.assertEqual(reloaded.overlay_width.value(), 520)
            self.assertFalse(reloaded.overlay_text_fade.isChecked())
            self.assertEqual(reloaded.overlay_position.currentData(), 'bottom_left')
            self.assertFalse(reloaded.overlay.adjust_position)
            self.assertFalse(reloaded.overlay_adjust.isChecked())
        finally:
            reloaded.close()

    def test_panel_status_goal_and_notes_feed_bounded_redacted_overlay(self):
        panel = self.make_panel()
        try:
            panel.set_status('测试状态 手机 13800138000')
            self.assertIn('测试状态', panel.overlay.status_text)
            self.assertNotIn('13800138000', panel.overlay.status_text)
            panel._set_goal('测试目标 账号：secret')
            self.assertIn('测试目标', panel.overlay.goal_text)
            self.assertNotIn('secret', panel.overlay.goal_text)
            panel.note('测试日志 账号：private123')
            self.assertGreaterEqual(len(panel.overlay.log_lines), 2)
            self.assertIn('测试日志', panel.overlay.log_lines[-1])
            self.assertNotIn('private123', panel.overlay.log_lines[-1])
            for index in range(12):
                panel.note(f'批量记录 {index}')
            self.assertEqual(len(panel.overlay.log_lines), MAX_LOG_LINES)
            self.assertIn('批量记录 11', panel.overlay.log_lines[-1])
        finally:
            panel.close()

    def test_panel_lifecycle_guards_visibility_and_releases_overlay(self):
        panel = self.make_panel()
        try:
            panel.setAttribute(Qt.WA_DontShowOnScreen, True)
            panel.show()
            panel._game_foreground = True
            with patch.object(panel, 'isVisible', return_value=True), \
                 patch.object(panel, 'isActiveWindow', return_value=True):
                self.assertFalse(panel.overlay.sync())
                panel.overlay.set_enabled(True)
                self.assertTrue(panel.overlay.sync())
                widget = panel.overlay.widget
                self.assertIsNotNone(widget)
                self.assertTrue(widget.isVisible())
                self.assertTrue(bool(widget.windowFlags() & Qt.WindowTransparentForInput))

                with patch.object(panel, 'isMinimized', return_value=True):
                    self.assertFalse(panel.overlay.sync())
                    self.assertFalse(widget.isVisible())

                panel.managed_task = True
                self.assertFalse(panel.overlay.sync())
                self.assertFalse(widget.isVisible())
                panel.managed_task = False

                panel.headless = True
                self.assertFalse(panel.overlay.sync())
                self.assertFalse(widget.isVisible())
                panel.headless = False

                panel.child_mode = True
                self.assertFalse(panel.overlay.sync())
                self.assertFalse(widget.isVisible())
                panel.child_mode = False

                panel._game_foreground = False
                with patch.object(panel, 'isActiveWindow', return_value=False):
                    self.assertFalse(panel.overlay.sync())
                    self.assertFalse(widget.isVisible())
                panel._game_foreground = True
                with patch.object(panel, 'isActiveWindow', return_value=False):
                    self.assertTrue(panel.overlay.sync())
                    self.assertTrue(widget.isVisible())

                panel._game_minimized = True
                self.assertFalse(panel.overlay.sync())
                self.assertFalse(widget.isVisible())
                panel._game_minimized = False
                panel._game_foreground = True
                self.assertTrue(panel.overlay.sync())
                self.assertTrue(widget.isVisible())
            panel.close()
            self.assertIsNone(panel.overlay.widget)
        finally:
            if not panel.isHidden():
                panel.close()

    def test_english_settings_labels_are_translated(self):
        panel = self.make_panel()
        try:
            panel.language_selector.setCurrentIndex(panel.language_selector.keys.index('en_US'))
            self.assertEqual(panel.overlay_enabled.accessibleName(), i18n.t('任务状态悬浮窗'))
            self.assertEqual(panel.overlay_text_fade.accessibleName(), 'Fade text with background')
            self.assertFalse(CJK_RE.search(panel.overlay_hint.text()))
            for index in range(panel.overlay_position.count()):
                text = panel.overlay_position.itemText(index)
                self.assertTrue(text)
                self.assertFalse(CJK_RE.search(text), text)
            self.assertFalse(panel.overlay_adjust.isChecked())
        finally:
            panel.close()


if __name__ == '__main__':
    unittest.main()
