"""SilverPinion's glass material. Windows can supply blur behind the application.

Lenses only sample the app's own softly filtered illustration along the normals of a
rounded rectangle. Position and size changes invalidate the sampled tile. Ordinary
redraws, pointer highlights and the moving segment don't rebuild the wallpaper.
"""
from math import cos, pi, sin

import cv2
import numpy as np
from PySide6.QtCore import QEvent, QObject, QEasingCurve, QPoint, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import (QColor, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPen, QRadialGradient)
from PySide6.QtWidgets import QFrame, QStyle, QStyleOptionButton


def _color(rgb, alpha):
    color = QColor(rgb)
    color.setAlpha(alpha)
    return color


def _wash(p, bounds, x, y, radius, color, opacity):
    fade = QRadialGradient(x, y, radius)
    fade.setColorAt(0, _color(color, opacity))
    fade.setColorAt(.52, _color(color, opacity * 2 // 5))
    fade.setColorAt(1, _color(color, 0))
    p.fillRect(bounds, fade)


def _wallpaper(dark):
    """A single fixed-size illustration, independent of monitor or desktop contents."""
    image = QImage(1440, 920, QImage.Format_RGBA8888)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.Antialiasing)
        background = QLinearGradient(200, 0, 1000, 920)
        background.setColorAt(0, QColor('#173d66' if dark else '#c5e1fa'))
        background.setColorAt(.55, QColor('#182d54' if dark else '#dceafc'))
        background.setColorAt(1, QColor('#161d3b' if dark else '#d6ddfb'))
        p.fillRect(image.rect(), background)
        for x, y, r, shade, pale, a in (
            (38, 275, 510, '#138cbb', '#69d3eb', 180),
            (518, -60, 415, '#4776d8', '#a2baff', 215),
            (896, 284, 542, '#215085', '#fff7fa', 158),
            (1290, -72, 420, '#8b6cb5', '#efb5ce', 157),
            (1468, 558, 520, '#426cb4', '#8dd4ff', 118),
            (40, 954, 610, '#5347a5', '#b897ef', 178),
            (725, 982, 388, '#127390', '#9ee4f4', 120),
        ):
            _wash(p, image.rect(), x, y, r, shade if dark else pale, a)

        # Swept, overlapping wings. Thin curves make the displacement at the
        # edges of controls visible even over a relatively quiet background.
        for shift, rgb, opacity in ((0, '#7bf3ff', 44), (52, '#b6dcff', 26),
                                     (143, '#c5acff', 31)):
            p.save()
            p.translate(0, shift)
            wing = QPainterPath(QPointF(-100, 565))
            wing.cubicTo(284, 505, 363, 65, 833, 54)
            wing.cubicTo(1127, 43, 1335, 164, 1530, -114)
            wing.lineTo(1540, 940)
            wing.lineTo(-100, 940)
            wing.closeSubpath()
            grad = QLinearGradient(405, 40, 549, 404)
            grad.setColorAt(0, _color(rgb if dark else '#ffffff', opacity if dark else 120))
            grad.setColorAt(1, _color(rgb, 0))
            p.fillPath(wing, grad)
            p.setPen(QPen(_color('#f3ffff', opacity if dark else 130), 1.1))
            p.drawPath(wing)
            p.restore()

        # An etched dial with a few points of light, in the corners only.
        for x, y, r in ((-115, 837, 392), (1410, -320, 447)):
            p.save()
            p.translate(x, y)
            p.setPen(QPen(_color('#ebfaff', 36 if dark else 120), 1))
            for offset in (0, 13, 54):
                p.drawEllipse(QPointF(), r + offset, r + offset)
            for n in range(120):
                angle = n * pi / 60
                dx, dy = cos(angle), sin(angle)
                p.drawLine(QPointF(dx * (r + 21), dy * (r + 21)),
                           QPointF(dx * (r + (38 if n % 5 == 0 else 26)),
                                   dy * (r + (38 if n % 5 == 0 else 26))))
            p.restore()
        p.setPen(Qt.NoPen)
        p.setBrush(_color('#fff6d5', 155 if dark else 225))
        for x, y, r in ((1026, 40, 2), (1061, 29, 1.25), (88, 456, 2.1),
                        (264, 706, 2), (997, 138, 1.5), (1084, 89, 1.4)):
            p.drawEllipse(QPointF(x, y), r, r)
    return image


class Scene:
    """A per-window backdrop, allocated on first paint only."""

    def __init__(self, dark, frosted=False):
        self.dark = dark
        self.frosted = frosted
        self._image = None

    def image(self):
        if self._image is None:
            self._image = _wallpaper(self.dark)
        return self._image

    def paint_background(self, painter, bounds):
        # Replace the backing-store pixels on every dirty region. Layering a
        # wash over a previous repaint would eventually hide the native blur.
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.frosted:
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(bounds, Qt.transparent)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setOpacity(.13 if self.dark else .17)
        painter.drawImage(bounds, self.image())
        painter.restore()

    @property
    def diffuse(self):
        if not hasattr(self, '_blur'):
            raw = np.frombuffer(self.image().constBits(), np.uint8).reshape(920, 1440, 4)
            small = cv2.resize(raw, (720, 460), interpolation=cv2.INTER_AREA)
            self._blur = cv2.GaussianBlur(small, (9, 9), 1.7)
        return self._blur


def _tile(widget, scene, radius):
    window = widget.window()
    pos = widget.mapTo(window, QPoint())
    width, height = widget.width(), widget.height()
    key = (scene.dark, pos.x(), pos.y(), width, height, window.width(), window.height(), radius)
    cached = widget._lens
    if cached and cached[0] == key:
        return cached[1]
    # Bound the work even on large displays. Qt draws the fine outline
    # separately at the final device pixel ratio.
    scale = min(1., 1100 / max(width, height))
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    x = (np.arange(w, dtype=np.float32) + .5) * width / w - width / 2
    y = (np.arange(h, dtype=np.float32)[:, None] + .5) * height / h - height / 2
    dx = x - np.clip(x, radius - width / 2, width / 2 - radius)
    dy = y - np.clip(y, radius - height / 2, height / 2 - radius)
    norm = np.sqrt(dx * dx + dy * dy)
    depth = np.clip(norm / radius, 0, 1)
    bend = (depth * depth) * (3.8 - 1.75 * depth)
    mx = (pos.x() + width / 2 + x - dx * bend) * (720 / max(1, window.width()))
    my = (pos.y() + height / 2 + y - dy * bend) * (460 / max(1, window.height()))
    sample = cv2.remap(scene.diffuse, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    tile = QImage(sample.data, w, h, sample.strides[0], QImage.Format_RGBA8888).copy()
    widget._lens = key, tile
    return tile


def _rim(p, bounds, radius, dark, intensity=1.):
    stroke = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
    for stop, alpha in ((0, 166), (.22, 47), (.6, 14), (.91, 74), (1, 140)):
        stroke.setColorAt(stop, _color('#ffffff', min(255, int(alpha * intensity * (1 if dark else 1.65)))))
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(stroke, 1.1))
    p.drawRoundedRect(bounds, radius, radius)


def _pane(p, widget, scene, bounds, radius, compact):
    dark = scene.dark
    pane = QPainterPath()
    pane.addRoundedRect(bounds, radius, radius)
    p.save()
    p.setClipPath(pane)
    if scene.frosted:
        p.setOpacity(.13 if dark else .18)
    p.drawImage(bounds, _tile(widget, scene, radius))
    p.setOpacity(1.)
    shade = (129 if compact else 143) if dark else (111 if compact else 135)
    if scene.frosted:
        shade = 68 if dark else 91
    p.fillRect(bounds, _color('#081733' if dark else '#fcfeff', shade))
    gradient = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
    gradient.setColorAt(0, _color('#eefbff', 24 if dark else 76))
    gradient.setColorAt(.45, _color('#ecfaff', 3 if dark else 10))
    gradient.setColorAt(1, _color('#badbff', 12 if dark else 43))
    p.fillRect(bounds, gradient)
    p.restore()
    _rim(p, bounds, radius, dark, .84)


def _capsule(p, rect, role, dark, pressed=False, hover=0., pointer=None):
    """Directional reflection, a thin meniscus and a local moving specular highlight."""
    r = min(rect.height() / 2, rect.width() / 2, 16 if role == 'task' else 30)
    if r < 1:
        return
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    strong = role in ('go', 'power')
    if strong:
        stops = (('#459bfc', '#1276ee', '#0763d9') if dark
                 else ('#2a8af0', '#0872e2', '#005ccf'))
    elif role == 'stop':
        stops = ('#ff776339', '#ff665321', '#ff68542e')
    elif role in ('nav', 'task', 'filter'):
        stops = (('#64beff64', '#409bfc47', '#2a99ef50') if dark
                 else ('#fffffffa', '#f6fcfff4', '#e6f4ffe3'))
    elif role == 'hover':
        stops = ('#ffffff29', '#ffffff16', '#ffffff20') if dark else ('#ffffff9f', '#ffffff55', '#ffffff82')
    else:
        stops = (('#dcf5ff26', '#dae9ff14', '#a5cbff1d') if dark
                 else ('#ffffffd9', '#f5faff99', '#daeaff9c'))
    for offset, rgb in zip((0., .52, 1.), stops):
        c = QColor(rgb[:7])
        if len(rgb) == 9:
            c.setAlpha(int(rgb[7:], 16))
        g.setColorAt(offset, c)
    shape = QPainterPath()
    shape.addRoundedRect(rect, r, r)
    p.fillPath(shape, g)
    if pressed:
        p.fillPath(shape, _color('#002255', 48))
    elif hover and pointer is not None:
        p.save()
        p.setClipPath(shape)
        _wash(p, rect, pointer.x(), pointer.y() - 4, min(108, rect.width() * .8),
              '#ffffff' if dark or strong else '#69c7ff', round(hover * (52 if strong else 40)))
        p.restore()
    if role != 'hover':
        _rim(p, rect, r, dark or strong, 1.12 if strong else .78)
    if not dark and not strong and role != 'hover':
        p.setPen(QPen(_color('#36619f', 39), .85))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect, r, r)


class GlassBar(QFrame):
    """Navigation, connection strip and segmented task controls."""

    def __init__(self, name):
        super().__init__()
        self.setObjectName(name)
        self._current = None
        self._slide = None
        self._lens = None

    def clear_material(self):
        self._lens = None
        if self._slide is not None:
            self._slide.stop()

    def _slide_changed(self, _):
        self.update()

    def follow(self, button):
        old = self._current
        self._current = button
        if old is button:
            return
        start = None
        if self._slide and self._slide.state() == QVariantAnimation.Running:
            # Rapid changes should carry the lens from its current position.
            start = self._slide.currentValue()
            self._slide.stop()
        if old and self.isVisible() and getattr(self.window(), '_glass', None):
            if self._slide is None:
                self._slide = QVariantAnimation(self)
                self._slide.setDuration(235)
                self._slide.setEasingCurve(QEasingCurve.OutCubic)
                self._slide.valueChanged.connect(self._slide_changed)
            self._slide.setStartValue(start if start is not None else QRectF(old.geometry()))
            self._slide.setEndValue(QRectF(button.geometry()))
            self._slide.start()
        self.update()

    def hideEvent(self, event):
        if self._slide is not None:
            self._slide.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        scene = getattr(self.window(), '_glass', None)
        if not scene:
            return super().paintEvent(event)
        rect = QRectF(self.rect()).adjusted(.8, .8, -.8, -.8)
        radius = min(23, rect.height() / 2, rect.width() / 2)
        if radius <= 1:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            _pane(p, self, scene, rect, radius, self._current is not None)
            if self._current:
                cursor = QRectF(self._current.geometry())
                if self._slide and self._slide.state() == QVariantAnimation.Running:
                    cursor = self._slide.currentValue()
                    progress = self._slide.currentTime() / self._slide.duration()
                    stretch = 5 * sin(progress * pi)
                    cursor = cursor.adjusted(-stretch, 0, stretch, 0)
                _capsule(p, cursor.adjusted(1, 1, -1, -1), 'filter', scene.dark)


def paint_button(widget, scene):
    kind = widget.property('kind')
    checked = widget.isChecked()
    over = widget.isEnabled() and widget.underMouse()
    enabled = widget.isEnabled()
    pressed = widget.isDown()
    option = QStyleOptionButton()
    widget.initStyleOption(option)
    track = kind == 'filter' and isinstance(widget.parentWidget(), GlassBar)
    with QPainter(widget) as p:
        p.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(widget.rect()).adjusted(1, 1, -1, -1)
        if not enabled:
            p.setOpacity(.56)
        if kind in ('power', 'go', 'stop', 'pause', 'small', 'secondary') or (checked and not track):
            role = kind if enabled else 'small'
        else:
            role = 'hover' if over else ''
        if role:
            if pressed:
                bounds.adjust(1, 1, -1, -1)
            _capsule(p, bounds, role, scene.dark, pressed, float(over), getattr(widget, '_pointer', None))
        if option.text or not option.icon.isNull():
            if widget.property('sectionLink'):
                option.rect.adjust(14, 0, -12, 0)
            widget.style().drawControl(QStyle.CE_PushButtonLabel, option, p, widget)
        if widget.hasFocus() and option.state & QStyle.State_KeyboardFocusChange:
            p.setPen(QPen(QColor('#75dfff' if scene.dark else '#005cc9'), 1.7))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(bounds.adjusted(1, 1, -1, -1), 12, 12)


def _mix(a, b, amount):
    """Interpolate the track colour as the thumb moves, including during a drag."""
    start, end = QColor(a), QColor(b)
    return QColor.fromRgbF(*(x + (y - x) * amount
                             for x, y in zip(start.getRgbF(), end.getRgbF())))


def _paint_switch(button, dark, position, lift):
    # Leave room on every side for the pressed lens to grow outside the track.
    track = QRectF(button.rect()).adjusted(1.65, 2, -1.65, -2)
    t = max(0., min(1., position))
    radius = track.height() / 2
    width = track.height() * 1.09
    travel = track.width() - width - 4
    cx = track.center().x() + (position - .5) * travel
    cy = track.center().y() - .16 * lift
    # Stretch horizontally while travelling, lift vertically on contact.
    stretch = 3.1 * sin(pi * t) * lift
    w = width + 5.2 * lift + stretch
    h = track.height() - 4 + 6.5 * lift
    thumb = QRectF(cx - w / 2, cy - h / 2, w, h)
    shade = ('#515d74', '#30d158') if dark else ('#c3cad5', '#34c759')
    base = _mix(*shade, t)
    paint = QLinearGradient(track.topLeft(), track.bottomLeft())
    paint.setColorAt(0, base.darker(106))
    paint.setColorAt(.56, base)
    paint.setColorAt(1, base.lighter(104))
    with QPainter(button) as p:
        p.setRenderHint(QPainter.Antialiasing)
        if not button.isEnabled():
            p.setOpacity(.48)
        p.setPen(Qt.NoPen)
        p.setBrush(paint)
        p.drawRoundedRect(track, radius, radius)
        edge = QPainterPath()
        edge.addRoundedRect(thumb, h / 2, h / 2)
        # Keep the penumbra inside the indicator even at full extension.
        for spread, alpha in ((1.05, 12), (.68, 20), (.32, 27)):
            spread *= 1 - .58 * lift
            drop = .72 - .38 * lift
            p.setBrush(_color('#07142b', round(alpha * (1 - .55 * lift))))
            shadow = thumb.adjusted(-spread, drop - spread, spread, drop + spread)
            p.drawRoundedRect(shadow, shadow.height() / 2, shadow.height() / 2)
        if lift > .01:
            # Magnify the track through the moving lens. Only vector paths
            # are sampled here, so dragging never captures or blurs the desktop.
            p.save()
            p.setClipPath(edge)
            p.translate(cx, cy)
            p.scale(1 + .22 * lift, 1 + .035 * lift)
            p.translate(-cx + (t - .5) * 3, -cy)
            p.setBrush(paint)
            p.drawRoundedRect(track, radius, radius)
            p.restore()
        fill = QLinearGradient(thumb.topLeft(), thumb.bottomLeft())
        for stop, alpha in ((0, 184), (.24, 102), (.54, 32), (.82, 69), (1, 165)):
            fill.setColorAt(stop, _color('#ffffff', round(255 - (255 - alpha) * lift)))
        p.fillPath(edge, fill)
        if lift > .01:
            p.save()
            p.setClipPath(edge)
            _wash(p, thumb, thumb.left() + w * (.28 + .42 * t), cy - h * .39,
                  w * .5, '#ffffff', round(121 * lift))
            _wash(p, thumb, thumb.left() + w * (.71 - .36 * t), cy + h * .5,
                  w * .3, '#e3faff', round(109 * lift))
            p.restore()
            _rim(p, thumb, h / 2, False, 1.25 * lift)
        if button.hasFocus() and button.window().testAttribute(Qt.WA_KeyboardFocusChange):
            p.setPen(QPen(QColor('#83ddff' if dark else '#005cc9'), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(track.adjusted(-.9, -1, .9, 1), radius + 1, radius + 1)


class SwitchLens(QObject):
    """Optional glass for a Fluent switch. Only a completed gesture commits a change."""

    def __init__(self, button):
        super().__init__(button)
        self._animation = None
        self._press = None
        self._dragging = False
        self._position = float(button.isChecked())
        self._lift = 0.
        button.toggled.connect(self._toggled)
        # The 2 px margin around the indicator is also clickable in Fluent.
        button.installEventFilter(self)
        button.parentWidget().installEventFilter(self)

    def _reset(self):
        if self._animation:
            self._animation.stop()
        button = self.parent()
        if self._press is not None:
            button.setDown(False)
        self._press = None
        self._position = float(button.isChecked())
        self._lift = 0.

    def _animate(self, *, hold=False, tap=False):
        if self._animation is None:
            self._animation = QVariantAnimation(self)
            self._animation.setStartValue(0.)
            self._animation.setEndValue(1.)
            self._animation.valueChanged.connect(self._tick)
        self._animation.stop()
        self._hold = hold
        self._tap = tap
        self._start = self._position
        self._goal = float(self.parent().isChecked())
        self._height = self._lift
        self._animation.setDuration(135 if hold else 310 if tap else 225)
        self._animation.start()

    def _tick(self, t):
        if self._hold:
            self._lift = 1 - (1 - self._height) * (1 - t) ** 3
        else:
            # Ease back through the stop by about one logical pixel.
            spring = 1 + (t - 1) ** 2 * (2.45 * (t - 1) + 1.45)
            self._position = self._start + (self._goal - self._start) * spring
            if self._tap and t < .26:
                self._lift = 1 - (1 - self._height) * (1 - t / .26) ** 3
            else:
                u = (t - .26) / .74 if self._tap else t
                self._lift = (1. if self._tap else self._height) * (1 - u * u * (3 - 2 * u))
        self.parent().update()

    def _toggled(self, checked):
        button = self.parent()
        if not (getattr(button.window(), '_glass', None) and button.isVisible() and button.isEnabled()):
            self._reset()
        elif self._press is not None:
            # A programmatic state change takes precedence over an unfinished drag.
            self._reset()
        else:
            self._animate(tap=True)

    def _drag(self, x):
        if abs(x - self._press) >= 3:
            self._dragging = True
        if self._dragging:
            width = self.parent().width()
            self._position = max(0., min(1., .5 + (x / width - .5) * 2.75))
            self.parent().update()

    def eventFilter(self, obj, event):
        kind = event.type()
        button = self.parent()
        if kind == QEvent.Paint:
            if obj is not button:
                return False
            scene = getattr(button.window(), '_glass', None)
            if scene is None:
                return False
            if self._press is None and not (self._animation and self._animation.state() == QVariantAnimation.Running):
                self._position = float(button.isChecked())
            _paint_switch(button, scene.dark, self._position, self._lift)
            return True
        if kind in (QEvent.Hide, QEvent.EnabledChange, QEvent.WindowDeactivate):
            if obj is button:
                self._reset()
            return False
        if self._press is not None:
            if kind in (QEvent.FocusOut, QEvent.UngrabMouse):
                self._reset()
                button.update()
            elif kind in (QEvent.ShortcutOverride, QEvent.KeyPress, QEvent.KeyRelease):
                if event.key() in (Qt.Key_Escape, Qt.Key_Space):
                    if kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                        self._reset()
                        button.update()
                    event.accept()
                    return True
        # Fluent's container also handles mouse releases. Consume them in
        # either style, even after cancellation, so they cannot toggle twice.
        if kind not in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
                        QEvent.MouseMove, QEvent.MouseButtonRelease):
            return False
        if not button.isEnabled():
            return True
        scene = getattr(button.window(), '_glass', None)
        x = event.position().x() - (0 if obj is button else button.x())
        if kind == QEvent.MouseMove:
            if self._press is None:
                return False
            self._drag(x)
        elif event.button() != Qt.LeftButton:
            return True
        elif kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            if not obj.rect().contains(event.position().toPoint()):
                return True
            # Focus may synchronously finish an editor and hide, disable or
            # reset this switch. Never re-arm a gesture cancelled by that edit.
            self._press = x
            self._dragging = False
            button.setFocus(Qt.MouseFocusReason)
            if (self._press is None or not button.isEnabled() or not button.isVisible()
                    or button.window().focusWidget() is not button):
                self._reset()
                return True
            button.setDown(True)
            if scene:
                self._animate(hold=True)
        elif self._press is not None:
            self._drag(x)
            self._press = None
            button.setDown(False)
            goal = self._position >= .5 if self._dragging else not button.isChecked()
            if obj.rect().contains(event.position().toPoint()) and goal != button.isChecked():
                button.click()
            elif scene:
                self._animate()
            else:
                self._reset()
        return True


def attach_switch(indicator):
    SwitchLens(indicator)


def stylesheet(dark, frosted=False):
    """Keep content surfaces quieter than the floating navigation layer."""
    if dark:
        palette = dict(canvas='rgba(8, 17, 39, 157)', panel='rgba(15, 26, 51, 180)',
                       inset='rgba(116, 163, 208, 21)', line='rgba(185, 222, 255, 32)',
                       shine='rgba(203, 237, 255, 60)', muted='#becde3',
                       badge='rgba(215, 234, 255, 26)', accent='#75ceff', text='#f2f7ff')
    else:
        palette = dict(canvas='rgba(244, 249, 255, 125)', panel='rgba(255, 255, 255, 157)',
                       inset='rgba(239, 247, 255, 167)', line='rgba(69, 103, 159, 36)',
                       shine='rgba(255, 255, 255, 219)', muted='#495b74',
                       badge='rgba(97, 129, 185, 25)', accent='#0868c7', text='#122544')
    if frosted and dark:
        palette.update(canvas='rgba(7, 15, 33, 69)', panel='rgba(12, 22, 43, 83)',
                       line='rgba(202, 224, 255, 46)', muted='#d0dcef',
                       badge='rgba(5, 16, 37, 69)')
    elif frosted:
        palette.update(canvas='rgba(244, 249, 255, 74)', panel='rgba(255, 255, 255, 97)',
                       inset='rgba(242, 248, 255, 80)', muted='#344965',
                       badge='rgba(255, 255, 255, 97)')
    return """
    #shell {background:transparent}
    #bar, #toolbar, #sidebar, #segmented {background:transparent; border:none}
    #content, #panel, #inset {
        background:%(panel)s; border:1px solid %(line)s; border-top-color:%(shine)s;
        border-radius:19px}
    #content {background:%(canvas)s; border-radius:23px}
    #inset {background:%(inset)s; border-radius:14px}
    #divider {background:%(line)s}
    QLabel[ink="text"] {color:%(text)s}
    QLabel[ink="dim"], QPushButton[kind="task"] QLabel[ink="dim"] {color:%(muted)s}
    QLabel[ink="chip"], QLabel[ink="count"] {
        background:%(badge)s; border:none; color:%(text)s; border-radius:9px}
    QLabel[ink="hotkey"] {border-radius:8px; color:white}
    QLabel[ink="line"] {border-bottom:2px solid %(accent)s}
    QLineEdit[automation="true"], QDateTimeEdit[automation="true"] {
        background:%(badge)s; color:%(text)s; border-color:%(line)s; border-radius:10px}
    """ % palette
