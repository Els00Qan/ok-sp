"""Regression coverage for native Qt widgets embedded in the glass application."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QRect, Qt, QTime
from PySide6.QtGui import QPalette
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QAbstractScrollArea, QApplication, QBoxLayout, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QInputDialog, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QStyle, QStyleOptionSpinBox, QTreeView,
    QVBoxLayout, QWidget,
)
from qfluentwidgets import ComboBox

import glass_styles
import glass_surfaces
import i18n
import liquid_glass
import panel_kit
from axis_page import AxisImportDialog
from axis_workshop import AxisWorkshopDialog
from launcher_ui import LauncherDialog
from role_policy import Policies
from server_profile import DEFAULT
from update_ui import PackageSettings
from server_ui import ServerDialog


class GlassSurfaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        if cls.qt.platformName() != 'offscreen':
            raise unittest.SkipTest('Qt popup interaction needs the offscreen platform')

    def setUp(self):
        self.root = QWidget()
        self.root.setAttribute(Qt.WA_DontShowOnScreen)
        self.manager = glass_surfaces.install()
        self.original = self.manager.current
        self.original_files = self.qt.testAttribute(Qt.AA_DontUseNativeDialogs)
        self.addCleanup(i18n.set_language, i18n.get_language())
        self.addCleanup(self.dispose)
        self.switch(True)
        self.root.show()

    def dispose(self):
        self.root.close()
        self.root.deleteLater()
        self.qt.sendPostedEvents(None, QEvent.DeferredDelete)
        self.manager.current = self.original
        self.qt.setAttribute(Qt.AA_DontUseNativeDialogs, self.original_files)

    def switch(self, dark, frosted=False):
        self.root._glass = None if dark is None else liquid_glass.Scene(dark, frosted)
        glass_surfaces.apply(self.root)
        self.qt.processEvents()

    def show(self, dialog):
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        self.qt.processEvents()
        self.qt.processEvents()

    def test_only_the_resized_owners_transient_menu_closes(self):
        dialog = QDialog(self.root)
        self.show(dialog)
        menu = QMenu(dialog)
        menu.addAction('preview')
        menu.popup(dialog.mapToGlobal(dialog.rect().center()))
        self.qt.processEvents()
        self.root.resize(self.root.width() + 12, self.root.height())
        self.qt.processEvents()
        self.assertTrue(menu.isVisible())
        dialog.resize(dialog.width() + 12, dialog.height())
        self.qt.processEvents()
        self.assertFalse(menu.isVisible())
        self.assertTrue(dialog.isVisible())

    def test_classic_text_actions_keep_padding_without_widening_icon_buttons(self):
        self.switch(None)
        self.root.setStyleSheet(panel_kit.stylesheet(panel_kit.DARK))
        layout = QVBoxLayout(self.root)
        for kind, text in (('small', 'Refresh Logs'), ('filter', 'Keep Both')):
            button = panel_kit.Button(kind, text, tr=False)
            layout.addWidget(button)
            button.ensurePolished()
            self.assertGreaterEqual(button.sizeHint().width(),
                                    button.fontMetrics().horizontalAdvance(text) + 16)
        icon = panel_kit.Button('small', height=32)
        layout.addWidget(icon)
        icon.ensurePolished()
        self.assertFalse(icon.property('withText'))

    def test_wrapped_dialog_text_follows_the_surface_contrast(self):
        dialog = QDialog(self.root)
        box = QVBoxLayout(dialog)
        message = panel_kit.Wrapped('Word-wrapped message')
        box.addWidget(message)
        self.show(dialog)
        for dark in (True, False, True):
            self.switch(dark)
            self.assertEqual(message.palette().color(QPalette.WindowText).name(),
                             glass_styles.tokens(dark)['ink'])

    def test_shrinking_recorder_preserves_repeat_and_name(self):
        for language in ('zh_CN', 'en_US'):
            with self.subTest(language=language):
                i18n.set_language(language)
                dialog = AxisImportDialog(self.root, record=True)
                self.show(dialog)
                dialog.name.setText('New rotation')
                for width in (900, 1, 780, 1):
                    dialog.resize(width, 420)
                    for _ in range(3):
                        self.qt.processEvents()
                    self.assertGreaterEqual(dialog.repeat.width(), dialog.repeat.minimumSizeHint().width())
                    self.assertGreaterEqual(dialog.name.width(), 120)
                    self.assertEqual(dialog.name.text(), 'New rotation')
                    for item in (dialog.name, dialog.repeat, dialog.confirm):
                        self.assertTrue(dialog.rect().contains(item.mapTo(dialog, item.rect().bottomRight())))
                dialog.close()

    def test_open_nested_dialog_retains_edits_and_inline_styles(self):
        outer = QDialog(self.root)
        nested = QDialog(outer)
        nested.setStyleSheet('QLabel#note {font-weight:600}')
        layout = QVBoxLayout(nested)
        edit = QPlainTextEdit()
        edit.setPlainText('E → Q')
        edit.selectAll()
        layout.addWidget(edit)
        choice = ComboBox()
        choice.addItems(['A', 'B'])
        choice.setCurrentIndex(1)
        layout.addWidget(choice)
        self.show(outer)
        self.show(nested)
        changes = QSignalSpy(choice.currentIndexChanged)
        edits = QSignalSpy(edit.textChanged)
        original = nested.styleSheet()
        fluent = choice.styleSheet()
        # Fluent can rebuild its own style when following an unchanged OS theme.
        choice.setStyleSheet('')
        self.switch(True, True)
        self.assertIs(nested._glass, self.root._glass)
        self.assertTrue(choice.styleSheet())
        for mode in (False, None, True, False, True):
            self.switch(mode)
            for dialog in (outer, nested):
                self.assertIs(dialog._glass, self.root._glass)
            self.assertEqual(nested.styleSheet().count('QLabel#note'), 1)
            self.assertEqual(edit.textCursor().selectedText(), 'E → Q')
            self.assertEqual(choice.currentIndex(), 1)
        self.assertEqual(original, nested.styleSheet())
        self.assertTrue(fluent)
        self.assertEqual(changes.count() + edits.count(), 0)

    def test_cpp_owned_popup_does_not_accumulate_or_restore_old_glass(self):
        dialog = QDialog(self.root)
        combo = QComboBox(dialog)
        combo.addItems(['One', 'Two', 'Three'])
        combo.resize(150, 36)
        self.show(dialog)
        seen = {}
        for mode in (True, False, True, None, False, None):
            self.switch(mode)
            combo.showPopup()
            self.qt.processEvents()
            # Deliberately do not retain a Python wrapper between popup shows.
            css = combo.view().window().styleSheet()
            if mode is None:
                self.assertEqual(css, '')
            else:
                self.assertEqual(css.count(glass_styles.flyout(mode)), 1)
                self.assertEqual(css, seen.setdefault(mode, css))
                self.assertNotEqual(combo.view().palette().color(QPalette.Text),
                                    combo.view().palette().color(QPalette.Base))
            combo.hidePopup()
        self.assertEqual(combo.currentIndex(), 0)

    def test_context_menu_is_rounded_and_close_does_not_apply_an_action(self):
        menu = QMenu(self.root)
        action = menu.addAction('Action')
        triggered = QSignalSpy(action.triggered)
        menu.popup(self.root.pos())
        self.qt.processEvents()
        self.assertTrue(menu.isVisible())
        self.assertIn(glass_styles.flyout(True), menu.styleSheet())
        self.assertEqual(menu.grab().toImage().pixelColor(0, 0).alpha(), 0)
        QTest.keyClick(menu, Qt.Key_Escape)
        self.assertFalse(menu.isVisible())
        self.assertEqual(triggered.count(), 0)
        self.switch(None)
        self.assertEqual(menu.styleSheet(), '')

    def test_offscreen_dialog_is_repositioned_only_on_show(self):
        dialog = QDialog(self.root)
        area = self.qt.primaryScreen().availableGeometry()
        dialog.resize(240, 132)
        dialog.move(area.right() - 18, area.bottom() - 20)
        self.show(dialog)
        self.assertTrue(area.contains(dialog.frameGeometry()))
        dialog.move(area.left() - 12, area.top() + 22)
        moved = dialog.pos()
        self.switch(False)
        self.assertEqual(dialog.pos(), moved)
        dialog.hide()
        self.show(dialog)
        self.assertTrue(area.contains(dialog.frameGeometry()))

    def test_prompt_default_and_escape_are_not_rewired(self):
        box = QMessageBox(QMessageBox.Question, 'Title', 'Continue?',
                          QMessageBox.Yes | QMessageBox.No, self.root)
        box.setDefaultButton(QMessageBox.No)
        self.show(box)
        self.switch(False)
        self.assertIs(box.defaultButton(), box.button(QMessageBox.No))
        QTest.keyClick(box, Qt.Key_Escape)
        self.assertIs(box.clickedButton(), box.button(QMessageBox.No))
        prompt = QInputDialog(self.root)
        prompt.setTextValue('Existing')
        self.show(prompt)
        self.switch(True)
        self.assertEqual(prompt.textValue(), 'Existing')
        QTest.keyClick(prompt, Qt.Key_Escape)
        self.assertEqual(prompt.result(), QDialog.Rejected)

    def short_dialog(self, cls, *args, **kwargs):
        # 1280 x 720 at 150% DPI with a 48 logical pixel taskbar.
        with patch.object(cls, 'screen') as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 853, 432)
            dialog = cls(self.root, *args, **kwargs)
        self.show(dialog)
        return dialog

    def assert_short_dialog(self, dialog, *controls):
        self.qt.processEvents()
        self.assertLessEqual(dialog.height(), 432 - 52)  # reserve the native frame
        self.assertLessEqual(dialog.width(), 853 - 24)
        for item in controls:
            self.assertTrue(item.isVisibleTo(dialog))
            self.assertTrue(dialog.rect().contains(item.mapTo(dialog, item.rect().bottomRight())))

    def test_small_rotation_form_scrolls_without_hiding_the_footer(self):
        i18n.set_language('en_US')
        with patch.object(AxisImportDialog, 'screen') as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 640, 312)
            dialog = AxisImportDialog(self.root)
        self.show(dialog)
        dialog.notes.setPlainText('Review the rotation')
        dialog.notes.show()
        self.qt.processEvents()
        scroll = dialog.findChild(QAbstractScrollArea, 'scroll')
        self.assertIsNotNone(scroll)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertLessEqual(dialog.height(), 312 - 52)
        pos = dialog.confirm.mapTo(dialog, dialog.confirm.rect().bottomRight())
        self.assertTrue(dialog.rect().contains(pos))
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
        self.qt.processEvents()
        self.assertTrue(scroll.viewport().rect().contains(dialog.notes.mapTo(
            scroll.viewport(), dialog.notes.rect().center())))
        self.assertEqual(pos, dialog.confirm.mapTo(dialog, dialog.confirm.rect().bottomRight()))

    def test_narrow_rotation_preview_keeps_both_options_and_pinned_actions(self):
        for lang in ('zh_CN', 'en_US'):
            with self.subTest(lang=lang), patch.object(AxisImportDialog, 'screen') as screen:
                i18n.set_language(lang)
                screen.return_value.availableGeometry.return_value = QRect(0, 0, 640, 432)
                dialog = AxisImportDialog(self.root)
                self.show(dialog)
                dialog.notes.setPlainText('Timing' * 15)
                dialog.notes.show()
                dialog.status.setText('Review the hold estimate')
                self.qt.processEvents()
                scroll = dialog.findChild(QAbstractScrollArea, 'scroll')
                self.assertIsNotNone(scroll)
                for width in (608, 560, 608):
                    dialog.resize(width, 368)
                    self.qt.processEvents()
                    self.assertLessEqual(dialog.height(), 380)
                    self.assertLessEqual(dialog.width(), 616)
                    self.assertTrue(dialog.rect().contains(dialog.confirm.mapTo(
                        dialog,dialog.confirm.rect().bottomRight())))
                    for option in (dialog.include_execution, dialog.include_long_skill):
                        self.assertGreaterEqual(option.width(), option.minimumSizeHint().width())
                    self.assertEqual(dialog.include_long_skill.isChecked(), False)
                dialog.reject()

    def test_workshop_fits_with_presets_and_a_validation_error(self):
        self.root.policies = Policies(self.enterContext(TemporaryDirectory()))
        for language in ('zh_CN', 'en_US'):
            with self.subTest(language=language):
                i18n.set_language(language)
                dialog = self.short_dialog(AxisWorkshopDialog)
                self.assertTrue(dialog.confirm.isEnabled())
                self.assertTrue(dialog.details.toPlainText())
                dialog.roles[1].setCurrentIndex(dialog.roles[0].currentIndex())
                self.assertFalse(dialog.confirm.isEnabled())
                self.assertTrue(dialog.status.text())
                self.assert_short_dialog(dialog, dialog.list, dialog.name, dialog.status,
                                         dialog.copy_button, dialog.confirm)
                dialog.reject()

    def test_rotation_notes_do_not_push_the_footer_off_a_short_desktop(self):
        i18n.set_language('en_US')
        for record in (False, True):
            with self.subTest(record=record):
                dialog = self.short_dialog(AxisImportDialog, record=record)
                dialog.details.setPlainText('E, Q\n' * 24)
                dialog.notes.setPlainText('Timing warning\n' * 4)
                dialog.notes.show()
                dialog.status.setText('Check the name')
                self.assert_short_dialog(dialog, dialog.details, dialog.notes, dialog.confirm)
                self.assertLess(dialog.details.geometry().right(), dialog.notes.geometry().left())
                self.assertLess(dialog.notes.geometry().bottom(), dialog.status.geometry().top())
                self.assertGreater(dialog.details.verticalScrollBar().maximum(), 0)
                dialog.reject()

    def test_expanded_update_and_launcher_errors_fit_short_desktop(self):
        i18n.set_language('en_US')
        sources = dict(sources=['github', 'mirrorchyan'], chosen=True,
                       selected='github', has_mirrorchyan_cdk=True)
        with patch('pyappify.package_update.get_update_sources', return_value=sources), \
                patch('update_proxy.load', side_effect=ValueError):
            settings = self.short_dialog(PackageSettings)
            settings.proxy_mode.setCurrentIndex(settings.proxy_mode.findData('manual'))
            self.assert_short_dialog(settings, settings.proxy_address, settings.clear_key,
                                     settings.findChild(QDialogButtonBox))
            settings.reject()
        with patch('launcher_ui.official_error', return_value='Invalid path'):
            launcher = self.short_dialog(LauncherDialog, '', True)
            launcher.invalid('example.exe')
            self.assert_short_dialog(launcher, launcher.error, launcher.confirm, launcher.later)

    def test_server_controls_fit_short_screen_and_keep_time_arrows(self):
        i18n.set_language('en_US')
        with patch.object(ServerDialog, 'screen') as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 960, 516)
            dialog = ServerDialog(self.root, DEFAULT)
        self.show(dialog)
        self.assertLessEqual(dialog.height(), 452)
        self.assertEqual(dialog.uid.x(), dialog.server.x())
        self.assertLess(dialog.uid.geometry().right(), dialog.width())
        scroll = dialog.findChild(QAbstractScrollArea)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        dialog.uid.setText('1')
        dialog.error.setText('Example error')
        dialog.error.show()
        self.qt.processEvents()
        for item in [dialog.error, *dialog.findChildren(panel_kit.Button)]:
            self.assertTrue(dialog.rect().contains(item.mapTo(dialog, item.rect().bottomRight())))
        clock = dialog.reset
        clock.setTime(QTime(4, 0))
        scroll.ensureWidgetVisible(clock)
        option = QStyleOptionSpinBox()
        clock.initStyleOption(option)
        up, down = [clock.style().subControlRect(QStyle.CC_SpinBox, option, part, clock)
                    for part in (QStyle.SC_SpinBoxUp, QStyle.SC_SpinBoxDown)]
        self.assertEqual((up.left(), up.width()), (down.left(), down.width()))
        for hit, hour in [(up, 5), (down, 4)]:
            QTest.mouseClick(clock, Qt.LeftButton, Qt.NoModifier, hit.center())
            self.assertEqual(clock.time(), QTime(hour, 0))

    def test_file_picker_preserves_filter_and_save_selection_without_writing(self):
        self.assertTrue(self.qt.testAttribute(Qt.AA_DontUseNativeDialogs))
        with TemporaryDirectory() as folder:
            chooser = QFileDialog(self.root, 'Export', folder, 'JSON (*.json)')
            chooser.setAcceptMode(QFileDialog.AcceptSave)
            chooser.setDefaultSuffix('json')
            chooser.resize(1200, 740)
            with patch.object(QFileDialog, 'screen') as screen:
                screen.return_value.availableGeometry.return_value = QRect(0, 0, 960, 516)
                self.show(chooser)
            self.assertLessEqual(chooser.width(), 928)
            self.assertLessEqual(chooser.height(), 452)
            chooser.selectFile('预览.json')
            tree = chooser.findChild(QTreeView, 'treeView')
            self.assertIsNotNone(tree)
            header = tree.header()
            self.assertGreaterEqual(header.sectionSize(1), 94)
            header.resizeSection(1, 88)
            self.switch(False)
            self.assertEqual(header.sectionSize(1), 88)
            self.assertEqual(chooser.selectedNameFilter(), 'JSON (*.json)')
            self.assertEqual(Path(chooser.selectedFiles()[0]).name, '预览.json')
            self.assertTrue(chooser.findChild(QDialogButtonBox))
            self.assertTrue(chooser.findChild(QLineEdit, 'fileNameEdit'))
            chooser.reject()
            self.assertFalse(list(Path(folder).iterdir()))
        self.switch(None)
        self.assertEqual(self.qt.testAttribute(Qt.AA_DontUseNativeDialogs),
                         self.manager.native_disabled)

    def test_dropdown_reflows_without_stale_hint_heights_or_selection_changes(self):
        from dashboard import field

        dialog = QDialog(self.root)
        controls = QVBoxLayout(dialog)
        combo = ComboBox()
        combo.setMinimumWidth(196)
        combo.addItems(['One', 'Two'])
        combo.setCurrentIndex(1)
        field(controls, 'Mode', 'Switch characters and cast skills. ' * 9, combo)
        controls.addStretch()
        dialog.resize(404, 620)
        self.show(dialog)
        host = combo.parentWidget()
        hint = host.findChildren(panel_kit.Wrapped)[-1]
        changes = QSignalSpy(combo.currentIndexChanged)
        sizes = []
        for width in (404, 896, 404, 896):
            dialog.resize(width, 620)
            for _ in range(4):
                self.qt.processEvents()
            stacked = width == 404
            self.assertEqual(host.layout().direction(),
                             QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight)
            if stacked:
                self.assertGreater(combo.y(), hint.geometry().bottom())
            else:
                self.assertGreater(combo.x(), hint.geometry().right())
            self.assertGreaterEqual(hint.height(), hint.heightForWidth(hint.width()))
            sizes.append(hint.minimumHeight())
        self.assertGreater(sizes[0], sizes[1])
        self.assertEqual(sizes[:2], sizes[2:])
        self.assertEqual(combo.currentIndex(), 1)
        self.assertEqual(changes.count(), 0)

    def test_long_hint_laid_out_on_first_show_and_ampersand_remains_literal(self):
        dialog = QDialog(self.root)
        dialog.setFixedWidth(220)
        layout = QVBoxLayout(dialog)
        hint = panel_kit.caption('Switch characters and cast skills. ' * 5, tr=False)
        layout.addWidget(hint)
        button = panel_kit.Button('secondary', 'Save & Reload', tr=False)
        layout.addWidget(button)
        self.show(dialog)
        self.assertGreaterEqual(hint.height(), hint.heightForWidth(hint.width()))
        self.assertTrue(button.shortcut().isEmpty())
        self.assertEqual(button.text(), 'Save && Reload')
