"""Glass surfaces for Fluent controls that own their own Qt stylesheets."""
from functools import lru_cache

from qfluentwidgets import (CheckBox, ComboBox, DoubleSpinBox, LineEdit, LineEditButton,
                            ListView, ListWidget, RadioButton, RoundMenu, SpinBox)
from qfluentwidgets.components.widgets.spin_box import SpinButton


_CONTROLS = (ComboBox, SpinBox, DoubleSpinBox, LineEdit, ListWidget, ListView,
             CheckBox, RadioButton, SpinButton, LineEditButton, RoundMenu)
_ACCENT = ('#0868c7', '#83d8ff')
_INK = ('#122544', '#f2f7ff')


@lru_cache(maxsize=4)
def _sheets(dark, frosted):
    ink, accent = _INK[dark], _ACCENT[dark]
    if dark:
        top, base = ('#c42b4364', '#ba192b49') if frosted else ('#52a3c9f3', '#3082aade')
        edge, shine, muted = '#489bc6f8', '#81dfedff', '#a9bbd4'
        hover, pressed, focus = '#706a9ed9', '#583d78b8', '#e61a3151'
        menu_top, menu_base, menu_edge = '#293f62', '#142442', '#6788b0'
        active, inset, veil = '#456a9f', '#47051128', '#1296c6ff'
    else:
        top, base = ('#faffffff', '#dcdfedff') if frosted else ('#e6ffffff', '#94dfebff')
        edge, shine, muted = '#535680b0', '#ffffff', '#586c85'
        hover, pressed, focus = '#c1dceeff', '#adbbdaff', '#f9ffffff'
        menu_top, menu_base, menu_edge = '#ffffff', '#e6effd', '#acbfdb'
        active, inset, veil = '#c2ddff', '#79ffffff', '#b7ffffff'
    surface = f'qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {top},stop:1 {base})'
    menu = f'qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {menu_top},stop:1 {menu_base})'
    field = f"""
        ComboBox, SpinBox, DoubleSpinBox, LineEdit {{
            color:{ink}; background:{surface}; border:1px solid {edge};
            border-top-color:{shine}; border-radius:11px;
            placeholder-text-color:{muted}; selection-background-color:#0868c7; selection-color:white}}
        ComboBox:hover, SpinBox:hover, DoubleSpinBox:hover, LineEdit:hover {{
            background:{hover}; border-color:{shine}}}
        ComboBox:pressed {{background:{pressed}; color:{ink}}}
        ComboBox:focus, SpinBox[transparent]:focus, DoubleSpinBox[transparent]:focus,
        LineEdit[transparent]:focus {{background:{focus}; border-color:{accent}}}
        ComboBox[isPlaceholderText=true] {{color:{muted}}}
        ComboBox:disabled, SpinBox:disabled, DoubleSpinBox:disabled, LineEdit:disabled {{
            color:{muted}; background:{inset}; border-color:{edge}}}
    """
    tool = f"""
        SpinButton, #lineEditButton {{border-radius:8px; background:transparent}}
        SpinButton:hover, #lineEditButton:hover {{background:{hover}}}
        SpinButton:pressed, #lineEditButton:pressed {{background:{pressed}}}
    """
    listing = f"""
        ListWidget, ListView {{color:{ink}; border:1px solid {edge};
            background:qlineargradient(x1:0,y1:0,x2:0.3,y2:1,stop:0 {veil},stop:1 {inset});
            border-top-color:{shine}; border-radius:13px; padding-left:3px; padding-right:3px}}
        ListWidget:focus, ListView:focus {{border-color:{accent}}}
        ListWidget::item:selected, ListView::item:selected {{background:#242d8edf; border-radius:8px}}
    """
    check = f"""
        CheckBox {{color:{ink}}}
        CheckBox:focus {{color:{accent}}}
        CheckBox:disabled {{color:{muted}}}
        CheckBox::indicator:unchecked:enabled {{background:{surface}; border-top-color:{shine}}}
    """
    popup = f"""
        RoundMenu {{background:transparent; border:none}}
        MenuActionListWidget {{background:{menu}; color:{ink}; border:1px solid {menu_edge};
            border-top-color:{shine}; border-radius:14px}}
        MenuActionListWidget::item {{color:{ink}; border-radius:8px}}
        MenuActionListWidget::item:hover {{background:{hover}}}
        MenuActionListWidget::item:selected, MenuActionListWidget::item:selected:active {{
            background:{active}; color:{ink}}}
        MenuActionListWidget::item:disabled {{color:{muted}; background:transparent}}
    """
    return {ComboBox: field, SpinBox: field, DoubleSpinBox: field, LineEdit: field,
            ListWidget: listing, ListView: listing, SpinButton: tool, LineEditButton: tool,
            CheckBox: check, RadioButton: '', RoundMenu: popup}


def _indicator(widget, enabled):
    # Fluent draws these parts itself, outside the stylesheet engine.
    if isinstance(widget, RadioButton):
        target, key, setter = widget, 'IndicatorColor', widget.setIndicatorColor
    elif isinstance(widget, (SpinBox, DoubleSpinBox, LineEdit)):
        target, key, setter = widget, 'FocusedBorderColor', widget.setCustomFocusedBorderColor
    elif isinstance(widget, (CheckBox, ListView, ListWidget)):
        target = widget if isinstance(widget, CheckBox) else widget.delegate
        if not hasattr(target, 'lightCheckedColor'):
            return
        key, setter = 'CheckedColor', widget.setCheckedColor
    else:
        return
    previous = getattr(widget, '_sp_fluent_colors', None)
    if enabled and previous is None:
        colors = (getattr(target, 'light' + key), getattr(target, 'dark' + key))
        if isinstance(widget, RadioButton):
            colors += (widget.lightTextColor, widget.darkTextColor)
            widget.setTextColor(*_INK)
        widget._sp_fluent_colors = colors
        # The stock 5px-radius focus underline would protrude past the new
        # corners. The QSS focus ring replaces it. Error borders still win.
        if key == 'FocusedBorderColor':
            setter('transparent', 'transparent')
        else:
            setter(*_ACCENT)
    elif not enabled and previous is not None:
        setter(*previous[:2])
        if isinstance(widget, RadioButton):
            widget.setTextColor(*previous[2:])
        del widget._sp_fluent_colors


def _style(widget, scene):
    # Fluent rebuilds its own QSS on theme changes. Keep a removable suffix
    # rather than registering additional sources on every refresh.
    previous = getattr(widget, '_sp_fluent_qss', '')
    if scene is None and not previous and not hasattr(widget, '_sp_fluent_colors'):
        return
    suffix = ''
    if scene is not None:
        sheets = _sheets(scene.dark, scene.frosted)
        suffix = sheets.get(type(widget))
        if suffix is None:  # A subclass such as PasswordLineEdit.
            suffix = next(sheet for cls, sheet in sheets.items() if isinstance(widget, cls))
    if previous or suffix:
        current = widget.styleSheet()
        if previous == suffix and current.endswith(suffix):
            return
        base = current.replace(previous, '', 1) if previous else current
        if current != base + suffix:
            widget.setStyleSheet(base + suffix)
        if suffix:
            widget._sp_fluent_qss = suffix
        else:
            del widget._sp_fluent_qss
    _indicator(widget, scene is not None)


def _owner(widget):
    # ComboBoxMenu and the text-edit menus have a separate Qt.Popup window.
    window = widget.window()
    while isinstance(window, RoundMenu):
        anchor = window.parentWidget() or getattr(window, 'lineEdit', None)
        if anchor is None:
            return None
        window = anchor.window()
    return window


def on_show(widget):
    # Shared with glass_surfaces so high-frequency paint/input events only
    # cross one application-wide Python filter.
    if isinstance(widget, _CONTROLS):
        root = _owner(widget)
        _style(widget, root._glass if getattr(root, '_sp_fluent_root', False) else None)


def apply(root):
    """Update one shell or dialog. None as its scene restores Fluent's own look."""
    root._sp_fluent_root = True
    for cls in _CONTROLS:
        for widget in root.findChildren(cls):
            if _owner(widget) is root:
                _style(widget, root._glass)
