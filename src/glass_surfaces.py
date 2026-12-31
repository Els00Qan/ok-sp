"""Keep Qt-owned windows in step with the shell, including transient dialogs."""
import ctypes
from functools import lru_cache
import sys
import weakref

from PySide6.QtCore import QEvent, QLibraryInfo, QLocale, QObject, Qt, QTimer, QTranslator
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCalendarWidget, QDialog, QFileDialog,
                               QMenu, QToolButton, QTreeView, QWidget)
from qfluentwidgets import FluentIcon as Icon, FluentTranslator, RoundMenu, Theme, isDarkTheme
from shiboken6 import isValid

import glass_fluent
import glass_styles
import liquid_glass
import i18n


@lru_cache(maxsize=1)
def _set_window_attribute():
    # The shared windll handle may have a signature from another integration.
    setter = ctypes.WinDLL('dwmapi').DwmSetWindowAttribute
    setter.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32)
    setter.restype = ctypes.c_long
    return setter


def _caption(window, scene):
    """Tint the normal Windows caption. Leave resizing, system buttons and focus to Qt."""
    if (sys.platform != 'win32' or QApplication.platformName() != 'windows'
            or window.testAttribute(Qt.WA_DontShowOnScreen)
            or not window.testAttribute(Qt.WA_WState_Created)
            or window.windowFlags() & Qt.FramelessWindowHint):
        return
    try:
        hwnd = ctypes.c_void_p(int(window.winId()))
        dwm = _set_window_attribute()
        dark = ctypes.c_int(bool(scene and scene.dark))
        dwm(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        if sys.getwindowsversion().build >= 22000:
            # COLORREF uses BBGGRR. Reset to DWMWA_COLOR_DEFAULT for classic.
            color = 0xffffffff
            if scene:
                tint = QColor(glass_styles.tokens(scene.dark)['top'])
                color = tint.red() | (tint.green() << 8) | (tint.blue() << 16)
            tint = ctypes.c_uint32(color)
            dwm(hwnd, 35, ctypes.byref(tint), ctypes.sizeof(tint))
    except (OSError, AttributeError):
        pass  # Caption color is optional on older Windows builds.


def _palette(widget, dark):
    colors = glass_styles.tokens(dark)
    palette = QPalette(widget.palette())
    for role, name in ((QPalette.Window, 'base'), (QPalette.WindowText, 'ink'),
                       (QPalette.Text, 'ink'), (QPalette.ButtonText, 'ink'),
                       (QPalette.Button, 'button'), (QPalette.Base, 'surface'),
                       (QPalette.AlternateBase, 'third'), (QPalette.Link, 'accent'),
                       (QPalette.PlaceholderText, 'dim'), (QPalette.Highlight, 'selected'),
                       (QPalette.ToolTipBase, 'surface'), (QPalette.ToolTipText, 'ink')):
        palette.setColor(role, QColor(colors[name]))
    palette.setColor(QPalette.HighlightedText, Qt.white)
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        palette.setColor(QPalette.Disabled, role, QColor(colors['disabled']))
    widget.setPalette(palette)


class _DialogWash(QObject):
    """Reuse the shell's cooled glass artwork without sampling other windows."""

    def eventFilter(self, window, event):
        if event.type() == QEvent.Paint:
            scene = window.property('_spScene')
            if scene:
                with QPainter(window) as painter:
                    painter.setRenderHint(QPainter.SmoothPixmapTransform)
                    painter.setOpacity(.46 if scene.dark else .49)
                    painter.drawImage(window.rect(), scene.image())
        return False


def _file_picker(window, scene):
    """Retain Qt's chooser, directory model, native validation and button roles."""
    if not window.findChild(QWidget, 'lookInCombo'):
        return
    if scene:
        size = window.screen().availableGeometry()
        window.setMinimumWidth(min(832, max(380, size.width() - 48)))
        sidebar = window.findChild(QWidget, 'sidebar')
        if sidebar is not None:
            sidebar.setMinimumWidth(146)
        if i18n.get_language() == 'zh_CN':
            label = '保存到' if window.acceptMode() == QFileDialog.AcceptSave else '查找位置'
            window.setLabelText(QFileDialog.LookIn, label)
            window.setLabelText(QFileDialog.FileType, '文件类型')
        theme = Theme.DARK if scene.dark else Theme.LIGHT
    for name, icon in (('backButton', Icon.LEFT_ARROW), ('forwardButton', Icon.RIGHT_ARROW),
                       ('toParentButton', Icon.UP), ('newFolderButton', Icon.FOLDER_ADD),
                       ('listModeButton', Icon.TILES), ('detailModeButton', Icon.MENU)):
        button = window.findChild(QToolButton, name)
        if not button:
            continue
        if button.property('_spOriginalIcon') is None:
            button.setProperty('_spOriginalIcon', button.icon())
        button.setIcon(icon.icon(theme) if scene else button.property('_spOriginalIcon'))


def _fit_file_picker(window):
    # QFileDialog can restore a window that was sized for a different monitor.
    # Clamp only on open so the user may still resize or maximize it afterwards.
    if not window.isMaximized() and not window.isFullScreen():
        area = window.screen().availableGeometry()
        width = min(window.width(), max(window.minimumWidth(), area.width() - 32))
        height = min(window.height(), max(window.minimumSizeHint().height(), area.height() - 64))
        if width != window.width() or height != window.height():
            window.resize(width, height)

    # QFileDialog restores saved column widths between polish and show. Ensure
    # file sizes and dates fit once, then leave interactive resizing alone.
    tree = window.findChild(QTreeView, 'treeView')
    if tree is None or tree.property('_spColumnWidths'):
        return
    header = tree.header()
    for column, width in enumerate((218, 94, 134, 154)):
        if column < header.count() and not header.isSectionHidden(column):
            if header.sectionSize(column) < width:
                header.resizeSection(column, width)
    tree.setProperty('_spColumnWidths', True)


def _place_dialog(window):
    """A centered dialog can lose its frame when the parent hugs a screen edge."""
    if not window.isVisible() or window.isMaximized() or window.isFullScreen():
        return
    area = window.screen().availableGeometry()
    frame = window.frameGeometry()
    if area.contains(frame):
        return
    # QWidget.move() takes the position of the outer frame for top-level windows.
    x = max(area.left(), min(frame.left(), area.right() - frame.width() + 1))
    y = max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1))
    window.move(x, y)


def _style(window, scene, dialog):
    dark = scene.dark if scene else isDarkTheme()
    # Qt recreates Python wrappers for C++-owned menus and dialogs. Store
    # reversible styles on the actual QObject so repeat opens cannot append QSS.
    key = 1 + int(dark) + 2 * bool(scene)
    previous = window.property('_spSurfaceKey')
    if dialog:
        window._glass = scene
        window.setProperty('_spScene', scene)
    if previous == key:
        if dialog:
            # Fluent resets its own styles even on a same-color theme change.
            glass_fluent.apply(window)
        return
    if previous is None:
        window.setProperty('_spOriginalQss', window.styleSheet())
        window.setProperty('_spOriginalPalette', QPalette(window.palette()))
        if dialog:
            window.installEventFilter(_DialogWash(window))
    window.setProperty('_spSurfaceKey', key)
    original = window.property('_spOriginalQss')
    if scene:
        _palette(window, dark)
    else:
        window.setPalette(window.property('_spOriginalPalette'))
    if not dialog:
        window.setStyleSheet(original + (glass_styles.flyout(dark) if scene else ''))
        return

    # A QDialog is itself the window seen by custom buttons, even with a parent.
    import panel_kit
    custom = getattr(window, 'glass_style', None)
    suffix = custom(dark, bool(scene)) if custom else original
    if scene:
        colors = panel_kit.DARK if dark else panel_kit.LIGHT
        style = (panel_kit.stylesheet(colors) + liquid_glass.stylesheet(dark)
                 + glass_styles.dialog(dark) + glass_styles.fields(dark))
    else:
        colors = panel_kit.DARK if dark else panel_kit.LIGHT
        style = '#gameLauncher, #serverSettings {background:%(canvas)s}' % colors
    window.setStyleSheet(style + suffix)
    if isinstance(window, QFileDialog):
        _file_picker(window, scene)
    glass_fluent.apply(window)
    for button in window.findChildren(panel_kit.Button):
        button.refresh()
    window.update()


def _surface(obj):
    if isinstance(obj, QDialog):
        return 'dialog'
    if isinstance(obj, QMenu):
        if isinstance(obj, RoundMenu):
            return None
        parent = obj.parentWidget()
        while parent is not None:
            if isinstance(parent, QCalendarWidget):
                return None  # schedule_calendar owns its calendar and month picker.
            parent = parent.parentWidget()
        return 'menu'
    if isinstance(obj, QAbstractItemView) and obj.windowType() == Qt.Popup:
        return 'completion'
    if obj.metaObject().className() == 'QTipLabel':
        return 'tooltip'
    if obj.metaObject().className() == 'QComboBoxPrivateContainer':
        return 'popup'
    return None


def _dismiss_detached_popup(owner):
    # Qt positions its calendar and combo menus in screen coordinates once.
    # Close the transient stack, never an independent dialog or another owner.
    popup = QApplication.activePopupWidget()
    menus = []
    while popup is not None and popup.windowType() == Qt.Popup:
        if popup is getattr(owner, 'window_panel', None):
            break  # This panel follows its own anchor and keeps its scroll offset.
        menus.append(popup)
        parent = popup.parentWidget()
        popup = parent.window() if parent is not None else None
    if popup is not None and (popup is owner or popup is getattr(owner, 'window_panel', None)):
        for menu in menus:
            if isValid(menu) and menu.isVisible():
                menu.close()


class _Surfaces(QObject):
    """One observer per QApplication. Never consume events or retain transient windows."""

    def __init__(self, app, enabled):
        super().__init__(app)
        self.current = None
        self.startup = liquid_glass.Scene(isDarkTheme()) if enabled else None
        self.native_disabled = app.testAttribute(Qt.AA_DontUseNativeDialogs)
        self.file_dialogs(enabled)
        self.translators = []
        self.locale = None
        self.translate()
        i18n.on_change(self.translate)

    def translate(self):
        # Keep file choosers, prompts and edit menus in the selected UI language.
        locale = i18n.get_language()
        if locale == self.locale:
            return
        app = self.parent()
        self.locale = locale
        for translator in self.translators:
            app.removeTranslator(translator)
        self.translators.clear()
        if locale == 'zh_CN':
            qt = QTranslator()
            qt.load('qtbase_zh_CN', QLibraryInfo.path(QLibraryInfo.TranslationsPath))
            for translator in (qt, FluentTranslator(QLocale(locale))):
                if not translator.isEmpty() and app.installTranslator(translator):
                    self.translators.append(translator)

    def file_dialogs(self, enabled):
        # Static open/save calls should use the same Qt palette and styles.
        QApplication.setAttribute(Qt.AA_DontUseNativeDialogs, self.native_disabled or enabled)

    def scene_for(self, obj):
        parent = obj.parentWidget()
        while parent is not None:
            if getattr(parent, '_sp_shell', False):
                return parent._glass
            parent = parent.parentWidget()
        root = self.current and self.current()
        return root._glass if root is not None and isValid(root) else self.startup

    def refresh(self, obj, kind, showing):
        scene = self.scene_for(obj)
        if (scene is None and obj.property('_spSurfaceKey') is None
                and not hasattr(obj, 'glass_style')
                and obj.objectName() not in ('gameLauncher', 'serverSettings')):
            return
        if kind != 'dialog' and scene and not obj.testAttribute(Qt.WA_WState_Created):
            obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
            obj.setAttribute(Qt.WA_TranslucentBackground)
        if kind == 'tooltip':
            # Qt replaces a tip's stylesheet at show time. Its owner supplies
            # the QToolTip rule, or the platform keeps its native fallback.
            return
        if kind == 'completion':
            obj.setProperty('completionPopup', bool(scene))
            obj.setAttribute(Qt.WA_StyledBackground, bool(scene))
        _style(obj, scene, kind == 'dialog')
        if kind == 'completion':
            obj.style().unpolish(obj)
            obj.style().polish(obj)
        if kind == 'dialog' and showing:
            _caption(obj, scene)

    def eventFilter(self, obj, event):
        event_type = event.type()
        if event_type in (QEvent.Move, QEvent.Resize) and isinstance(obj, QWidget) and obj.isWindow():
            if obj.windowType() != Qt.Popup:
                _dismiss_detached_popup(obj)
            return False
        if event_type not in (QEvent.Show, QEvent.Polish):
            return False
        if event_type == QEvent.Show:
            glass_fluent.on_show(obj)
        if isinstance(obj, QWidget) and obj.isWindow():
            kind = _surface(obj)
            if kind:
                opening = event_type == QEvent.Show
                self.refresh(obj, kind, opening)
                if opening and kind == 'dialog' and getattr(obj, '_glass', None):
                    if isinstance(obj, QFileDialog):
                        _fit_file_picker(obj)
                    # QDialog.exec() may center a native frame after the Show
                    # event. Respect that position before correcting its edges.
                    QTimer.singleShot(0, obj, lambda: _place_dialog(obj))
        return False


def install(enabled=True):
    """Install after QApplication creation, before any startup question."""
    app = QApplication.instance()
    if not hasattr(app, '_sp_surfaces'):
        app._sp_surfaces = _Surfaces(app, enabled)
        app.installEventFilter(app._sp_surfaces)
    return app._sp_surfaces


def apply(root):
    """Reapply on theme changes, including dialogs that are already open."""
    surfaces = install(root._glass is not None)
    root._sp_shell = True
    surfaces.current = weakref.ref(root)
    surfaces.file_dialogs(root._glass is not None)
    glass_fluent.apply(root)
    for window in QApplication.topLevelWidgets():
        if window is not root and (window.isVisible() or window.property('_spSurfaceKey') is not None):
            kind = _surface(window)
            if kind:
                surfaces.refresh(window, kind, window.isVisible())
