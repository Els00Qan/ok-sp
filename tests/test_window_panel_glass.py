"""Offscreen window options with a synthetic owner and no game or settings I/O."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from PySide6.QtCore import QEvent,QPoint,QRect,Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QLabel,QPushButton,QWidget

import i18n
import liquid_glass
import panel_kit
from window_panel import WindowPanel


class WindowPanelGlassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch('child_desktop.can_switch',return_value=True))
        self.addCleanup(i18n.set_language,i18n.get_language())
        self.owner=p=QWidget()
        self.addCleanup(p.close)
        p.setAttribute(Qt.WA_DontShowOnScreen)
        p._glass=liquid_glass.Scene(True,True)
        p.capture_link=QPushButton(p)
        p.capture_link.resize(260,36)
        self.bounds=QRect(0,0,1200,980)
        self.anchor=QPoint(35,52)
        p.capture_link.screen=lambda:SimpleNamespace(availableGeometry=lambda:self.bounds)
        p.capture_link.mapToGlobal=lambda point:self.anchor+point
        p.connection=QLabel('WGC',p)
        p.refresh_window=Mock()
        p.sync=Mock()
        p.cursor_sync=p.mouse_guard=p.show_marks=True
        p.child_mode=p.running=p.brewing=p.entering=False
        p.worker=SimpleNamespace(preparing=False)
        p.capture_preference='WGC'
        p.buttons={'background':Mock(isChecked=Mock(return_value=True))}
        self.popup=WindowPanel(p,None)
        self.popup.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.popup.close)
        p.show()

    def open(self):
        self.popup.open_panel()
        self.qt.processEvents()
        self.assertTrue(self.popup.isVisible())
        self.assertTrue(self.bounds.contains(self.popup.geometry()),(self.bounds,self.popup.geometry()))
        return self.popup

    def test_open_panel_follows_anchor_without_resetting_scroll(self):
        self.bounds = QRect(0, 0, 1200, 455)
        self.owner.window_panel = self.popup
        panel = self.open()
        scroll = panel.area.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        scroll.setValue(18)
        before = scroll.value()
        self.anchor += QPoint(80, 0)
        self.owner.resize(self.owner.width() + 15, self.owner.height())
        self.qt.processEvents()
        self.qt.processEvents()
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.x(), self.anchor.x())
        self.assertEqual(scroll.value(), before)
        self.assertTrue(self.bounds.contains(panel.geometry()))

    def test_glass_and_classic_have_clear_corners_and_readable_surface(self):
        for scene in (liquid_glass.Scene(True,True),liquid_glass.Scene(False,True),
                      liquid_glass.Scene(True),liquid_glass.Scene(False),None):
            with self.subTest(scene=scene):
                self.owner._glass=scene
                w=self.open()
                self.assertIs(w.preview.window()._glass,scene)
                self.assertIs(w.cursor.indicator.window()._glass,scene)
                image=w.grab().toImage()
                for x in (0,image.width()-1):
                    for y in (0,image.height()-1):
                        self.assertEqual(image.pixelColor(x,y).alpha(),0)
                sample=image.pixelColor(7,image.height()//2)
                self.assertGreater(sample.alpha(),210)
                if scene:
                    self.assertEqual(sample.lightness()<128,scene.dark)
                    self.assertEqual(sample.alpha()<255,scene.frosted)
                else:
                    self.assertEqual(sample,QColor(panel_kit.colors()['panel']))
                w.hide()
        self.owner.sync.assert_not_called()

    def test_narrow_layout_keeps_the_controls_visible_while_scrolling(self):
        i18n.set_language('zh_CN')
        self.bounds=QRect(0,0,345,363)
        self.owner.connection.setText('子会话运行中')
        w=self.open()
        scroll=w.area.verticalScrollBar()
        self.assertGreater(scroll.maximum(),0)
        self.assertEqual(w.area.horizontalScrollBar().maximum(),0)
        fixed=[w.dismiss,w.preview,*w.footer_buttons]
        positions=[b.geometry() for b in fixed]
        self.assertTrue(all(w.rect().contains(rect) for rect in positions))
        self.assertEqual(len({b.y() for b in w.footer_buttons}),2)
        scroll.setValue(scroll.maximum())
        self.qt.processEvents()
        viewport=w.area.viewport()
        self.assertTrue(viewport.rect().contains(w.marks.mapTo(viewport,w.marks.rect().center())))
        self.assertEqual(positions,[b.geometry() for b in fixed])
        w.hide()
        self.bounds=QRect(-1300,0,1200,980)
        self.anchor=QPoint(-221,850)
        self.open()
        self.assertLess(w.geometry().bottom(),self.anchor.y())
        self.assertEqual(len({b.y() for b in w.footer_buttons}),1)
        self.assertEqual(scroll.value(),0)

    def test_live_shell_style_and_preferences_survive_reopening(self):
        w=self.open()
        self.owner._glass=None
        self.owner.setStyleSheet(panel_kit.stylesheet(panel_kit.colors()))
        self.qt.processEvents()
        self.assertIsNone(w._glass)
        self.assertNotIn(liquid_glass.stylesheet(True,True),w.styleSheet())
        self.assertTrue(w.capture['WGC'].isChecked())
        self.assertTrue(w.interact[True].isChecked())
        w.dismiss.click()
        self.assertTrue(w.isHidden())
        self.owner._glass=liquid_glass.Scene(False)
        self.open()
        w.guard.setChecked(False)
        self.assertFalse(self.owner.mouse_guard)
        self.owner.sync.assert_called_once()

    def test_escape_deactivation_and_owner_hide_dismiss_the_popup(self):
        w=self.open()
        self.assertEqual(w.windowType(),Qt.Popup)
        QTest.keyClick(w.preview,Qt.Key_Escape)
        self.assertTrue(w.isHidden())
        self.open()
        self.qt.sendEvent(w,QEvent(QEvent.WindowDeactivate))
        self.assertTrue(w.isHidden())
        self.open()
        self.owner.hide()
        self.assertTrue(w.isHidden())
        self.owner.sync.assert_not_called()
