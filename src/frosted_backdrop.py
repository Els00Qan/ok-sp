"""Acrylic for the assistant's own Windows client area, never the game or overlay."""
import ctypes
import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication


def _available():
    if sys.platform != 'win32' or QGuiApplication.platformName() != 'windows':
        return False
    if sys.getwindowsversion().build < 17134:
        return False
    import winreg
    from qframelesswindow.utils.win32_utils import isCompositionEnabled

    if not isCompositionEnabled():
        return False
    # Keep the parent alive while reading the borrowed QAccessibilityHints.
    hints = QGuiApplication.styleHints()
    if hints.accessibility().contrastPreference() == Qt.ContrastPreference.HighContrast:
        return False
    key = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as settings:
            value, _ = winreg.QueryValueEx(settings, 'EnableTransparency')
            return value == 1
    except FileNotFoundError:
        # A fresh Windows profile can still have the system default.
        return True


def _apply(effect, hwnd, dark):
    # Use the pinned frameless backend's typed APIs. Its setAcrylicEffect
    # wrapper discards the result, but we need it before painting with alpha.
    from qframelesswindow.windows.c_structures import (
        ACCENT_POLICY, ACCENT_STATE, DWM_BLURBEHIND, WINDOWCOMPOSITIONATTRIB,
        WINDOWCOMPOSITIONATTRIBDATA,
    )

    blur = DWM_BLURBEHIND(1, True, 0, False)
    if effect.DwmEnableBlurBehindWindow(hwnd, ctypes.byref(blur)) != 0:
        return False
    # Native accent colors are AABBGGRR. Qt adds a faint blue wash above this.
    tint = 0x8C28180E if dark else 0x9AFFF7F0
    accent = ACCENT_POLICY(ACCENT_STATE.ACCENT_ENABLE_ACRYLICBLURBEHIND.value, 0, tint, 0)
    data = WINDOWCOMPOSITIONATTRIBDATA(WINDOWCOMPOSITIONATTRIB.WCA_ACCENT_POLICY.value,
                                      ctypes.pointer(accent), ctypes.sizeof(accent))
    return bool(effect.SetWindowCompositionAttribute(hwnd, ctypes.byref(data)))


def _sync_caption(window, hwnd, hide):
    """Keep native sizing and system commands, with just the Qt caption on glass."""
    import win32con as wc
    import win32gui

    # FramelessWindow adds WS_CAPTION together with its resizing/animation
    # styles. Acrylic exposes those native glyphs *behind* the Qt buttons.
    # Restore only the bits we removed, and only on the same HWND.
    saved = getattr(window, '_frost_caption', None)
    if not hide and (not saved or saved[0] != hwnd):
        return
    try:
        style = win32gui.GetWindowLong(hwnd, wc.GWL_STYLE)
        if hide:
            if not style & wc.WS_CAPTION:
                return
            window._frost_caption = (hwnd, style & wc.WS_CAPTION)
            updated = style & ~wc.WS_CAPTION
        else:
            updated = style | saved[1]
        if style != updated:
            win32gui.SetWindowLong(hwnd, wc.GWL_STYLE, updated)
            win32gui.SetWindowPos(hwnd, None, 0, 0, 0, 0, wc.SWP_FRAMECHANGED | wc.SWP_NOACTIVATE |
                                  wc.SWP_NOZORDER | wc.SWP_NOMOVE | wc.SWP_NOSIZE)
        if not hide:
            window._frost_caption = None
    except win32gui.error as exc:
        raise OSError('Could not update the assistant caption') from exc


def configure(window, enabled, dark, was_active):
    """A failed or unavailable compositor must always leave an opaque fallback."""
    if not (enabled or was_active):
        return False
    attempted = False
    try:
        if (enabled and window.isVisible() and not window.testAttribute(Qt.WA_DontShowOnScreen)
                and _available()):
            attempted = True
            hwnd = int(window.winId())
            if _apply(window.windowEffect, hwnd, dark):
                _sync_caption(window, hwnd, True)
                return True
    except (AttributeError, ImportError, OSError, RuntimeError, ctypes.ArgumentError):
        logging.debug('Windows acrylic unavailable', exc_info=True)
    if attempted or was_active:
        try:
            effect, hwnd = window.windowEffect, int(window.winId())
            effect.removeBackgroundEffect(hwnd)
            effect.disableBlurBehindWindow(hwnd)
            effect.addShadowEffect(hwnd)
            _sync_caption(window, hwnd, False)
        except (AttributeError, OSError, RuntimeError, ctypes.ArgumentError):
            logging.debug('Windows acrylic cleanup failed', exc_info=True)
    return False
