"""Exercise the real Qt popup without creating a scheduler or starting a task."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QDate, QDateTime, QPoint, QTime, Qt
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QSpinBox, QTableView, QToolButton, QWidget

import i18n
import liquid_glass
import panel_kit
from schedule_calendar import ScheduleDateTimeEdit


class ScheduleCalendarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(i18n.set_language, i18n.get_language())
        i18n.set_language('zh_CN')
        self.root = QWidget()
        self.addCleanup(self.root.close)
        self.root.setAttribute(Qt.WA_DontShowOnScreen)
        self.initial = QDateTime(QDate(2026, 12, 17), QTime(17, 32))
        self.edit = ScheduleDateTimeEdit(self.initial)
        self.edit.setProperty('automation', True)
        self.edit.setDisplayFormat('yyyy-MM-dd ddd HH:mm')
        self.edit.setParent(self.root)
        self.edit.setGeometry(10, 10, 232, 34)
        self.calendar = self.edit.calendarWidget()
        self.popup = self.calendar.window()
        self.popup.setAttribute(Qt.WA_DontShowOnScreen)
        self.table = self.calendar.findChild(QTableView)
        self.style(True, True)
        self.root.show()
        self.app.processEvents()
        QTest.mouseClick(self.edit, Qt.LeftButton, pos=QPoint(218, 17))
        self.app.processEvents()
        self.assertTrue(self.popup.isVisible())

    def style(self, dark, glass):
        self.root._glass = SimpleNamespace(dark=dark) if glass else None
        sheet = panel_kit.stylesheet(panel_kit.DARK if dark else panel_kit.LIGHT)
        with patch('schedule_calendar.isDarkTheme', return_value=dark):
            self.root.setStyleSheet(sheet + (liquid_glass.stylesheet(dark) if glass else ''))
            self.app.processEvents()

    def test_open_popup_and_month_menu_follow_theme_without_changing_time(self):
        menu = self.calendar.findChild(QMenu)
        for dark, glass in ((True, True), (False, True), (False, False), (True, False)):
            self.style(dark, glass)
            for widget in (self.table.viewport(), menu):
                self.assertEqual(widget.palette().color(QPalette.Base).lightness() < 128, dark)
            self.assertEqual(self.calendar.headerTextFormat().background().color().lightness() < 128, dark)
            self.assertEqual(self.popup.grab().toImage().pixelColor(0, 0).alpha(), 0)
            self.assertEqual(self.edit.dateTime(), self.initial)

    def test_locale_switch_realigns_cursor_and_keyboard_selection_preserves_time(self):
        for language in ('en_US', 'zh_CN', 'en_US'):
            i18n.set_language(language)
            self.assertEqual(self.calendar.locale().name(), language)
            self.assertEqual(self.table.currentIndex().data(), self.initial.date().day())
            self.assertEqual(self.edit.dateTime(), self.initial)
        QTest.keyClick(self.table, Qt.Key_Right)
        QTest.keyClick(self.table, Qt.Key_Return)
        self.assertFalse(self.popup.isVisible())
        self.assertEqual(self.edit.dateTime(), self.initial.addDays(1))

    def test_browsing_month_and_year_does_not_commit_a_date(self):
        def click(name):
            QTest.mouseClick(self.calendar.findChild(QToolButton, 'qt_calendar_' + name), Qt.LeftButton)
        click('nextmonth')
        self.assertEqual((self.calendar.yearShown(), self.calendar.monthShown()), (2027, 1))
        click('prevmonth')
        click('yearbutton')
        year = self.calendar.findChild(QSpinBox)
        self.assertTrue(year.isVisible())
        QTest.keyClick(year, Qt.Key_Up)
        QTest.keyClick(year, Qt.Key_Return)
        self.assertEqual((self.calendar.yearShown(), self.calendar.monthShown()), (2027, 12))
        QTest.keyClick(self.table, Qt.Key_Escape)
        self.assertFalse(self.popup.isVisible())
        self.assertEqual(self.edit.dateTime(), self.initial)
