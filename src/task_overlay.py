"""Transparent task status overlay. Default off; independent Qt window only.

The overlay never captures the screen, injects input or accepts focus. It is
shown only after the user enables it, and only while the game or assistant is
in front. Normal display is click-through; a temporary position-adjust mode
turns mouse interaction on so the window can be dragged.
"""
from __future__ import annotations

from collections import deque
import sys
import time

from PySide6.QtCore import QObject, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
import shiboken6

import i18n
import liquid_glass
from notifications import redact

DEFAULT_ENABLED = False
DEFAULT_OPACITY = 75
MIN_OPACITY = 20
MAX_OPACITY = 100
DEFAULT_TEXT_FADE = True  # Older settings apply opacity to the whole window.
DEFAULT_WIDTH = 360
MIN_WIDTH = 260
MAX_WIDTH = 720
DEFAULT_POSITION_MODE = 'top_right'
POSITION_MODE_LABELS = {
    'saved': '记住拖动位置',
    'top_left': '屏幕左上角',
    'top_right': '屏幕右上角',
    'bottom_left': '屏幕左下角',
    'bottom_right': '屏幕右下角',
}
POSITION_MODES = tuple(POSITION_MODE_LABELS)
MAX_LOG_LINES = 5
MAX_LINE_CHARS = 240
EDGE_MARGIN = 16
OVERLAY_KEYS = (
    'overlay_enabled', 'overlay_opacity', 'overlay_position_mode',
    'overlay_x', 'overlay_y', 'overlay_width', 'overlay_text_fade',
)


def clamp_opacity(value, default=DEFAULT_OPACITY):
    """Return an integer opacity percentage within the supported range."""
    if type(value) is not int:
        value = default
    return max(MIN_OPACITY, min(MAX_OPACITY, value))


def normalize_settings(cfg):
    """Read overlay settings without trusting corrupt or foreign value types."""
    data = cfg if isinstance(cfg, dict) else {}
    enabled = data.get('overlay_enabled', DEFAULT_ENABLED)
    if type(enabled) is not bool:
        enabled = DEFAULT_ENABLED
    opacity = data.get('overlay_opacity', DEFAULT_OPACITY)
    if type(opacity) is not int:
        opacity = DEFAULT_OPACITY
    opacity = max(MIN_OPACITY, min(MAX_OPACITY, opacity))
    width = data.get('overlay_width')
    if type(width) is not int:
        width = DEFAULT_WIDTH
    fade = data.get('overlay_text_fade')
    if type(fade) is not bool:
        fade = DEFAULT_TEXT_FADE
    mode = data.get('overlay_position_mode', DEFAULT_POSITION_MODE)
    if not isinstance(mode, str) or mode not in POSITION_MODES:
        mode = DEFAULT_POSITION_MODE
    x = data.get('overlay_x', 0)
    y = data.get('overlay_y', 0)
    if type(x) is not int:
        x = 0
    if type(y) is not int:
        y = 0
    return {
        'overlay_enabled': enabled,
        'overlay_opacity': opacity,
        'overlay_width': max(MIN_WIDTH, min(MAX_WIDTH, width)),
        'overlay_text_fade': fade,
        'overlay_position_mode': mode,
        'overlay_x': x,
        'overlay_y': y,
    }


def sanitize(text, limit=MAX_LINE_CHARS):
    """Hide private identifiers and keep one compact, bounded line of text."""
    value = redact(str(text or ''))
    value = ' '.join(value.split())
    if limit and len(value) > limit:
        value = value[:max(0, limit - 1)] + '…'
    return value


def resolve_position(mode, x, y, available, width, height, margin=EDGE_MARGIN):
    """Resolve an overlay position inside an available screen rectangle."""
    if mode not in POSITION_MODES:
        mode = DEFAULT_POSITION_MODE
    left = available.left()
    top = available.top()
    area_width = max(1, available.width())
    area_height = max(1, available.height())
    width = max(1, int(width))
    height = max(1, int(height))
    if mode == 'top_left':
        px, py = left + margin, top + margin
    elif mode == 'top_right':
        px, py = left + area_width - width - margin, top + margin
    elif mode == 'bottom_left':
        px, py = left + margin, top + area_height - height - margin
    elif mode == 'bottom_right':
        px, py = left + area_width - width - margin, top + area_height - height - margin
    else:
        px, py = int(x), int(y)
    max_x = max(left, left + area_width - width)
    max_y = max(top, top + area_height - height)
    return max(left, min(px, max_x)), max(top, min(py, max_y))


def should_show(*, enabled, headless=False, managed=False, child_mode=False,
                executor=False, main_minimized=False, main_visible=True,
                game_minimized=False, game_foreground=False,
                assistant_foreground=False):
    """Visibility policy: explicit opt-in, attended foreground only."""
    if not enabled:
        return False
    if headless or managed or child_mode or executor:
        return False
    if main_minimized or not main_visible:
        return False
    if game_minimized:
        return False
    return bool(game_foreground or assistant_foreground)


def overlay_window_flags(interactive=False):
    flags = (Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
             | Qt.WindowDoesNotAcceptFocus | Qt.Tool)
    if not interactive:
        flags |= Qt.WindowTransparentForInput
    return flags


class TaskOverlay(QWidget):
    """Independent, frameless, topmost floating window."""
    positionChanged = Signal(int, int)

    def __init__(self, parent=None, *, opacity=DEFAULT_OPACITY,
                 interactive=False, max_lines=MAX_LOG_LINES):
        super().__init__(parent, overlay_window_flags(interactive))
        self._interactive = bool(interactive)
        self.setObjectName('taskOverlay')
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not self._interactive)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._requested_width = DEFAULT_WIDTH
        self.setFixedWidth(DEFAULT_WIDTH)
        self._max_lines = max(1, int(max_lines))
        self.logs = deque(maxlen=self._max_lines)
        self._status = ''
        self._goal = ''
        self._opacity = None
        self._text_fade = DEFAULT_TEXT_FADE
        self._position_mode = DEFAULT_POSITION_MODE
        self._placement_signature = None
        self._saved_x = 0
        self._saved_y = 0
        self._placed = None
        self._drag_offset = None
        scene = getattr(parent, '_glass', None)
        self._glass_dark = bool(scene.dark) if scene is not None else None
        self._build()
        self.set_opacity(opacity)
        self._i18n_cb = self._retranslate
        i18n.on_change(self._i18n_cb)

    @staticmethod
    def _font(size, bold=False):
        face = QFont('Microsoft YaHei UI')
        face.setPixelSize(size)
        if bold:
            face.setWeight(QFont.DemiBold)
        return face

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(3)
        self.title_label = QLabel()
        self.title_label.setObjectName('overlayTitle')
        self.title_label.setFont(self._font(12, True))
        i18n.bind_attr(self.title_label, 'setText', '任务状态')
        self.status_label = QLabel(i18n.t('等待任务'))
        self.status_label.setObjectName('overlayStatus')
        self.status_label.setFont(self._font(14, True))
        self.status_label.setWordWrap(True)
        self.goal_label = QLabel(i18n.t('等待任务目标'))
        self.goal_label.setFont(self._font(12))
        self.goal_label.setWordWrap(True)
        self.log_label = QLabel()
        self.log_label.setFont(self._font(11))
        self.log_label.hide()
        for widget in (self.title_label, self.status_label, self.goal_label, self.log_label):
            widget.setTextFormat(Qt.PlainText)
            widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            root.addWidget(widget)
        self._apply_colors()

    def set_material(self, scene):
        dark = bool(scene.dark) if scene is not None else None
        if self._glass_dark is dark:
            return
        self._glass_dark = dark
        self._apply_colors()
        self.update()

    def _apply_colors(self):
        if self._glass_dark is None:
            self.setStyleSheet('QLabel {color: #f2f4fa; background: transparent; border: none;}')
            return
        title, status, body = (('#d2f6ff', '#ffffff', '#eaf4ff') if self._glass_dark
                               else ('#003364', '#0c1b36', '#1b314e'))
        self.setStyleSheet(
            f'QLabel {{color: {body}; background: transparent; border: none;}}'
            f'QLabel#overlayTitle {{color: {title};}}'
            f'QLabel#overlayStatus {{color: {status};}}')

    def paintEvent(self, event):
        # A translucent top-level QWidget can suppress the stylesheet background.
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            if not self._text_fade:
                painter.setOpacity(self._opacity / 100.0)
            if self._glass_dark is not None:
                # A single fill keeps background-only fading proportional. This
                # independent window never samples a scene or a desktop backdrop.
                bounds = QRectF(self.rect()).adjusted(.8, .8, -.8, -.8)
                radius = min(17., bounds.width() / 2, bounds.height() / 2)
                if radius <= 0:
                    return
                wash = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
                stops = (('#0b2945', '#081a35', '#101d3d', '#222545') if self._glass_dark
                         else ('#dbf5ff', '#f2faff', '#eaf1ff', '#e3e5ff'))
                for position, rgb in zip((0., .35, .72, 1.), stops):
                    color = QColor(rgb)
                    color.setAlpha(232)
                    wash.setColorAt(position, color)
                lip = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
                lip.setColorAt(0, QColor(255, 255, 255, 94 if self._glass_dark else 200))
                lip.setColorAt(.23, QColor(194, 228, 255, 16))
                lip.setColorAt(1, QColor(135, 175, 248, 76 if self._glass_dark else 125))
                painter.setPen(QPen(lip, 1.65))
                painter.setBrush(wash)
                painter.drawRoundedRect(bounds, radius, radius)
                liquid_glass._rim(painter, bounds, radius, self._glass_dark, 1.15)
                return
            painter.setPen(QColor(130, 160, 210, 120))
            painter.setBrush(QColor(20, 20, 28, 232))
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 10, 10)

    def _retranslate(self):
        if not shiboken6.isValid(self):
            return
        if not self._status:
            self.status_label.setText(i18n.t('等待任务'))
        if not self._goal:
            self.goal_label.setText(i18n.t('等待任务目标'))

    @property
    def interactive(self):
        return self._interactive

    @property
    def position_mode(self):
        return self._position_mode

    @property
    def opacity_percent(self):
        return self._opacity

    def set_opacity(self, percent, *, text_fade=None):
        value = clamp_opacity(percent, self._opacity if self._opacity is not None else DEFAULT_OPACITY)
        fade = text_fade if type(text_fade) is bool else self._text_fade
        if self._opacity == value and self._text_fade == fade:
            return value
        self._opacity = value
        self._text_fade = fade
        self.setWindowOpacity(value / 100.0 if fade else 1.0)
        self.update()
        return value

    def set_width(self, width):
        if type(width) is int and width != self._requested_width:
            self._requested_width = max(MIN_WIDTH, min(MAX_WIDTH, width))
            self._reposition()

    def set_interactive(self, enabled):
        enabled = bool(enabled)
        if self._interactive == enabled:
            return
        was_visible = self.isVisible()
        position = self.pos()
        self._drag_offset = None
        self._interactive = enabled
        # Clear the mouse-transparent attribute before removing the
        # WindowTransparentForInput flag. Qt mirrors this attribute into the
        # window flags when those flags are rebuilt, so clearing the flag
        # while the attribute is still set leaves the overlay click-through.
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not enabled)
        self.setWindowFlags(overlay_window_flags(enabled))
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.OpenHandCursor if enabled else Qt.ArrowCursor)
        self.move(position)
        if was_visible:
            self.show()

    def _available_rect(self, point=None):
        # Qt initially assigns a new tool window to its parent's screen.
        # A saved position can belong to another monitor, including one
        # with negative coordinates. Fall back if that monitor is gone.
        if point is not None:
            x, y = point
            for candidate in QApplication.screens():
                rect = candidate.availableGeometry()
                if rect.left() <= x <= rect.right() and rect.top() <= y <= rect.bottom():
                    return rect
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            return screen.availableGeometry()
        return QRect(0, 0, 1280, 720)

    def _apply_position(self, measure=True):
        if self._drag_offset is not None:
            return
        point = (self._saved_x, self._saved_y) if self._position_mode == 'saved' else None
        area = self._available_rect(point)
        width = min(self._requested_width, max(1, area.width() - EDGE_MARGIN * 2))
        if self.width() != width:
            self.setFixedWidth(width)
            self._fit_logs()
            measure = True
        if measure:
            height = self.layout().totalHeightForWidth(self.width())
            self.resize(self.width(), height if height > 0 else self.sizeHint().height())
        x, y = resolve_position(self._position_mode, self._saved_x, self._saved_y,
                                area, self.width(), self.height())
        if self._placed != (x, y):
            self._placed = (x, y)
            self.move(x, y)

    def _reposition(self):
        self._apply_position(measure=True)

    def configure_position(self, mode, x=0, y=0):
        if mode not in POSITION_MODES:
            mode = DEFAULT_POSITION_MODE
        signature = (mode, int(x), int(y))
        if signature == self._placement_signature:
            self._apply_position(measure=False)
            return
        self._position_mode = mode
        self._saved_x = int(x)
        self._saved_y = int(y)
        self._placement_signature = signature
        self._apply_position(measure=True)

    def set_status(self, text):
        value = sanitize(text)
        self._status = value
        self.status_label.setText(value or i18n.t('等待任务'))
        self._reposition()

    def set_goal(self, text):
        value = sanitize(text)
        self._goal = value
        self.goal_label.setText(value or i18n.t('等待任务目标'))
        self._reposition()

    def add_log(self, text, stamp=None):
        value = sanitize(text)
        if not value:
            return
        stamp = str(stamp or time.strftime('%H:%M:%S'))
        self.logs.append(stamp + '  ' + value)
        self._render_logs()

    def _render_logs(self):
        self._fit_logs()
        self._reposition()

    def _fit_logs(self):
        if self.logs:
            margins = self.layout().contentsMargins()
            width = self.width() - margins.left() - margins.right()
            metrics = self.log_label.fontMetrics()
            self.log_label.setText('\n'.join(metrics.elidedText(line, Qt.ElideRight, width)
                                              for line in self.logs))
            self.log_label.show()
        else:
            self.log_label.clear()
            self.log_label.hide()

    def _start_drag(self, global_point):
        if not self._interactive:
            return False
        self._drag_offset = global_point - self.pos()
        self.setCursor(Qt.ClosedHandCursor)
        return True

    def _update_drag(self, global_point):
        if not self._interactive or self._drag_offset is None:
            return False
        self.move(global_point - self._drag_offset)
        return True

    def _finish_drag(self):
        if self._drag_offset is None:
            return False
        self._drag_offset = None
        rect = self._available_rect((self.x(), self.y()))
        x, y = resolve_position('saved', self.x(), self.y(), rect, self.width(), self.height())
        self._position_mode = 'saved'
        self._saved_x, self._saved_y = x, y
        self._placement_signature = ('saved', x, y)
        self._placed = (x, y)
        self.move(x, y)
        self.setCursor(Qt.OpenHandCursor if self._interactive else Qt.ArrowCursor)
        self.positionChanged.emit(x, y)
        return True

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._start_drag(event.globalPosition().toPoint()):
            event.accept()
            return
        event.ignore()

    def mouseMoveEvent(self, event):
        if self._update_drag(event.globalPosition().toPoint()):
            event.accept()
            return
        event.ignore()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._finish_drag():
            event.accept()
            return
        event.ignore()


class OverlayManager(QObject):
    """Panel-side lifecycle, persistence and visibility policy for the overlay."""
    changed = Signal()

    def __init__(self, panel, cfg, *, parent=None, save=None):
        owner = parent if parent is not None else (panel if isinstance(panel, QObject) else None)
        super().__init__(owner)
        self.panel = panel
        values = normalize_settings(cfg)
        self._enabled = values['overlay_enabled']
        self._opacity = values['overlay_opacity']
        self._text_fade = values['overlay_text_fade']
        self._width = values['overlay_width']
        self._position_mode = values['overlay_position_mode']
        self._x = values['overlay_x']
        self._y = values['overlay_y']
        self._adjust = False
        self._widget = None
        self._status = ''
        self._goal = ''
        self._logs = deque(maxlen=MAX_LOG_LINES)
        self._save = save if save is not None else getattr(panel, 'save_config', None)

    @property
    def enabled(self):
        return self._enabled

    @property
    def opacity(self):
        return self._opacity

    @property
    def text_fade(self):
        return self._text_fade

    @property
    def width(self):
        return self._width

    @property
    def position_mode(self):
        return self._position_mode

    @property
    def x(self):
        return self._x

    @property
    def y(self):
        return self._y

    @property
    def adjust_position(self):
        return self._adjust

    @property
    def widget(self):
        if self._widget is not None and not shiboken6.isValid(self._widget):
            self._widget = None
        return self._widget

    @property
    def status_text(self):
        return self._status

    @property
    def goal_text(self):
        return self._goal

    @property
    def log_lines(self):
        return [stamp + '  ' + text for stamp, text in self._logs]

    @staticmethod
    def _call(panel, name, default):
        method = getattr(panel, name, None)
        if not callable(method):
            return default
        try:
            return method()
        except Exception:
            return default

    def _persist(self):
        if callable(self._save):
            self._save()

    def recolor(self):
        """Follow the host theme without creating, showing or repositioning a window."""
        widget = self.widget
        if widget is not None:
            widget.set_material(getattr(self.panel, '_glass', None))

    def _ensure_widget(self):
        widget = self.widget
        if widget is not None:
            return widget
        parent = self.panel if isinstance(self.panel, QWidget) else None
        widget = TaskOverlay(parent, opacity=self._opacity, interactive=self._adjust)
        widget.positionChanged.connect(self._on_position_changed)
        widget.configure_position(self._position_mode, self._x, self._y)
        if self._status:
            widget.set_status(self._status)
        if self._goal:
            widget.set_goal(self._goal)
        for stamp, text in self._logs:
            widget.add_log(text, stamp)
        self._widget = widget
        self.recolor()
        return widget

    def sync(self):
        """Show or hide the widget without polling or touching game input."""
        panel = self.panel
        if self._widget is not None and not shiboken6.isValid(self._widget):
            self._widget = None
        if not self._enabled:
            widget = self.widget
            if widget is not None and widget.isVisible():
                widget.hide()
            return False
        blocked_flags = {'--headless', '--test', '--self-test', '--check-config'}
        allowed = should_show(
            enabled=self._enabled,
            headless=bool(getattr(panel, 'headless', False)
                          or getattr(panel, 'config_check', False)
                          or blocked_flags.intersection(sys.argv)),
            managed=bool(getattr(panel, 'managed_task', False)),
            child_mode=bool(getattr(panel, 'child_mode', False)),
            executor=bool(getattr(panel, 'executor', False)),
            main_minimized=bool(self._call(panel, 'isMinimized', False)),
            main_visible=bool(self._call(panel, 'isVisible', True)),
            game_minimized=bool(getattr(panel, '_game_minimized', False)),
            game_foreground=bool(getattr(panel, '_game_foreground', False)),
            assistant_foreground=bool(self._call(panel, 'isActiveWindow', False)),
        )
        if not allowed:
            widget = self.widget
            if widget is not None and widget.isVisible():
                widget.hide()
            return False
        widget = self._ensure_widget()
        widget.set_opacity(self._opacity, text_fade=self._text_fade)
        widget.set_width(self._width)
        widget.configure_position(self._position_mode, self._x, self._y)
        widget.set_interactive(self._adjust)
        if not widget.isVisible():
            widget.show()
        return True

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled == self._enabled:
            return self._enabled
        self._enabled = enabled
        if not enabled:
            self._adjust = False
            widget = self.widget
            if widget is not None:
                widget.set_interactive(False)
        self.sync()
        self.changed.emit()
        self._persist()
        return self._enabled

    def set_opacity(self, value):
        if type(value) is not int:
            return self._opacity
        value = max(MIN_OPACITY, min(MAX_OPACITY, value))
        if value == self._opacity:
            return self._opacity
        self._opacity = value
        widget = self.widget
        if widget is not None:
            widget.set_opacity(value)
        self.changed.emit()
        self._persist()
        return self._opacity

    def set_text_fade(self, enabled):
        if type(enabled) is not bool or enabled == self._text_fade:
            return
        self._text_fade = enabled
        widget = self.widget
        if widget is not None:
            widget.set_opacity(self._opacity, text_fade=enabled)
        self.changed.emit()
        self._persist()

    def set_width(self, width):
        if type(width) is not int:
            return
        width = max(MIN_WIDTH, min(MAX_WIDTH, width))
        if width == self._width:
            return
        self._width = width
        widget = self.widget
        if widget is not None:
            widget.set_width(width)
        self.changed.emit()
        self._persist()

    def set_position_mode(self, mode):
        if not isinstance(mode, str) or mode not in POSITION_MODES:
            return self._position_mode
        if mode == self._position_mode:
            return self._position_mode
        self._position_mode = mode
        widget = self.widget
        if widget is not None:
            widget.configure_position(mode, self._x, self._y)
        self.changed.emit()
        self._persist()
        return self._position_mode

    def set_position(self, x, y):
        if type(x) is not int or type(y) is not int:
            return self._x, self._y
        self._x, self._y = x, y
        self._position_mode = 'saved'
        widget = self.widget
        if widget is not None:
            widget.configure_position('saved', x, y)
        self.changed.emit()
        self._persist()
        return self._x, self._y

    def _on_position_changed(self, x, y):
        self._x, self._y = int(x), int(y)
        self._position_mode = 'saved'
        self.changed.emit()
        self._persist()

    def set_adjust_position(self, enabled):
        enabled = bool(enabled) and self._enabled
        if enabled == self._adjust:
            return False
        self._adjust = enabled
        widget = self.widget
        if widget is not None:
            widget.set_interactive(enabled)
            if enabled and not widget.isVisible():
                self.sync()
        self.changed.emit()
        return True

    def set_status(self, text):
        value = sanitize(text)
        if value == self._status:
            return
        self._status = value
        widget = self.widget
        if widget is not None:
            widget.set_status(value)

    def set_goal(self, text):
        value = sanitize(text)
        if value == self._goal:
            return
        self._goal = value
        widget = self.widget
        if widget is not None:
            widget.set_goal(value)

    def add_log(self, text):
        value = sanitize(text)
        if not value:
            return
        stamp = time.strftime('%H:%M:%S')
        self._logs.append((stamp, value))
        widget = self.widget
        if widget is not None:
            widget.add_log(value, stamp)

    def shutdown(self):
        self._adjust = False
        widget = self.widget
        if widget is not None:
            try:
                widget.positionChanged.disconnect(self._on_position_changed)
            except (RuntimeError, TypeError):
                pass
            widget.hide()
            widget.deleteLater()
        self._widget = None
