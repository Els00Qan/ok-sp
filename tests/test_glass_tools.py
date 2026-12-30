"""Layout checks for the rotation tools and combat timeline, using synthetic data."""
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QWidget

import i18n
import liquid_glass
import panel_kit
from axis_page import AxisImportDialog, AxisPage
from axis_workshop import AxisWorkshopDialog
from combat_review import CombatReviewDialog, THEMES
from role_policy import Policies


class GlassToolsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(i18n.set_language, i18n.get_language())
        i18n.set_language('en_US')

    def own(self, widget):
        widget.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(QApplication.sendPostedEvents, widget, QEvent.DeferredDelete)
        self.addCleanup(widget.deleteLater)
        return widget

    def show(self, widget, width, height):
        widget.resize(width, height)
        widget.show()
        self.app.processEvents()
        self.app.processEvents()

    def test_narrow_english_page_keeps_actions_and_errors_reachable(self):
        page = self.own(AxisPage(Policies(self.enterContext(TemporaryDirectory()))))
        page.policy_watch.stop()
        page._glass = liquid_glass.Scene(False)
        page.setStyleSheet(panel_kit.stylesheet(panel_kit.LIGHT) + liquid_glass.stylesheet(False, False))
        self.show(page, 620, 492)
        body = page.area.widget()
        self.assertLessEqual(body.width(), page.area.viewport().width())
        self.assertEqual(page.area.horizontalScrollBar().maximum(), 0)
        for button in (page.workshop_button, page.record_button, page.import_button, page.clipboard_button):
            self.assertLess(button.mapTo(body, button.rect().topRight()).x(), body.width())
        edit, mark = page.policy_rows['1002']
        edit.setText('Q(')
        edit.textEdited.emit(edit.text())
        page._toggle_hide()
        self.assertTrue(mark.isVisible())
        self.assertEqual(mark.text(), '!')
        self.assertEqual(mark.property('ink'), 'danger')
        self.assertTrue(mark.toolTip())
        self.assertFalse(mark.testAttribute(Qt.WA_TransparentForMouseEvents))

    def test_recording_notes_leave_room_for_the_preview(self):
        dialog = self.own(AxisImportDialog(record=True))
        dialog.take = SimpleNamespace(team=('1002', '1010', '1003', '1505'), opener=1,
                                      events=[(0., 'E', .1), (.9, 'switch', 2), (2., 'Q', .4)],
                                      reason='录制结束', discarded=1)
        dialog._record_preview()
        self.show(dialog, 640, 512)
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertEqual(dialog.name.toolTip(), dialog.name.text())
        self.assertTrue(dialog.notes.isVisible())
        self.assertGreater(dialog.details.height(), dialog.notes.height())
        self.assertLess(dialog.notes.geometry().bottom(), dialog.confirm.geometry().top())

    def test_invalid_import_leaves_a_readable_error_and_no_preview(self):
        dialog = self.own(AxisImportDialog())
        dialog.decode(source='{bad script')
        self.show(dialog, 640, 512)
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertTrue(dialog.status.text())
        self.assertEqual(dialog.status.property('ink'), 'danger')
        self.assertFalse(dialog.notes.isVisible())
        self.assertLess(dialog.status.geometry().bottom(), dialog.confirm.geometry().top())

    def test_workshop_handles_wrapping_errors_and_empty_search(self):
        owner = self.own(QWidget())
        owner.policies = Policies(self.enterContext(TemporaryDirectory()))
        dialog = self.own(AxisWorkshopDialog(owner))
        self.show(dialog, 650, 470)
        self.assertTrue(dialog.list.wordWrap())
        dialog.roles[1].setCurrentIndex(dialog.roles[0].currentIndex())
        self.app.processEvents()
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertTrue(dialog.status.text())
        self.assertLess(dialog.status.geometry().bottom(), dialog.confirm.geometry().top())
        dialog.search.setText('no-matching-rotation')
        self.assertFalse(dialog.editor.isVisible())
        self.assertTrue(dialog.heading.text())
        self.assertFalse(dialog.details.toPlainText())

    def test_classic_timeline_uses_selected_application_theme(self):
        for dark, key in ((True, 'dark'), (False, 'light')):
            with self.subTest(theme=key), patch('combat_review.isDarkTheme', return_value=dark):
                dialog = self.own(CombatReviewDialog([]))
                self.assertIn(THEMES[key]['bg'], dialog.styleSheet())
                self.assertFalse(dialog.left.isEnabled())
                self.assertFalse(dialog.right.isEnabled())
                self.assertTrue(dialog.count.text())

    def test_long_timeline_values_do_not_expand_the_dialog(self):
        team = 'Alpha' * 30
        dialog = self.own(CombatReviewDialog([dict(kind='rotation', time=100, round=1, slot=1,
                                                   team=team, key='Z' * 80, sent=True)]))
        self.show(dialog, 675, 455)
        self.assertLessEqual(dialog.width(), 675)
        dialog.team.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(dialog.team.toolTip(), team)
        self.assertEqual(dialog.team.itemData(1, Qt.ToolTipRole), team)
        self.assertLess(dialog.team.view().window().maximumWidth(), dialog.width())
        self.assertEqual(dialog.table.item(0, 3).toolTip(), team)
        self.assertGreater(dialog.table.columnWidth(7), 100)
        self.assertGreater(dialog.table.horizontalScrollBar().maximum(), 0)
        dialog.search.setText('no-matching-action')
        self.assertEqual(dialog.table.rowCount(), 0)
        self.assertTrue(dialog.count.text())
