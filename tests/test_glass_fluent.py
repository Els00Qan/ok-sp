"""Exercise Fluent's own styles, popup windows and event handlers offscreen."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QLineEdit,
                               QListWidget, QMenu, QRadioButton, QSpinBox, QVBoxLayout, QWidget)
from qfluentwidgets import (CheckBox, ComboBox, DoubleSpinBox, LineEdit, ListWidget,
                            RadioButton, RoundMenu, SpinBox)

import glass_fluent
import glass_surfaces
from liquid_glass import Scene


class FluentGlassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        glass_surfaces.install()

    def setUp(self):
        if self.qt.platformName() != 'offscreen':
            self.skipTest('Popup interaction tests require offscreen Qt')
        self.root = QWidget()
        self.root._glass = None
        self.layout = QVBoxLayout(self.root)
        self.root.resize(320, 340)
        self.addCleanup(self.dispose)

    def dispose(self):
        self.root.close()
        self.root.deleteLater()
        self.qt.sendPostedEvents(None, QEvent.DeferredDelete)

    def apply(self, scene):
        self.root._glass = scene
        glass_fluent.apply(self.root)
        self.qt.processEvents()

    def test_round_trip_preserves_local_styles_colors_and_values(self):
        combo, spin, decimal, edit = ComboBox(), SpinBox(), DoubleSpinBox(), LineEdit()
        check, radio, rows = CheckBox('中文'), RadioButton('English'), ListWidget()
        controls = (combo, spin, decimal, edit, check, radio, rows)
        for widget in controls:
            self.layout.addWidget(widget)
        combo.addItems(['一次', 'Every day'])
        combo.setStyleSheet(combo.styleSheet() + '\nComboBox { padding-left:13px }')
        spin.setValue(7)
        edit.setText('Input')
        edit.setClearButtonEnabled(True)
        edit.setCustomFocusedBorderColor('red', 'green')
        check.setCheckedColor('green', 'yellow')
        radio.setTextColor('red', 'blue')
        radio.setIndicatorColor('green', 'red')
        rows.addItems(['A', 'B'])
        rows.setCurrentRow(1)
        rows.setCheckedColor('red', 'green')
        self.root.show()
        self.qt.processEvents()

        def state():
            return ([w.styleSheet() for w in controls + (spin.upButton, edit.clearButton)],
                    edit.lightFocusedBorderColor, spin.darkFocusedBorderColor, check.lightCheckedColor,
                    radio.darkTextColor, radio.lightIndicatorColor, rows.delegate.darkCheckedColor)

        original = state()
        signals = [QSignalSpy(s) for s in (combo.currentIndexChanged, spin.valueChanged,
                   decimal.valueChanged, edit.textChanged, check.toggled, radio.toggled, rows.currentRowChanged)]
        geometry = [w.geometry() for w in controls]
        self.apply(Scene(True))
        glass = state()
        for before, after in zip(original[0], glass[0]):
            self.assertTrue(after.startswith(before))
        self.assertNotEqual(original, glass)
        self.assertEqual([w.geometry() for w in controls], geometry)
        self.apply(Scene(True))
        self.assertEqual(state(), glass)
        self.apply(Scene(True, frosted=True))
        self.assertNotEqual(state()[0][0], glass[0][0])
        self.apply(Scene(False))
        self.assertNotEqual(state()[0][0], glass[0][0])
        self.apply(None)
        self.assertEqual(state(), original)
        self.assertFalse(any(spy.count() for spy in signals))

    def test_new_controls_follow_their_window_and_leave_native_widgets_alone(self):
        native = [cls(self.root) for cls in (QCheckBox, QRadioButton, QComboBox, QLineEdit,
                                             QSpinBox, QListWidget, QMenu)]
        # A parented window, outside the application's automatic QDialog theme.
        other = QWidget(self.root, Qt.Window)
        child = LineEdit(other)
        classic = child.styleSheet()
        self.root.show()
        self.qt.processEvents()
        native_styles = [w.styleSheet() for w in native]
        self.apply(Scene(True))
        self.assertEqual([w.styleSheet() for w in native], native_styles)
        late = LineEdit(self.root)
        late.show()
        self.assertNotEqual(late.styleSheet(), classic)
        self.assertEqual(child.styleSheet(), classic)
        other._glass = Scene(False)
        glass_fluent.apply(other)
        light = child.styleSheet()
        self.assertNotEqual(light, late.styleSheet())
        self.apply(None)
        self.assertEqual(late.styleSheet(), classic)
        self.assertEqual(child.styleSheet(), light)
        self.assertEqual([w.styleSheet() for w in native], native_styles)

    def test_library_rebuild_and_reparent_preserve_the_new_base(self):
        combo = ComboBox(self.root)
        self.root.show()
        self.apply(Scene(True))
        # A global Fluent refresh replaces local QSS even if the resolved
        # dark/light theme hasn't changed.
        new_base = 'ComboBox { padding-left:15px }'
        combo.setStyleSheet(new_base)
        self.apply(Scene(True))
        self.assertTrue(combo.styleSheet().startswith(new_base))
        self.assertIn('qlineargradient', combo.styleSheet())
        outside = QWidget()
        self.addCleanup(outside.close)
        combo.setParent(outside)
        outside.show()
        combo.show()
        self.assertEqual(combo.styleSheet(), new_base)

    def test_dropdown_selection_and_cancel_use_the_original_menu(self):
        combo = ComboBox()
        combo.addItems(['中文', 'English', 'Disabled'])
        combo.setItemEnabled(2, False)
        self.layout.addWidget(combo)
        self.apply(Scene(True))
        self.root.show()
        self.qt.processEvents()
        changes = QSignalSpy(combo.currentIndexChanged)
        QTest.mouseClick(combo, Qt.LeftButton)
        menu = self.qt.activePopupWidget()
        self.assertIsInstance(menu, RoundMenu)
        self.assertIs(menu, combo.dropMenu)
        self.assertFalse(menu.view.item(2).flags() & Qt.ItemIsEnabled)
        dark = menu.styleSheet()
        self.apply(Scene(False))
        self.assertNotEqual(menu.styleSheet(), dark)
        view = menu.view
        pos = view.visualItemRect(view.item(1)).center()
        QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, pos)
        self.qt.processEvents()
        self.assertEqual(combo.currentIndex(), 1)
        QTest.mouseClick(combo, Qt.LeftButton)
        popup = self.qt.activePopupWidget()
        self.assertIsInstance(popup, RoundMenu)
        QTest.keyClick(popup, Qt.Key_Escape)
        self.assertIsNone(self.qt.activePopupWidget())
        self.assertEqual(changes.count(), 1)

    @patch.object(QApplication, 'clipboard')
    def test_keyboard_focus_and_edit_context_menus(self, clipboard):
        # Qt's offscreen clipboard starts without a QMimeData, which the
        # stock Fluent edit menu assumes is present.
        clipboard.return_value.mimeData.return_value.hasText.return_value = True
        edit, spin, check, rows = LineEdit(), SpinBox(), CheckBox('Select'), ListWidget()
        rows.addItems(['First', 'Second'])
        rows.setCurrentRow(0)
        for w in (edit, spin, check, rows):
            self.layout.addWidget(w)
        self.root.show()
        self.root.activateWindow()
        self.apply(Scene(True))
        edit.setFocus()
        QTest.keyClicks(edit, 'abc')
        QTest.keyClick(edit, Qt.Key_A, Qt.ControlModifier)
        self.assertEqual(edit.selectedText(), 'abc')
        self.apply(Scene(False))
        self.assertTrue(edit.hasFocus())
        self.assertEqual(edit.selectedText(), 'abc')
        for w in (edit, spin):
            w.setFocus()
            pos = w.rect().center()
            self.qt.sendEvent(w, QContextMenuEvent(QContextMenuEvent.Mouse, pos, w.mapToGlobal(pos)))
            menu = self.qt.activePopupWidget()
            self.assertIsInstance(menu, RoundMenu)
            self.assertIn('qlineargradient', menu.styleSheet())
            QTest.keyClick(menu, Qt.Key_Escape)
            self.qt.processEvents()
        for w, key in ((spin, Qt.Key_Up), (check, Qt.Key_Space), (rows, Qt.Key_Down)):
            w.setFocus()
            QTest.keyClick(w, key)
        self.assertEqual(spin.value(), 1)
        self.assertTrue(check.isChecked())
        self.assertEqual(rows.currentRow(), 1)
