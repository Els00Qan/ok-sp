"""Glass tokens and selectors for standard Qt controls, separate from Fluent's own QSS."""
from functools import lru_cache

from qfluentwidgets import FluentIcon as Icon, Theme
from qfluentwidgets.components.widgets.spin_box import SpinIcon


@lru_cache(maxsize=2)
def tokens(dark):
    theme = Theme.DARK if dark else Theme.LIGHT
    icons = dict(down=Icon.CHEVRON_DOWN_MED.path(theme), up=SpinIcon.UP.path(theme),
                 lower=SpinIcon.DOWN.path(theme),
                 check=Icon.ACCEPT_MEDIUM.path(Theme.DARK))
    if dark:
        return dict(icons, ink='#f0f6ff', dim='#c1d1e7', disabled='#97abc8', accent='#75ccff',
                    line='rgba(178,209,250,62)', shine='rgba(219,239,255,112)',
                    field='rgba(8,19,41,106)', chip='rgba(188,219,255,22)',
                    well='rgba(7,16,38,72)', hover='rgba(133,192,255,46)',
                    selected='#145ca2', edge='#49678c', button='#415573', base='#19273f',
                    top='#324867', bottom='#202942', surface='#1d2c47', track='#334968',
                    third='#202e4c', rim='#5c7699')
    return dict(icons, ink='#102749', dim='#405879', disabled='#647896', accent='#126bc6',
                line='rgba(63,98,153,62)', shine='rgba(255,255,255,235)',
                field='rgba(255,255,255,164)', chip='rgba(91,139,204,23)',
                well='rgba(128,166,225,29)', hover='rgba(59,146,247,37)',
                selected='#1167c9', edge='#bfd1e9', button='#ffffff', base='#edf4fe',
                top='#dcecff', bottom='#e6ecfd', surface='#f6faff', track='#d4e4f7',
                third='#f9fbff', rim='#ccdff6')


@lru_cache(maxsize=2)
def fields(dark):
    # .QLineEdit matches an exact Qt class. The internal editor in a spin
    # control and qfluentwidgets' own fields must not get a second outline.
    return """
    QToolTip {color:%(ink)s; background:%(surface)s; border:1px solid %(edge)s;
              border-top-color:%(shine)s; border-radius:9px; padding:4px 8px}
    QFrame#taskSection {background:%(chip)s; border:1px solid %(line)s;
                         border-top-color:%(shine)s; border-radius:13px}
    QLabel[preview="true"] {
        background:qlineargradient(x1:0,y1:0,x2:0.8,y2:1,stop:0 %(well)s,stop:1 %(chip)s);
        color:%(dim)s; border:1px solid %(line)s; border-top-color:%(shine)s; border-radius:13px}
    QLineEdit[automation="true"], QDateTimeEdit[automation="true"], .QPlainTextEdit {
        background:%(field)s; color:%(ink)s; border:1px solid %(line)s;
        border-top-color:%(shine)s; border-radius:10px;
        selection-background-color:%(selected)s; selection-color:white}
    .QPlainTextEdit {padding:6px 9px; border-radius:13px}
    QLineEdit[automation="true"]:hover, QDateTimeEdit[automation="true"]:hover,
    .QPlainTextEdit:hover {border-color:%(rim)s}
    QLineEdit[automation="true"]:focus, QDateTimeEdit[automation="true"]:focus,
    .QPlainTextEdit:focus {border-color:%(accent)s}
    QLineEdit[automation="true"]:disabled, QDateTimeEdit[automation="true"]:disabled,
    .QPlainTextEdit:disabled {color:%(disabled)s; background:%(chip)s}
    """ % tokens(dark)


@lru_cache(maxsize=2)
def dialog(dark):
    # Top-level dialogs have their own backing store. Give it an opaque
    # base and put translucent layers above it even on non-composited displays.
    return """
    QDialog {
        color:%(ink)s;
        background:qlineargradient(x1:0,y1:0,x2:0.92,y2:1,
            stop:0 %(top)s,stop:0.42 %(base)s,stop:0.76 %(third)s,stop:1 %(bottom)s)}
    .QLabel, .Wrapped {color:%(ink)s; background:transparent}
    .QLabel#title {font-size:20px; font-weight:600}
    .QLabel#dim, .QLabel#diff, .Wrapped#diff, .QLabel#qt_msgbox_informativelabel {color:%(dim)s}
    .QLabel:disabled, .Wrapped:disabled, .QCheckBox:disabled {color:%(disabled)s}
    .QLineEdit, .QTimeEdit, .QComboBox, QInputDialog QSpinBox, QInputDialog QDoubleSpinBox {
        color:%(ink)s; background:%(field)s; border:1px solid %(line)s;
        border-top-color:%(shine)s; border-radius:10px; padding:5px 9px; min-height:20px;
        selection-background-color:%(selected)s; selection-color:white}
    .QLineEdit#qt_spinbox_lineedit, .QComboBox .QLineEdit {
        background:transparent; border:none; padding:0px; min-height:0px}
    .QLineEdit:hover, .QComboBox:hover, .QTimeEdit:hover {border-color:%(rim)s}
    .QLineEdit:focus, .QComboBox:focus, .QTimeEdit:focus {border-color:%(accent)s}
    .QLineEdit:disabled, .QComboBox:disabled, .QTimeEdit:disabled {
        color:%(disabled)s; background:%(chip)s}
    .QTimeEdit {padding-right:25px}
    .QTimeEdit::up-button {width:22px; right:3px; background:transparent; border:none;
        subcontrol-origin:padding; subcontrol-position:top right; top:1px}
    .QTimeEdit::down-button {width:22px; right:3px; background:transparent; border:none;
        subcontrol-origin:padding; subcontrol-position:bottom right; bottom:1px}
    .QTimeEdit::up-arrow {image:url(%(up)s); width:11px; height:11px}
    .QTimeEdit::down-arrow {image:url(%(lower)s); width:11px; height:11px}
    .QComboBox {padding-right:26px}
    QFileDialog .QComboBox {min-width:44px}
    .QComboBox::drop-down {background:transparent; border:none; width:25px}
    .QComboBox::down-arrow {image:url(%(down)s); width:12px; height:12px}
    .QPushButton {
        color:%(ink)s; border:1px solid %(line)s; border-top-color:%(shine)s; border-radius:16px;
        background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 %(button)s,stop:1 %(chip)s);
        min-height:22px; padding:5px 15px}
    .QPushButton:hover, .QPushButton:focus {border-color:%(accent)s; background:%(hover)s}
    .QPushButton:pressed {background:%(chip)s}
    .QPushButton:default {
        background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #1782f5,stop:1 #075bcc);
        color:white; border-color:#358bf3; border-top-color:#99d8ff}
    .QPushButton:default:hover {background:#1379e8}
    .QPushButton:default:pressed {background:#0558b9}
    .QPushButton:disabled {background:%(chip)s; color:%(disabled)s; border-color:%(line)s}
    .QCheckBox {background:transparent; color:%(ink)s; spacing:8px}
    .QCheckBox::indicator {width:17px; height:17px; border:1px solid %(rim)s;
                           border-radius:6px; background:%(field)s}
    .QCheckBox::indicator:hover, .QCheckBox::indicator:focus {border-color:%(accent)s}
    .QCheckBox::indicator:checked {image:url(%(check)s); background:#126cd8; border-color:#338df0}
    .QCheckBox::indicator:disabled {border-color:%(line)s; background:%(track)s}
    .QGroupBox {background:%(chip)s; border:1px solid %(line)s; border-radius:14px;
                color:%(ink)s; padding-top:13px; margin-top:12px}
    .QGroupBox::title {subcontrol-origin:margin; left:10px; padding:0px 6px}
    .QProgressBar {border:1px solid %(line)s; background:%(track)s; border-radius:5px;
                   text-align:center; color:%(ink)s}
    .QProgressBar::chunk {border-radius:5px;
        background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1677ed,stop:1 #36bbee)}
    .QListWidget, .QTableWidget, QFileDialog QTreeView, QFileDialog QListView {
        border:1px solid %(line)s; border-top-color:%(shine)s; border-radius:13px;
        background:%(field)s; color:%(ink)s; outline:none;
        alternate-background-color:%(chip)s; selection-background-color:%(selected)s;
        selection-color:white; gridline-color:%(line)s}
    .QListWidget {padding:5px}
    .QListWidget::item {padding:8px 7px; border-radius:8px}
    .QListWidget::item:hover, .QTableWidget::item:hover {background:%(hover)s}
    .QListWidget::item:selected, .QTableWidget::item:selected {
        background:%(selected)s; color:white}
    QHeaderView {background:transparent; border:none; color:%(ink)s}
    QHeaderView::section, QTableCornerButton::section {
        background:%(chip)s; color:%(ink)s; border:none; border-bottom:1px solid %(line)s;
        padding:6px; font-weight:600}
    QDialog QScrollBar:vertical {width:10px; margin:2px; background:transparent}
    QDialog QScrollBar:horizontal {height:10px; margin:2px; background:transparent}
    QDialog QScrollBar::handle {background:%(rim)s; border-radius:3px;
                               min-height:24px; min-width:24px}
    QDialog QScrollBar::handle:hover {background:%(accent)s}
    QDialog QScrollBar::add-line {height:0px; width:0px}
    QDialog QScrollBar::sub-line {height:0px; width:0px}
    QDialog QScrollBar::add-page {background:transparent}
    QDialog QScrollBar::sub-page {background:transparent}
    QFileDialog QToolButton {border:none; border-radius:8px; background:transparent; padding:6px}
    QFileDialog #sidebar {border-radius:10px; border:1px solid %(line)s; background:%(well)s}
    QFileDialog #sidebar::item {padding:5px; border-radius:7px}
    QFileDialog #sidebar::item:selected {background:%(selected)s; color:white}
    QFileDialog QToolButton:hover, QFileDialog QToolButton:checked {background:%(hover)s}
    QFileDialog QSplitter::handle {background:transparent}
    """ % tokens(dark)


@lru_cache(maxsize=2)
def flyout(dark):
    return """
    QMenu, QAbstractItemView[completionPopup="true"] {
        color:%(ink)s; background:%(surface)s; border:1px solid %(edge)s;
        border-top-color:%(shine)s; border-radius:12px; padding:5px}
    QComboBoxPrivateContainer {
        background:transparent; border:none; padding:0px}
    QMenu::item {padding:6px 24px; border-radius:7px}
    QMenu::item:disabled {color:%(disabled)s}
    QMenu::separator {height:1px; background:%(line)s; margin:4px 8px}
    QComboBoxPrivateContainer QAbstractItemView {
        color:%(ink)s; background:%(surface)s; border:1px solid %(edge)s;
        border-top-color:%(shine)s; border-radius:12px; padding:5px; outline:none;
        selection-color:white; selection-background-color:%(selected)s}
    QComboBoxPrivateContainer QAbstractItemView::item {border-radius:6px; padding:4px}
    QMenu::item:selected, QAbstractItemView[completionPopup="true"]::item:selected,
    QComboBoxPrivateContainer QAbstractItemView::item:selected {
        color:white; background:%(selected)s}
    """ % tokens(dark)
