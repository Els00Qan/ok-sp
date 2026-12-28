"""Click-through single-line status overlay, positioned and sized via assistant UI."""
import ctypes
import json
import logging
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QLabel, QWidget
import win32api
import win32con
import win32gui

from config_store import atomic_write_text
from panel_kit import Wrapped, colors, font

DEFAULT_WIDTH, DEFAULT_HEIGHT = 420, 34
MIN_WIDTH, MAX_WIDTH = 240, 1000
MIN_HEIGHT, MAX_HEIGHT = 28, 200
BORDER = 8
MIN_OPACITY, MAX_OPACITY = 30, 100
DEFAULT_OPACITY = 75
_MSG = wintypes.MSG
_BASE_FLAGS = (win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE
               | win32con.WS_EX_LAYERED)
_EDGE_CODES = {
    win32con.HTTOPLEFT: 'tl', win32con.HTTOPRIGHT: 'tr',
    win32con.HTBOTTOMLEFT: 'bl', win32con.HTBOTTOMRIGHT: 'br',
    win32con.HTTOP: 't', win32con.HTBOTTOM: 'b',
    win32con.HTLEFT: 'l', win32con.HTRIGHT: 'r',
}

_user32 = ctypes.WinDLL('user32', use_last_error=True)
_SetWindowLongPtr = getattr(_user32, 'SetWindowLongPtrW', None) or _user32.SetWindowLongW
_SetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
_SetWindowLongPtr.restype = ctypes.c_void_p


class StatusLabel(Wrapped):
    """Main status caption that forwards every Python-side setText to the overlay."""
    changed = Signal(str)

    def __init__(self, text=''):
        super().__init__()
        self.setProperty('ink', 'dim')
        self.setFont(font(13))
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setText(text)

    def setText(self, text):
        super().setText(text)
        self.changed.emit(text)


def _rgb(value):
    value = str(value or '#1b1b1e').lstrip('#')
    if len(value) != 6:
        return 27, 27, 30
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return 27, 27, 30


def alpha_values(opacity, text_fade):
    """Background is always transparent; text alpha follows only when enabled."""
    ratio = max(MIN_OPACITY, min(MAX_OPACITY, int(opacity))) / 100.0
    return max(30, min(225, round(ratio * 225))), round(ratio * 255) if text_fade else 255


def _set_exstyle(hwnd, flags, clear=0):
    """Apply exstyle bits; clear must drop them, or adjust mode stays click-through."""
    try:
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        style = (style | flags) & ~clear
        win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)
    except Exception:
        logging.warning('悬浮窗样式设置失败', exc_info=True)


def _set_owner(hwnd, owner):
    """Make the overlay an owned window of the game so it only floats above it."""
    try:
        _SetWindowLongPtr(hwnd, win32con.GWL_HWNDPARENT, int(owner) or 0)
    except Exception:
        logging.warning('悬浮窗归属窗口设置失败', exc_info=True)


def _get_owner(hwnd):
    try:
        return int(win32gui.GetWindow(hwnd, win32con.GW_OWNER) or 0)
    except Exception:
        return 0


def _place_above(hwnd, owner):
    """Insert the overlay directly above its owner in Z-order, never above other apps."""
    try:
        prev = win32gui.GetWindow(int(owner), win32con.GW_HWNDPREV)
        win32gui.SetWindowPos(hwnd, prev or win32con.HWND_TOP, 0, 0, 0, 0,
                              win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                              | win32con.SWP_NOACTIVATE)
    except Exception:
        pass


class _Body(QWidget):
    """One painted window; click-through normally, drag/resize in adjust mode."""
    moved = Signal(int, int)
    resized = Signal(int, int, int, int)

    def __init__(self, flags, opacity=DEFAULT_OPACITY, text_fade=False):
        super().__init__(None, Qt.FramelessWindowHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.setMaximumSize(MAX_WIDTH, MAX_HEIGHT)
        self.resize(DEFAULT_WIDTH, DEFAULT_HEIGHT)
        self.adjusting = False
        self._drag = None
        self._styled = False
        self._flags = flags
        self._bg = QColor(27, 27, 30, 169)
        self._ink = QColor(243, 244, 250, 255)
        self.label = QLabel(self)
        self.label.setFont(font(13))
        self.label.setTextFormat(Qt.PlainText)
        self.label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.apply_style(alpha_values(opacity, text_fade))

    def _apply_click_through(self):
        """Normal mode: click-through. Adjust mode: the window must receive clicks."""
        if self.adjusting:
            _set_exstyle(int(self.winId()), self._flags, win32con.WS_EX_TRANSPARENT)
        else:
            _set_exstyle(int(self.winId()), self._flags | win32con.WS_EX_TRANSPARENT)

    def showEvent(self, event):
        super().showEvent(event)
        self._styled = True
        self._apply_click_through()

    def apply_style(self, alphas):
        bg_alpha, ink_alpha = alphas
        c = colors()
        r, g, b = _rgb(c['base'])
        tr, tg, tb = _rgb(c['ink'])
        self._bg = QColor(255, 255, 255, 255) if self.adjusting else QColor(r, g, b, bg_alpha)
        self._ink = QColor(24, 24, 28, 255) if self.adjusting else QColor(tr, tg, tb, ink_alpha)
        self.label.setStyleSheet(f'color:rgba({self._ink.red()},{self._ink.green()},'
                                 f'{self._ink.blue()},{self._ink.alpha()}); background:transparent;')
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRect(0, 0, self.width(), self.height()), 8, 8)
        painter.fillPath(path, self._bg)
        if self.adjusting:
            pen = QColor(0, 120, 215, 220)
            painter.setPen(pen)
            painter.drawRoundedRect(QRect(0, 0, self.width() - 1, self.height() - 1), 8, 8)
            for x, y in ((4, 4), (self.width() - 9, 4), (4, self.height() - 9),
                         (self.width() - 9, self.height() - 9)):
                painter.fillRect(QRect(x, y, 5, 5), pen)
        painter.end()

    def set_adjusting(self, on):
        self.adjusting = bool(on)
        self._drag = None
        if self._styled:
            self._apply_click_through()
        self.apply_style(alpha_values(DEFAULT_OPACITY, False))

    def setText(self, text):
        text = text or ''
        self.label.setToolTip(text)
        width = max(40, self.width() - 24)
        elided = self.label.fontMetrics().elidedText(text, Qt.ElideRight, width)
        self.label.setText(elided)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.label.setGeometry(12, 0, max(40, self.width() - 24), self.height())
        self.setText(self.label.toolTip())

    def _hit(self, x, y):
        w, h = self.width(), self.height()
        left, right = x < BORDER, x >= w - BORDER
        top, bottom = y < BORDER, y >= h - BORDER
        if top and left:
            return win32con.HTTOPLEFT
        if top and right:
            return win32con.HTTOPRIGHT
        if bottom and left:
            return win32con.HTBOTTOMLEFT
        if bottom and right:
            return win32con.HTBOTTOMRIGHT
        if top:
            return win32con.HTTOP
        if bottom:
            return win32con.HTBOTTOM
        if left:
            return win32con.HTLEFT
        if right:
            return win32con.HTRIGHT
        return win32con.HTCAPTION

    def nativeEvent(self, eventType, message):
        if eventType != b'windows_generic_MSG':
            return False, 0
        try:
            msg = _MSG.from_address(int(message))
            hwnd = int(msg.hWnd)
            if msg.message == win32con.WM_NCHITTEST and self.adjusting:
                x, y = win32gui.ScreenToClient(hwnd, win32api.GetCursorPos())
                return True, self._hit(x, y)
            if self._drag is not None:
                x, y = win32api.GetCursorPos()
                hit, sx, sy, ox, oy, ow, oh = self._drag
                dx, dy = x - sx, y - sy
                if msg.message == win32con.WM_MOUSEMOVE:
                    if hit == win32con.HTCAPTION:
                        self.moved.emit(ox + dx, oy + dy)
                    else:
                        edge = _EDGE_CODES.get(hit, '')
                        nx, ny, nw, nh = ox, oy, ow, oh
                        if 'l' in edge:
                            nx, nw = ox + dx, ow - dx
                        if 'r' in edge:
                            nw = ow + dx
                        if 't' in edge:
                            ny, nh = oy + dy, oh - dy
                        if 'b' in edge:
                            nh = oh + dy
                        self.resized.emit(nx, ny, nw, nh)
                    return True, 0
                if msg.message in (win32con.WM_LBUTTONUP, win32con.WM_CANCELMODE):
                    self._drag = None
                    try:
                        win32gui.ReleaseCapture()
                    except Exception:
                        pass
                    return True, 0
            if msg.message == win32con.WM_NCLBUTTONDOWN and self.adjusting:
                hit = msg.wParam
                if hit == win32con.HTCAPTION or hit in _EDGE_CODES:
                    x, y = win32api.GetCursorPos()
                    pos = self.pos()
                    self._drag = (hit, x, y, pos.x(), pos.y(), self.width(), self.height())
                    try:
                        win32gui.SetCapture(hwnd)
                    except Exception:
                        pass
                    return True, 0
        except Exception:
            self._drag = None
        return False, 0


class OverlayController(QObject):
    """Owns the overlay window, geometry persistence and game-visibility gating."""
    def __init__(self, panel, path, *, enabled=False, opacity=DEFAULT_OPACITY, text_fade=False):
        super().__init__(panel)
        self.panel = panel
        self.path = Path(path)
        self.enabled = bool(enabled)
        self.opacity = int(opacity)
        self.text_fade = bool(text_fade)
        self.running = False
        self.text = ''
        self.game_hwnd = 0
        self.adjusting = False
        self._fullscreen_noted = False
        self._closed = False
        self._moved = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self.save_position)
        self.body = _Body(_BASE_FLAGS, opacity, text_fade)
        self.body.moved.connect(self.move_to)
        self.body.resized.connect(self.resize_to)
        self.position, self.size = self._load_geometry()
        self._place()

    def _default_geometry(self, area):
        return ((area.x() + max(0, area.width() - DEFAULT_WIDTH - 36),
                 area.y() + max(0, min(60, area.height() - DEFAULT_HEIGHT))),
                (DEFAULT_WIDTH, DEFAULT_HEIGHT))

    def _load_geometry(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf8'))
        except (OSError, ValueError):
            data = None
        area = QGuiApplication.primaryScreen().availableGeometry()
        default = self._default_geometry(area)
        if not isinstance(data, dict):
            return default
        left, top = data.get('left'), data.get('top')
        width, height = data.get('width', DEFAULT_WIDTH), data.get('height', DEFAULT_HEIGHT)
        if any(type(n) is not int or abs(n) > 1_000_000 for n in (left, top, width, height)):
            return default
        screens = {s.name(): s.availableGeometry() for s in QGuiApplication.screens()}
        area = screens.get(data.get('screen')) or area
        width = max(min(MIN_WIDTH, area.width()), min(MAX_WIDTH, area.width(), width))
        height = max(min(MIN_HEIGHT, area.height()), min(MAX_HEIGHT, area.height(), height))
        x = max(0, min(left, area.width() - width))
        y = max(0, min(top, area.height() - height))
        return (area.x() + x, area.y() + y), (width, height)

    def _place(self):
        if self.position is None:
            self.position, self.size = self._default_geometry(
                QGuiApplication.primaryScreen().availableGeometry())
        self.resize_to(*self.position, *self.size, save=False)

    def _screen_area(self, x, y):
        return (QGuiApplication.screenAt(QPoint(x, y)) or QGuiApplication.primaryScreen()).availableGeometry()

    def move_to(self, x, y, save=True):
        self.resize_to(x, y, self.size[0], self.size[1], save=save)

    def resize_to(self, x, y, width, height, save=True):
        if self._closed:
            return
        area = self._screen_area(x + max(1, width // 2), y + max(1, height // 2))
        width = max(MIN_WIDTH, min(MAX_WIDTH, area.width(), int(width)))
        height = max(MIN_HEIGHT, min(MAX_HEIGHT, area.height(), int(height)))
        x = max(area.x(), min(int(x), area.x() + area.width() - width))
        y = max(area.y(), min(int(y), area.y() + area.height() - height))
        self.position = (x, y)
        self.size = (width, height)
        self._place_windows()
        if save:
            self._moved = True
            self._save_timer.start(450)

    def _place_windows(self):
        if self.position is None or self.body is None:
            return
        x, y = self.position
        w, h = self.size
        self.body.setGeometry(x, y, w, h)
        try:
            self.body._apply_click_through()
        except Exception:
            pass

    def _attach_owner(self, game_hwnd):
        """Bind the overlay to the game window so it only floats above the game."""
        if self._closed:
            return
        try:
            hwnd = int(self.body.winId())
        except Exception:
            return
        owner = int(game_hwnd or 0)
        if owner != _get_owner(hwnd):
            _set_owner(hwnd, owner)
        linked = bool(owner and _get_owner(hwnd) == owner)
        try:
            if linked:
                _set_exstyle(hwnd, 0, win32con.WS_EX_TOPMOST)
                if self.body.isVisible():
                    _place_above(hwnd, owner)
            elif owner:
                # Cross-privilege games may refuse the owner link; keep topmost as fallback.
                _set_exstyle(hwnd, win32con.WS_EX_TOPMOST)
        except Exception:
            pass

    def save_position(self):
        if self.position is None or self._closed or not self._moved:
            return
        x, y = self.position
        w, h = self.size
        area = self._screen_area(x + w // 2, y + h // 2)
        data = dict(screen=QGuiApplication.screenAt(QPoint(x + w // 2, y + h // 2)).name(),
                    left=x - area.x(), top=y - area.y(), width=w, height=h)
        try:
            atomic_write_text(self.path, json.dumps(data))
        except OSError:
            logging.warning('未能保存悬浮窗位置', exc_info=True)

    def start_adjust(self):
        self.adjusting = True
        self.body.set_adjusting(True)
        # Editing from OK-SP must stay visible even if the game is behind OK-SP.
        self.sync()
        try:
            hwnd = int(self.body.winId())
            _set_exstyle(hwnd, win32con.WS_EX_TOPMOST)
            self.body.raise_()
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                                  win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                                  | win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
        except Exception:
            pass

    def save_adjust(self):
        self.adjusting = False
        self.body.set_adjusting(False)
        try:
            hwnd = int(self.body.winId())
            _set_exstyle(hwnd, 0, win32con.WS_EX_TOPMOST)
        except Exception:
            pass
        self._moved = True
        self._save_timer.stop()
        self.save_position()
        self.sync()

    def reset_default(self):
        self.adjusting = False
        self.body.set_adjusting(False)
        self.position, self.size = self._default_geometry(
            QGuiApplication.primaryScreen().availableGeometry())
        self._moved = True
        self._place_windows()
        self._save_timer.stop()
        self.save_position()
        self.sync()

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.sync()

    def set_opacity(self, opacity):
        self.opacity = max(MIN_OPACITY, min(MAX_OPACITY, int(opacity)))
        self.body.apply_style(alpha_values(self.opacity, self.text_fade))
        self.sync()

    def set_text_fade(self, fade):
        self.text_fade = bool(fade)
        self.body.apply_style(alpha_values(self.opacity, self.text_fade))

    def set_text(self, text):
        self.text = text or ''
        self.body.setText(self.text)

    def set_running(self, running):
        self.running = bool(running)
        self.sync()

    def _game_visible(self):
        """Game window exists and is shown; the owner link keeps other apps above us."""
        h = self.game_hwnd
        if not h:
            return False
        try:
            return bool(win32gui.IsWindowVisible(h) and not win32gui.IsIconic(h))
        except Exception:
            return False

    def _fullscreen_hint(self):
        """Note the exclusive-fullscreen limitation once when the game goes fullscreen."""
        h = self.game_hwnd
        if not h or not self.enabled or not self.running or self._fullscreen_noted:
            return
        try:
            monitor = win32api.MonitorFromWindow(h, win32con.MONITOR_DEFAULTTONEAREST)
            box = win32api.GetMonitorInfo(monitor).get('Monitor')
            rect = win32gui.GetWindowRect(h)
            if box and all(abs(rect[i] - box[i]) <= 4 for i in range(4)):
                self._fullscreen_noted = True
                self.panel.note('若全屏下看不到悬浮窗，请改用无边框全屏或窗口模式（独占全屏会遮挡桌面窗口）。')
        except Exception:
            pass

    def tick(self, game_hwnd=None):
        self.game_hwnd = game_hwnd or 0
        self._attach_owner(self.game_hwnd)
        self.sync()
        self._fullscreen_hint()

    def sync(self):
        if self._closed:
            return
        active = self.adjusting or (self.enabled and self.running and self._game_visible())
        if active:
            self.body.apply_style(alpha_values(self.opacity, self.text_fade))
            self.body.setText(self.text)
            self._place_windows()
            self.body.show()
            # Qt clears the Win32 owner on every show(); re-bind after showing.
            if not self.adjusting:
                self._attach_owner(self.game_hwnd)
            self._place_windows()
        else:
            self.body.hide()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._save_timer.stop()
        self.save_position()
        if self.body is not None:
            try:
                _set_owner(int(self.body.winId()), 0)
            except Exception:
                pass
            self.body.hide()
            self.body.close()
