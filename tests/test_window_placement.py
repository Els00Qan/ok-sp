import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt,QRect,QSize
from PySide6.QtWidgets import QApplication,QWidget
import app
from window_placement import WindowPlacement,initial_rect,placement


class PlacementTests(unittest.TestCase):
    def test_reported_desktop(self):
        area=QRect(0,0,1920,1040)
        self.assertEqual(initial_rect(area),QRect(350,120,1220,800))
        data=dict(screen='main',left=640,top=280,width=1220,height=945)
        self.assertEqual(placement(data,{'main':area},area,QSize(900,620)),QRect(640,95,1220,945))
        for area in [QRect(0,0,1280,680),QRect(-1152,0,1152,608),QRect(0,50,850,580)]:
            self.assertTrue(area.contains(initial_rect(area)))

    def test_screen_changes(self):
        primary=QRect(0,40,1280,680)
        screens={'main':primary,'second':QRect(-1920,0,1920,1040)}
        data=dict(screen='second',left=100,top=200,width=1180,height=700)
        minimum=QSize(900,620)
        self.assertEqual(placement(data,screens,primary,minimum),QRect(-1820,200,1180,700))
        self.assertEqual(placement(data,{},primary,minimum),QRect(100,40,1180,680))
        self.assertEqual(placement(dict(data,left=-80,top=-50,width=50),{},primary,minimum),QRect(0,40,900,680))
        for bad in (None,{},[],dict(data,width=True),dict(data,left='80'),dict(data,height=-1)):
            self.assertIsNone(placement(bad,screens,primary,minimum))

    def test_work_area_changes_reduce_the_minimum_and_only_refit_once(self):
        qt=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            panel=QWidget(None,Qt.FramelessWindowHint)
            panel.setAttribute(Qt.WA_DontShowOnScreen)
            panel.cfgpath=Path(folder)/'settings-standard.json'
            panel.collapsed=True
            panel.winId()
            manager=WindowPlacement(panel)
            panel.show()
            qt.processEvents()
            try:
                small=QRect(-853,12,853,432)
                with patch.object(panel,'screen') as screen:
                    screen.return_value.name.return_value="secondary"
                    screen.return_value.availableGeometry.return_value=small
                    panel.setGeometry(-840,48,1220,800)
                    manager.work_area_changed(small)
                    manager.save()
                    self.assertEqual(panel.minimumSize(),small.size())
                    self.assertEqual(panel.geometry(),small)
                    self.assertTrue(panel.collapsed)
                    self.assertFalse(manager.fit_pending)
                    large=QRect(0,0,1920,1032)
                    screen.return_value.availableGeometry.return_value=large
                    manager.work_area_changed(large)
                    manager.save()
                    self.assertEqual(panel.minimumSize(),QSize(900,620))
                    self.assertTrue(large.contains(panel.geometry()))
                    panel.move(-20,65)
                    manager.save()
                    self.assertEqual(panel.x(),-20)
            finally:
                panel.close()

    def test_reopen_normal_maximized_and_minimized(self):
        qt=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder,patch('app.CONFIG',Path(folder)),patch('app.Worker.loop'),patch('app.locate',return_value=0):
            def open_panel():
                p=app.Panel()
                p.timer.stop()
                p.window_monitor.stop()
                p.setAttribute(Qt.WA_DontShowOnScreen)
                p.show()
                qt.processEvents()
                return p
            path=Path(folder)/'settings-window.json'
            path.write_text('{bad',encoding='utf8')
            p=open_panel()
            try:
                area=p.screen().availableGeometry()
                if area.width()<950 or area.height()<660:self.skipTest('screen smaller than panel')
                self.assertEqual(p.geometry(),initial_rect(area))
                self.assertLessEqual(p.height(),800)
                p.resize(1220,950)
                self.assertEqual(p.height(),950)
                p.setGeometry(area.x()+23,area.y()+27,min(1150,area.width()-40),min(775,area.height()-40))
                p.fold()
                qt.processEvents()
                expected=p.geometry()
            finally:p.close()
            self.assertTrue(json.loads(path.read_text())['collapsed'])
            p=open_panel()
            try:
                self.assertEqual(p.geometry(),expected)
                self.assertTrue(p.collapsed)
                p.showMaximized()
                qt.processEvents()
            finally:p.close()
            self.assertTrue(json.loads(path.read_text())['maximized'])
            p=open_panel()
            try:
                self.assertTrue(p.isMaximized())
                p.showNormal()
                qt.processEvents()
                self.assertEqual(p.geometry(),expected)
                p.showMinimized()
                qt.processEvents()
            finally:p.close()
            p=open_panel()
            try:
                self.assertFalse(p.isMinimized())
                self.assertEqual(p.geometry(),expected)
            finally:p.close()
