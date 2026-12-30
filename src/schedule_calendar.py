"""Local theme for the schedule editor's native Qt calendar popup."""
from PySide6.QtCore import QDate, QEvent, QLocale, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QTextCharFormat
from PySide6.QtWidgets import QCalendarWidget, QDateTimeEdit, QMenu
from qfluentwidgets import FluentIcon as Icon, Theme, isDarkTheme

import i18n
from panel_kit import DARK, LIGHT


class ScheduleDateTimeEdit(QDateTimeEdit):
    def __init__(self, value):
        super().__init__(value)
        self.setCalendarPopup(True)
        self._calendar = _Calendar(self)
        self.setCalendarWidget(self._calendar)
        # Both popup windows need their own alpha channel for rounded edges.
        for popup in (self._calendar.window(), self._calendar.findChild(QMenu)):
            popup.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
            popup.setAttribute(Qt.WA_TranslucentBackground)
        self._localize()
        i18n.on_change(self._localize)
        self._theme = None
        self._recolor()

    def _localize(self):
        locale = QLocale(i18n.get_language())
        self.setLocale(locale)
        self._calendar.setLocale(locale)
        # Reposition Qt's keyboard cursor when the first weekday changes.
        self._calendar.setSelectedDate(self._calendar.selectedDate())

    def changeEvent(self, event):
        super().changeEvent(event)
        # The shell reapplies its stylesheet on both theme and glass changes.
        if event.type() == QEvent.StyleChange and hasattr(self, '_theme'):
            self._recolor()

    def _recolor(self):
        scene = getattr(self.window(), '_glass', None)
        dark = scene.dark if scene else isDarkTheme()
        glass = scene is not None
        if self._theme == (dark, glass):
            return
        self._theme = dark, glass
        theme = Theme.DARK if dark else Theme.LIGHT
        self.setStyleSheet(f"""
            QDateTimeEdit {{selection-background-color:#0867cc; selection-color:white}}
            QDateTimeEdit::drop-down {{subcontrol-origin:padding; subcontrol-position:right center;
                                      background:transparent; width:28px; border:none}}
            QDateTimeEdit::down-arrow {{image:url({Icon.CHEVRON_DOWN_MED.path(theme)});
                                       width:12px; height:12px}}
        """)
        self._calendar.recolor(dark, glass, theme)


class _Calendar(QCalendarWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.setMinimumSize(316, 274)
        self.layout().setContentsMargins(8, 8, 8, 8)

    def recolor(self, dark, glass, theme):
        c = DARK if dark else LIGHT
        bg, ink, surface = c['panel'], c['ink'], c['chip']
        hover, edge, self._today = c['selected'], c['edge'], c['blue']
        if glass:
            bg, ink = ('#13223e', '#f2f7ff') if dark else ('#f6faff', '#122544')
            surface, hover = ('#21385b', '#2b4a70') if dark else ('#e8f2ff', '#d6eaff')
            edge, self._today = ('#405a7d', '#83d6ff') if dark else ('#bfd4eb', '#0868c7')
        weekend = '#ffa5b8' if dark else '#ad2851'
        accent = '#0867cc'
        palette = self.palette()
        for role, color in ((QPalette.Window, bg), (QPalette.Base, bg),
                            (QPalette.Button, surface), (QPalette.ButtonText, ink),
                            (QPalette.WindowText, ink), (QPalette.Text, ink),
                            (QPalette.Highlight, accent), (QPalette.HighlightedText, '#ffffff')):
            palette.setColor(role, QColor(color))
        palette.setColor(QPalette.Disabled, QPalette.Text, QColor(c['dim']))
        self.setPalette(palette)
        # Popup windows do not inherit the editor's palette on every Qt style.
        self.findChild(QMenu).setPalette(palette)
        header = QTextCharFormat()
        header.setBackground(QColor(bg))
        self.setHeaderTextFormat(header)
        days = QTextCharFormat()
        days.setForeground(QColor(weekend))
        for day in (Qt.Saturday, Qt.Sunday):
            self.setWeekdayTextFormat(day, days)
        navigation = surface
        shine = edge
        if glass:
            top = '#314b71' if dark else '#ffffff'
            shine = '#91b5d8' if dark else '#ffffff'
            navigation = f'qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {top},stop:1 {surface})'
        self.setStyleSheet(f"""
            QCalendarWidget {{background:{bg}; color:{ink}; border:1px solid {edge};
                              border-top-color:{shine}; border-radius:{18 if glass else 12}px}}
            #qt_calendar_navigationbar {{background:{navigation}; border-radius:10px}}
            QToolButton {{background:transparent; color:{ink}; border:none;
                          border-radius:8px; padding:4px 8px; min-height:24px; font-weight:600}}
            QToolButton:hover, QToolButton:focus, QToolButton:pressed {{background:{hover}}}
            QToolButton:disabled {{color:{c['dim']}}}
            #qt_calendar_prevmonth {{qproperty-icon:url({Icon.LEFT_ARROW.path(theme)})}}
            #qt_calendar_nextmonth {{qproperty-icon:url({Icon.RIGHT_ARROW.path(theme)})}}
            #qt_calendar_monthbutton::menu-indicator {{
                image:url({Icon.CHEVRON_DOWN_MED.path(theme)}); subcontrol-position:right center;
                width:10px; height:10px}}
            QTableView {{background:{bg}; color:{ink}; border:none; outline:none;
                         selection-background-color:transparent; selection-color:{ink}}}
            QTableView:disabled {{color:{c['dim']}}}
            QTableView::item:hover:!selected, QTableView::item:focus:!selected {{
                background:{hover}; border-radius:8px}}
            QSpinBox, QMenu {{background:{bg}; color:{ink}; border:1px solid {edge}}}
            QSpinBox {{border-radius:6px; selection-background-color:{accent}; selection-color:white}}
            QSpinBox::up-button, QSpinBox::down-button {{background:{hover}; width:16px; border:none}}
            QSpinBox::up-arrow {{image:url({Icon.UP.path(theme)}); width:10px; height:10px}}
            QSpinBox::down-arrow {{image:url({Icon.DOWN.path(theme)}); width:10px; height:10px}}
            QMenu {{padding:5px; border-radius:11px; border-top-color:{shine}}}
            QMenu::item {{padding:5px 15px; border-radius:6px}}
            QMenu::item:selected {{background:{accent}; color:white}}
            QMenu::item:disabled {{color:{c['dim']}}}
        """)

    def paintCell(self, painter, rect, date):
        selected = date == self.selectedDate()
        today = date == QDate.currentDate()
        if not (selected or today):
            return super().paintCell(painter, rect, date)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        diameter = min(rect.width(), rect.height()) - 3
        circle = QRectF(0, 0, diameter, diameter)
        circle.moveCenter(QRectF(rect).center())
        painter.setPen(QPen(QColor(self._today), 1.5) if today else Qt.NoPen)
        painter.setBrush(self.palette().highlight() if selected else Qt.NoBrush)
        painter.drawEllipse(circle)
        painter.setPen(QColor('#ffffff' if selected else self._today))
        font = painter.font()
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignCenter, str(date.day()))
        painter.restore()
