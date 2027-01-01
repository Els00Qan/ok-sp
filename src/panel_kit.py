"""Small Qt components shared by the OK-SP sidebar, toolbar and task browser."""
from enum import Enum
import liquid_glass
import glass_styles
import glass_surfaces
import frosted_backdrop
import i18n
from PySide6.QtCore import Qt, QSize, QRectF, QEvent, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap, QIcon, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QStackedWidget, QVBoxLayout, QWidget)
from qfluentwidgets import (FluentIcon as Icon, ScrollArea, SwitchButton, isDarkTheme)
from qframelesswindow import FramelessWindow

DARK = dict(base='#1b1b1e', title='#27272c', canvas='#121219', panel='#17171e',
            inset='#1d1d26', chip='#24242e', edge='#2a2a34', ink='#f3f4fa', dim='#a3a4b3',
            hover='#25252e', selected='#15283a', border='#20486b', blue='#60b9ff',
            manual='#9ccaff', trigger='#f5a2b8', mint='#88e0d1', gold='#e9c781',
            lilac='#cab6ff', gray='#888b97', danger='#ff888e', navon='#2b2b2f', navline='#434349')
LIGHT = dict(base='#f3f4f7', title='#ebedf2', canvas='#f8f9fc', panel='#ffffff',
             inset='#fafbfe', chip='#eef0f5', edge='#dfe2ea', ink='#191c26', dim='#5f6574',
             hover='#eef2f8', selected='#e2f1ff', border='#a1cefa', blue='#076abd',
             manual='#176dc2', trigger='#b13862', mint='#087870', gold='#976215',
             lilac='#7750ae', gray='#777e8d', danger='#b52434', navon='#e6e7ed', navline='#cfd1dc')


def colors():
    return DARK if isDarkTheme() else LIGHT


def stylesheet(c):
    return """
    #shell, #sidebar, #toolbar {background:%(base)s}
    #content {background:%(canvas)s; border:1px solid %(edge)s; border-top-left-radius:10px}
    #panel, #inset, #segmented {background:%(panel)s; border:1px solid %(edge)s; border-radius:11px}
    #inset {background:%(inset)s; border-radius:9px}
    #divider {background:%(edge)s}
    #taskSection {background:transparent; border:none; border-bottom:2px solid #078aea}
    QLabel[preview="true"] {background:#101016; color:#abb9c8; border-radius:6px;
                             font:13px "Microsoft YaHei UI"}
    QLabel#capturePreview {font-size:14px}
    QLineEdit[automation="true"], QDateTimeEdit[automation="true"] {
        background:%(chip)s; color:%(ink)s; border:1px solid %(edge)s;
        border-radius:6px; padding:4px 8px; min-height:22px}
    #clear, #scroll, #scroll > QWidget > QWidget {background:transparent; border:none}
    QLabel[ink] {color:%(ink)s; background:transparent; border:none}
    QLabel[ink="danger"] {color:%(danger)s}
    QLabel[ink="dim"] {color:%(dim)s}
    QLabel[ink="chip"] {color:%(dim)s; background:%(chip)s; border:1px solid %(edge)s;
                         border-radius:5px; padding:1px 9px}
    QLabel[ink="count"] {color:%(dim)s; background:%(chip)s; border-radius:5px; padding:0px 7px}
    QLabel[ink="hotkey"] {color:white; background:rgba(255,255,255,38); border-radius:4px; padding:1px 6px}
    QLabel[ink="line"] {color:%(ink)s; border-bottom:2px solid #078aea; padding:7px 9px 10px 9px}
    QPushButton[kind] {background:transparent; color:%(ink)s; border:1px solid transparent;
                       border-radius:7px; padding:0px; text-align:center}
    QPushButton[kind]:hover {background:%(hover)s}
    QPushButton[kind="nav"]:checked {background:%(navon)s; border:1px solid %(navline)s}
    QPushButton[kind="task"]:checked {
        background:%(selected)s; border:1px solid %(border)s}
    QPushButton[kind="filter"]:checked {background:%(selected)s}
    QPushButton[kind="small"] {background:%(chip)s; border:1px solid %(edge)s}
    QPushButton[kind="small"][withText="true"] {padding:0px 10px}
    QPushButton[kind="filter"][withText="true"] {padding:0px 8px}
    QPushButton[kind="secondary"] {background:%(chip)s; border:1px solid %(edge)s; padding:0px 13px}
    QPushButton[kind="secondary"]:disabled {color:%(dim)s}
    QPushButton[kind="secondary"]:hover, QPushButton[kind="small"]:hover {background:%(selected)s; border:1px solid %(border)s}
    QPushButton[kind="go"] {background:#0078d4; color:white; padding:0px 13px; font-weight:600}
    QPushButton[kind="go"]:hover {background:#0c88e0}
    QPushButton[kind="go"]:pressed {background:#0065b4}
    QPushButton[kind="go"]:disabled {background:%(chip)s; color:%(dim)s}
    QPushButton[kind="power"] {background:#0078d4}
    QPushButton[kind="power"]:hover {background:#118ae1}
    QPushButton[kind="power"]:pressed {background:#0867ad}
    QPushButton[kind="power"] QLabel {color:white}
    QPushButton[kind="pause"] {background:%(chip)s; border-color:%(edge)s}
    QPushButton[kind="pause"]:hover {background:%(selected)s}
    QPushButton[kind="stop"] {background:rgba(228,65,71,27); border-color:rgba(228,65,71,78);
                              color:%(danger)s; font-weight:600; padding:0px 13px}
    QPushButton[kind="stop"]:hover {background:rgba(228,65,71,45)}
    QPushButton[kind="stop"]:pressed {background:rgba(228,65,71,62)}
    QPushButton[kind="stop"]:disabled {background:%(chip)s; border-color:%(edge)s; color:%(dim)s}
    QPushButton#runBarButton {padding:0px}
    QPushButton[kind="stop"] QLabel {color:%(danger)s}
    QPushButton[kind="stop"] QLabel[ink="hotkey"] {background:rgba(228,65,71,30)}
    QPushButton[kind="pause"] QLabel[ink="hotkey"] {color:%(ink)s; background:%(edge)s}
    QPushButton[kind="task"] QLabel[ink="dim"] {color:%(dim)s}
    QPushButton[kind="flat"] {padding:0px 8px; color:%(ink)s}
    QPushButton[kind="flat"]:disabled {color:%(dim)s}
    """ % c


def font(size, bold=False):
    f = QFont('Microsoft YaHei UI')
    f.setPixelSize(size)
    if bold:
        f.setWeight(QFont.DemiBold)
    return f


class Elided(QLabel):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, text)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)


class Wrapped(QLabel):
    """Keep wrapped hints legible when a scroll viewport changes width."""
    def showEvent(self, event):
        super().showEvent(event)
        self.fit_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_text()

    def setText(self, text):
        super().setText(text)
        self.fit_text()

    def fit_text(self):
        if self.width() <= 80 or not self.isVisible():
            return
        key = self.width(), self.text(), self.font().key()
        if key == getattr(self, '_wrap_key', None):
            return
        self._wrap_key = key
        # QLabel.heightForWidth() clamps to minimumHeight(), including the value
        # set while the previous layout was narrower. Measure without that floor.
        self.setMinimumHeight(0)
        self.setMinimumHeight(max(0, self.heightForWidth(self.width())))


def label(text='', size=14, bold=False, ink='text', wrap=False, elide=False, tr=True):
    w = Elided() if elide else Wrapped() if wrap else QLabel()
    w.setProperty('ink', ink)
    w.setFont(font(size, bold))
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(wrap)
    if tr and text:
        i18n.bind_attr(w, 'setText', text)
    else:
        w.setText(text)
    w.setAttribute(Qt.WA_TransparentForMouseEvents)
    if ink in ('count','chip'):
        w.setAlignment(Qt.AlignCenter)
        w.setFixedHeight(18 if ink=='count' else 21)
    if elide:
        w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        w.setMinimumHeight(size+6)
    return w


def caption(text='', tr=True):
    return label(text, 13, ink='dim', wrap=True, tr=tr)


class RunIcon(Enum):
    """Task controls on the same 24-unit grid as the other OK assistants."""
    PLAY='play'
    STOP='stop'
    PAUSE='pause'
    POWER='power'

    def render(self,painter,rect):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(rect.width()/24,rect.height()/24)
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.black)
        if self is RunIcon.STOP:
            painter.drawRoundedRect(QRectF(4.5,4.5,15,15),2.5,2.5)
        elif self is RunIcon.PAUSE:
            for x in (5.5,14):
                painter.drawRoundedRect(QRectF(x,4,4.5,16),1.25,1.25)
        elif self is RunIcon.PLAY:
            triangle=QPainterPath()
            triangle.moveTo(7,3.5)
            triangle.lineTo(20.5,12)
            triangle.lineTo(7,20.5)
            triangle.closeSubpath()
            painter.setPen(QPen(Qt.black,1.5,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            painter.drawPath(triangle)
        else:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(Qt.black,2,Qt.SolidLine,Qt.RoundCap))
            painter.drawArc(QRectF(4,4.5,16,16),135*16,270*16)
            painter.drawLine(12,3,12,12)
        painter.restore()


def glyph(icon, color, size):
    pix = QPixmap(size*2, size*2)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    icon.render(painter, pix.rect())
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(pix.rect(), QColor(colors().get(color, color)))
    painter.end()
    pix.setDevicePixelRatio(2)
    return pix


class Glyph(QLabel):
    def __init__(self, icon, color='ink', size=16):
        super().__init__()
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedSize(size, size)
        self.symbol = icon
        self.tint = color
        self.refresh()

    def refresh(self):
        self.setPixmap(glyph(self.symbol, self.tint, self.width()))


class Button(QPushButton):
    def __init__(self, kind, text='', icon=None, slot=None, height=34, tr=True):
        super().__init__()
        if text and not tr:
            self.setText(text)
        if tr and text:
            i18n.bind_attr(self, 'setText', text)
        self.setProperty('kind', kind)
        self.setProperty('withText', bool(text))
        self.setMouseTracking(True)
        self.setFont(font(13))
        self.setFixedHeight(height)
        self.setCursor(Qt.PointingHandCursor)
        size=(16 if kind=='small' else 18) if isinstance(icon,RunIcon) else 14
        self.setIconSize(QSize(size,size))
        self.symbol = icon
        self.tint = '#ffffff' if kind == 'go' else 'danger' if kind=='stop' else 'ink'
        self.refresh()
        if slot is not None:
            self.clicked.connect(slot)

    def setText(self, text):
        # Product labels such as "Save & Reload" have no mnemonic shortcuts.
        super().setText(text.replace('&', '&&'))

    def refresh(self):
        if self.symbol:
            self.setIcon(QIcon(glyph(self.symbol, self.tint, max(16,self.iconSize().width()))))

    def mouseMoveEvent(self, event):
        if self.isEnabled() and getattr(self.window(), '_glass', None):
            self._pointer = event.position()
            self.update()
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        scene = getattr(self.window(), '_glass', None)
        if scene:
            liquid_glass.paint_button(self, scene)
        else:
            super().paintEvent(event)

    def set_kind(self,kind):
        if self.property('kind')==kind:return
        self.setProperty('kind',kind)
        # The toolbar text and shortcut badge inherit their palette from this button.
        for widget in (self,*self.findChildren(QLabel)):
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
        self.updateGeometry()
        self.update()

    def set_task_action(self,text,stopping):
        i18n.bind_attr(self, 'setText', text)
        self.set_kind('stop' if stopping else 'go')
        self.symbol=RunIcon.STOP if stopping else RunIcon.PLAY
        self.tint='danger' if stopping else '#ffffff'
        self.refresh()


def layout(parent, horizontal=False, margins=(0,0,0,0), gap=0):
    box = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    box.setContentsMargins(*margins)
    box.setSpacing(gap)
    return box


def fit_row_height(widget):
    """Give a newly stacked row its full height before the next drag frame."""
    row = widget.layout()
    row.setVerticalSizeConstraint(row.SizeConstraint.SetMinimumSize)
    row.activate()
    parent = widget.parentWidget()
    if parent is not None and parent.layout() is not None:
        parent.layout().activate()


class _AdaptiveRow(QFrame):
    """Stack related control groups when a single line no longer fits."""

    def __init__(self, gap):
        super().__init__()
        self.setObjectName('clear')
        row = layout(self, True, gap=gap)
        self.first = layout(None, True, gap=gap)
        self.second = layout(None, True, gap=gap)
        row.addLayout(self.first)
        row.addLayout(self.second)

    @staticmethod
    def _required(group):
        width = group.minimumSize().width()
        # A Fluent checkbox's stylesheet minimum only covers its indicator.
        # Account for the translated caption even after a style change.
        for index in range(group.count()):
            item = group.itemAt(index)
            button = item.widget()
            if isinstance(button, QAbstractButton) and not button.isHidden():
                width += max(0, button.minimumSizeHint().width() - item.minimumSize().width())
        return width

    def minimumSizeHint(self):
        # A resizable scroll area must be able to shrink the row *before*
        # resizeEvent can switch it to the two-line layout.
        hint = super().minimumSizeHint()
        hint.setWidth(max(self._required(self.first), self._required(self.second)))
        return hint

    def event(self, event):
        result = super().event(event)
        if event.type() in (QEvent.Show, QEvent.Resize, QEvent.LayoutRequest) and self.isVisible():
            row = self.layout()
            # Give both groups their preferred widths on a single line.
            # Otherwise the expanding field can still squeeze a checkbox.
            needed = self.first.sizeHint().width() + self.second.sizeHint().width() + row.spacing()
            direction = QHBoxLayout.TopToBottom if self.width() < needed else QHBoxLayout.LeftToRight
            if row.direction() != direction:
                row.setDirection(direction)
                fit_row_height(self)
                self.updateGeometry()
        return result


def split_row(parent, gap=10):
    group = _AdaptiveRow(gap)
    parent.addWidget(group)
    return group.first, group.second


def surface(name='panel'):
    if name in ('sidebar', 'toolbar', 'segmented'):
        return liquid_glass.GlassBar(name)
    box = QFrame()
    box.setObjectName(name)
    return box


def rule(box):
    w = surface('divider')
    w.setFixedHeight(1)
    box.addWidget(w)


def scroll():
    area = ScrollArea()
    area.setObjectName('scroll')
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.viewport().setAutoFillBackground(False)
    area.setWidget(surface('clear'))
    area.widget().setAutoFillBackground(False)
    return area


def dialog_body(dialog, outer, needed):
    """Keep the footer outside the scrollable form on very short desktops."""
    if dialog.screen().availableGeometry().height() - 64 >= needed:
        return outer
    # Leave at least one useful section above the actions when resized.
    dialog.setMinimumHeight(min(278, dialog.screen().availableGeometry().height() - 64))
    area = scroll()
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    outer.addWidget(area, 1)
    return layout(area.widget(), margins=(0, 0, 10, 0), gap=outer.spacing())


def toggle(checked, title):
    w = SwitchButton()
    liquid_glass.attach_switch(w.indicator)
    w.setOnText('')
    w.setOffText('')
    w.label.hide()
    w.hBox.setSpacing(0)
    w.setChecked(checked)
    w.setFixedWidth(46)
    if title:
        i18n.bind_attr(w, 'setAccessibleName', title)
        i18n.bind_attr(w.indicator, 'setAccessibleName', title)
        i18n.bind_attr(w, 'setToolTip', title)
    return w

class WindowButton(Button):
    def sizeHint(self):
        return self.layout().sizeHint() if self.layout() else super().sizeHint()

    def minimumSizeHint(self):
        return self.sizeHint()


class _RunBar(liquid_glass.GlassBar):
    """Give the live controls room before displaying optional window details."""
    def event(self, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.LayoutRequest) and hasattr(self, 'details'):
            self.fit_details()
        return super().event(event)

    def fit_details(self):
        row = self.layout()
        margin = row.contentsMargins()
        budget = self.contentsRect().width() - margin.left() - margin.right()
        # Count the full power caption even if it was hidden on a smaller screen.
        power = self.power_label.parentWidget()
        controls = power.layout()
        full = controls.sizeHint().width()
        if self.power_label.isHidden():
            full += self.power_label.sizeHint().width() + controls.spacing()
        budget -= max(146, full) + row.spacing()
        # Reserve room for a short status before showing optional chips.
        # A long event message still elides and remains available on hover.
        summary = row.itemAt(1).widget()
        if summary.text():
            budget -= min(180, summary.fontMetrics().horizontalAdvance(summary.text()) + 2)
        for i in range(1, row.count() - 1):
            item = row.itemAt(i)
            if not item.isEmpty():
                budget -= row.spacing() + (max(item.minimumSize().width(), item.sizeHint().width()) if i > 1 else 0)
        button = row.itemAt(0).widget()
        strip = button.layout()
        margin = strip.contentsMargins()
        required = margin.left() + margin.right() + strip.spacing() * (strip.count() - 1)
        for i in range(strip.count()):
            widget = strip.itemAt(i).widget()
            required += max(widget.minimumWidth(), widget.sizeHint().width())
        # Measure all labels, including hidden ones. Otherwise showing a detail
        # can cause alternating layout requests at the width boundary.
        changed = False
        for widget in self.details:
            hide = required > budget
            if hide:
                required -= widget.sizeHint().width() + strip.spacing()
            if hide != widget.isHidden():
                widget.setHidden(hide)
                changed = True
        # An exceptionally wide font may leave room for only the power icon
        # and hotkey. Keep the full translated name for screen readers.
        compact = required > budget
        if compact != self.power_label.isHidden():
            self.power_label.setHidden(compact)
            power.setMinimumWidth(max(146, controls.sizeHint().width()))
            changed = True
        if changed:
            # Settle both layouts before the frame is painted.
            strip.activate()
            row.invalidate()
            row.activate()
        description = ' · '.join(w.text() for w in self.details if w.text())
        if button.accessibleDescription() != description:
            button.setAccessibleDescription(description)


class _PageStack(QStackedWidget):
    """Pages wrap and scroll inside the available space.

    Propagating a page's preferred height to the top level makes Windows
    enforce it as a drag limit, even when the page itself is scrollable.
    """
    def hasHeightForWidth(self):
        return False

    def heightForWidth(self, width):
        return -1


class Shell(FramelessWindow):
    """Window chrome and navigation. The owner supplies actions and pages."""
    devicesChanged = Signal()

    def build_shell(self):
        self._glass = None
        self._backdrop_timer = QTimer(self)
        self._backdrop_timer.setSingleShot(True)
        self._backdrop_timer.timeout.connect(self.refresh_backdrop)
        self._narrow = False
        self.pages = {}
        self.links = {}
        self.sections = []
        self.collapsed = False
        screen = self.screen().availableGeometry()
        from window_placement import MINIMUM, initial_rect
        self.setMinimumSize(MINIMUM.boundedTo(screen.size()))
        self.setGeometry(initial_rect(screen))
        self.setObjectName('shell')
        self.setAttribute(Qt.WA_StyledBackground)
        title = self.titleBar
        title.setObjectName('bar')
        title.setAttribute(Qt.WA_StyledBackground)
        title.setFixedHeight(44)
        for button in (title.minBtn, title.maxBtn, title.closeBtn):
            button.setFixedWidth(56)
            title.hBoxLayout.setAlignment(button, Qt.AlignVCenter)
        title.hBoxLayout.setContentsMargins(16,0,0,0)
        if self.brand_icon:
            logo = QLabel()
            # The small Windows frames deliberately show only the bird. Keep
            # the full portrait here and let Windows choose the tray frame.
            logo.setFixedSize(36,36)
            logo.setPixmap(self.brand_icon.pixmap(QSize(36,36),self.devicePixelRatioF()))
            logo.setAttribute(Qt.WA_TransparentForMouseEvents)
        else:
            logo = Glyph(Icon.GAME, 'manual', 24)
        title.hBoxLayout.insertWidget(0, logo)
        title.hBoxLayout.insertSpacing(1, 11)
        title.hBoxLayout.insertWidget(2, label('发条雀 · SilverPinion', 16, True))
        title.hBoxLayout.insertSpacing(3, 12)
        title.hBoxLayout.insertWidget(4, label('白银之城', 12, ink='chip'), 0, Qt.AlignVCenter)
        self.chrome = main = layout(self, margins=(0,44,0,0))
        bar = _RunBar('toolbar')
        bar.setFixedHeight(54)
        main.addWidget(bar)
        self.run_strip = run = layout(bar, True, (20,0,14,0), 10)
        self.dot = label('●', 15, tr=False)
        self.client = label('SilverPalaceClient-Win64-Shipping.exe', 13, True, tr=False)
        self.connection = label('', 13, ink='dim', tr=False)
        self.method = label('WGC 优先', 12, ink='chip', tr=False)
        self.input_mode = label('', 12, ink='chip', tr=False)
        self.summary = label('', 12, ink='dim', elide=True, tr=False)
        self.capture_link = WindowButton('small',slot=self.open_window_panel,height=39)
        i18n.bind_attr(self.capture_link, 'setAccessibleName', '游戏窗口设置')
        strip=layout(self.capture_link,True,(10,0,9,0),9)
        for widget in (self.dot,self.client,self.connection,self.method,self.input_mode):
            strip.addWidget(widget,0,Qt.AlignVCenter)
        strip.addWidget(Glyph(Icon.CHEVRON_DOWN_MED,'dim',13))
        i18n.bind_attr(self.capture_link, 'setToolTip', '窗口采集与后台运行')
        run.addWidget(self.capture_link)
        self.summary.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        run.addWidget(self.summary, 1)
        self.elapsed_label = label('', 13, True, tr=False)
        self.queue_pill = label('', 12, True, 'chip', tr=False)
        for widget in (self.elapsed_label, self.queue_pill):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents, False)
            widget.hide()
            run.addWidget(widget)
        self.enable_background=Button('secondary','开启后台运行',height=34)
        i18n.bind_attr(self.enable_background, 'setToolTip', '切换为 PostMessage，重新核对游戏画面后继续，不切回游戏窗口')
        self.enable_background.hide()
        run.addWidget(self.enable_background)
        self.start = WindowButton('power', slot=self.power, height=36)
        self.start.setObjectName('runBarButton')
        self.start.setMinimumWidth(146)
        power = layout(self.start, True, (14,0,14,0), 7)
        self.power_icon = Glyph(RunIcon.POWER, '#ffffff', 18)
        self.power_text = label('启动助手', 13, True, tr=False)
        power.addWidget(self.power_icon)
        power.addWidget(self.power_text)
        power.addWidget(label('{hotkey}', 12, True, 'hotkey'), 0, Qt.AlignVCenter)
        run.addWidget(self.start)
        bar.details = (self.client, self.method, self.input_mode, self.connection)
        bar.power_label = self.power_text
        self._i18n_shell_cb = self._on_i18n_shell_change
        i18n.on_change(self._i18n_shell_cb)
        self.columns = body = QHBoxLayout()
        body.setSpacing(0)
        main.addLayout(body, 1)
        self.sidebar = surface('sidebar')
        rail = layout(self.sidebar, margins=(9,6,9,10), gap=6)
        self.nav_scroll = scroll()
        self.nav_scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        rail.addWidget(self.nav_scroll, 1)
        self.nav = layout(self.nav_scroll.widget(), margins=(0,0,7,3), gap=2)
        self.nav.setAlignment(Qt.AlignTop)
        rule(rail)
        self.footer = QVBoxLayout()
        self.footer.setSpacing(2)
        rail.addLayout(self.footer)
        self.nav_buttons = []
        self.content = _PageStack()
        self.content.setObjectName('content')
        body.addWidget(self.sidebar)
        body.addWidget(self.content, 1)

    def section(self, text):
        header = label(text, 12, True, ink='dim')
        header.setContentsMargins(11,16 if self.sections else 9,0,4)
        self.sections.append(header)
        self.nav.addWidget(header)

    def add_link(self, key, title, icon, action=None, *, footer=False):
        btn = Button('nav', height=37)
        i18n.bind_attr(btn, 'setAccessibleName', title)
        i18n.bind_attr(btn, 'setToolTip', title)
        row = layout(btn, True, (11,0,0,0), 10)
        btn.glyph = Glyph(icon, 'dim', 16)
        btn.caption = label(title, 14, elide=True)
        row.addWidget(btn.glyph)
        row.addWidget(btn.caption, 1)
        if action is None:
            btn.setCheckable(True)
            self.links[key] = btn
            btn.clicked.connect(lambda: self.switchTo(self.pages[key]))
        else:
            btn.clicked.connect(action)
        self.nav_buttons.append(btn)
        (self.footer if footer else self.nav).addWidget(btn)
        return btn

    def build_navigation(self, extra=()):
        self.section('运行')
        self.add_link('tasks','任务',Icon.MIX_VOLUMES)
        self.add_link('logs','日志',Icon.DOCUMENT)
        self.section('工具')
        self.add_link('capture','窗口采集',Icon.CAMERA)
        for heading,entries in extra:
            self.section(heading)
            for key,title,icon in entries:
                self.add_link(key,title,icon)
        self.add_link('settings','设置',Icon.SETTING,footer=True)
        self.add_link('about','关于',Icon.INFO,footer=True)
        self.fold_button=self.add_link('fold','收起',Icon.LAYOUT,self.fold,footer=True)
        self.fit_sidebar()
        self.switchTo(self.pages['tasks'])
        import sys
        if hasattr(self,'cfgpath') and not {'--self-test','--test'}.intersection(sys.argv):
            from window_placement import WindowPlacement
            self.placement=WindowPlacement(self)

    def open_task(self, key):
        # Only focus the existing editor. The play button remains a separate action.
        self.tasks.filter('all')
        self.tasks.select(key)
        self.switchTo(self.tasks)

    def switchTo(self, page):
        self.content.setCurrentWidget(page)
        # A hidden scroll page may still have its old translated minimum size
        # until the first layout pass after it becomes visible.
        if page is self.pages.get('capture'):
            QTimer.singleShot(0, self, self.fit_sidebar)
        if hasattr(self,'suite'):
            if page is self.pages['scripts']:self.suite.tools.refresh_logs()
            if page is self.pages['diagnostics']:self.suite.tools.refresh_diagnostics()
        for key, btn in self.links.items():
            on = self.pages[key] is page
            btn.setChecked(on)
            btn.glyph.tint = 'ink' if on else 'dim'
            btn.glyph.refresh()
            btn.caption.setFont(font(14, on))

    def fold(self):
        self.collapsed = not self.collapsed
        self.fit_sidebar()
        if hasattr(self,'placement'):self.placement.timer.start(450)

    def _on_i18n_shell_change(self):
        if hasattr(self, 'start'):
            self.start.updateGeometry()
        if hasattr(self, 'fold_button'):
            self.fit_sidebar()

    def fit_sidebar(self):
        compact = self.width() < 1090
        folded = compact or self.collapsed
        # A scaled display can have fewer than 900 logical pixels available.
        # Keep the glass edge while giving the task editor room for both columns.
        narrow = self.width() < 900
        margin = (4 if narrow else 12) if self._glass else 0
        self.chrome.setContentsMargins(margin, 49 if self._glass else 44, margin, margin)
        self.chrome.setSpacing(margin)
        self.run_strip.setSpacing(4 if self.width() < 800 else 10)
        edges = (5, 5) if self.width() < 800 else (9, 10) if self._glass else (20, 14)
        self.run_strip.setContentsMargins(edges[0], 0, edges[1], 0)
        self.columns.setSpacing(margin)
        if narrow != self._narrow:
            self._narrow = narrow
            if hasattr(self, 'pic'):
                self.pic.setWordWrap(narrow)
                self.pic.setScaledContents(narrow)
                self.pic.setFixedSize(QSize(288, 162) if narrow else QSize(480, 270))
            for page in self.pages.values():
                if isinstance(page, ScrollArea):
                    page.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded if narrow else Qt.ScrollBarAlwaysOff)
        self.sidebar.setFixedWidth(64 if folded else min(240, max(190, self.width()//6 + 24)))
        # Let long update messages use the width of the version row when
        # the release controls need a second line on a small desktop.
        direction = QHBoxLayout.Direction
        for key in ('about_title_row', 'about_update_row'):
            row = getattr(self, key, None)
            if row is not None:
                row.setDirection(direction.TopToBottom if self.width() < 850 else direction.LeftToRight)
        if hasattr(self, 'capture_strip'):
            row = self.capture_strip
            margins = row.parentWidget().layout().contentsMargins()
            available = self.width() - self.sidebar.width() - 3 * margin - 2
            # Qt may still cache the old preview hint during a resize. Use the
            # picture's actual width so expanding from a compact window is safe.
            preview = row.itemAt(0).widget()
            padding = preview.layout().contentsMargins()
            required = self.pic.width() + padding.left() + padding.right() + 2 * preview.frameWidth()
            required += row.itemAt(1).minimumSize().width() + row.spacing() + margins.left() + margins.right()
            desired = direction.TopToBottom if required > available else direction.LeftToRight
            if row.direction() != desired:
                row.setDirection(desired)
                row.parentWidget().layout().activate()
        self.nav.setContentsMargins(0, 0, 3 if folded else 7, 3)
        for section in self.sections:
            section.setVisible(not folded)
        for button in self.nav_buttons:
            button.caption.setVisible(not folded)
            button.layout().setContentsMargins(0 if folded else 11,0,0,0)
        self.fold_button.setVisible(not compact)
        fold_key = '展开' if folded else '收起'
        i18n.bind_attr(self.fold_button, 'setToolTip', fold_key)
        i18n.bind_attr(self.fold_button, 'setAccessibleName', fold_key)
        self.client.setText('SilverPalace' if compact or self._glass else 'SilverPalaceClient-Win64-Shipping.exe')
        self.client.setToolTip('SilverPalaceClient-Win64-Shipping.exe')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'fold_button'):
            self.fit_sidebar()

    @property
    def backgroundColor(self):
        return QColor(colors()['base'])

    def paintEvent(self, event):
        super().paintEvent(event)
        scene = getattr(self, '_glass', None)
        if scene:
            with QPainter(self) as painter:
                scene.paint_background(painter, self.rect())

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_backdrop()

    def nativeEvent(self, event_type, message):
        if event_type == b'windows_generic_MSG' and message:
            from ctypes.wintypes import MSG
            code = MSG.from_address(int(message)).message
            if code == 0x0219:  # WM_DEVICECHANGE
                self.devicesChanged.emit()
            # Recheck system transparency and DWM composition without polling.
            if code in (0x001A, 0x031E) and getattr(self, '_glass', None):
                self._backdrop_timer.start(0)
        return super().nativeEvent(event_type, message)

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() in (QEvent.WindowStateChange, QEvent.ThemeChange)
                and getattr(self, '_glass', None) and not self.isMinimized()):
            self._backdrop_timer.start(0)

    def refresh_backdrop(self):
        scene = getattr(self, '_glass', None)
        if not scene or not self.isVisible():
            return
        enabled = frosted_backdrop.configure(self, True, scene.dark, scene.frosted)
        if scene.frosted != enabled:
            scene.frosted = enabled
            self._apply_material()

    def _apply_material(self):
        c = colors()
        scene = self._glass
        extra = (liquid_glass.stylesheet(scene.dark, scene.frosted) + glass_styles.fields(scene.dark) if scene
                 else '#bar {background:'+c['title']+'}')
        self.setStyleSheet(stylesheet(c) + extra)
        glass_surfaces.apply(self)
        self.update()

    def recolor(self):
        c = colors()
        active = getattr(self, 'glass_enabled', True)
        frosted = frosted_backdrop.configure(self, active,
                                             isDarkTheme(), bool(self._glass and self._glass.frosted))
        if active:
            if not self._glass or self._glass.dark != isDarkTheme():
                self._glass = liquid_glass.Scene(isDarkTheme())
            self._glass.frosted = frosted
        else:
            self._glass = None
            for bar in self.findChildren(liquid_glass.GlassBar):
                bar.clear_material()
        self._apply_material()
        overlay = getattr(self, 'overlay', None)
        if overlay is not None:
            overlay.recolor()
        self.fit_sidebar()
        self.setWindowIcon(self.brand_icon or QIcon(glyph(Icon.GAME, 'manual', 32)))
        for btn in (self.titleBar.minBtn, self.titleBar.maxBtn, self.titleBar.closeBtn):
            btn.setNormalColor(QColor(c['dim']))
            if btn is not self.titleBar.closeBtn:
                btn.setHoverColor(QColor(c['ink']))
                btn.setPressedColor(QColor(c['ink']))
                btn.setHoverBackgroundColor(QColor(c['chip']))
                btn.setPressedBackgroundColor(QColor(c['base']))
        for t in (Glyph, Button):
            for item in self.findChildren(t):
                item.refresh()
        self.titleBar.raise_()
