"""Navigation must not launch tasks or install an older version."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app
from update_ui import VERSION


class Navigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=app.QApplication.instance() or app.QApplication([])

    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        (root/'settings-standard.json').write_text('{"hotel": true, "quest": true}',encoding='utf-8')
        self.enterContext(patch('app.CONFIG',root))
        self.enterContext(patch('app.Worker.loop'))
        self.enterContext(patch('app.locate',return_value=0))
        self.enterContext(patch('app.read_only',return_value=False))
        self.p=p=app.Panel()
        p.timer.stop()
        p.window_monitor.stop()
        p.setAttribute(app.Qt.WA_DontShowOnScreen)
        self.addCleanup(p.close)
        p.show()
        self.qt.processEvents()

    def test_window_controls_are_available_without_sidebar_shortcut(self):
        p=self.p
        titles=[button.accessibleName() for button in p.nav_buttons]
        self.assertNotIn('窗口设置',titles)
        self.assertEqual(titles.count('窗口采集'),1)
        p.links['capture'].click()
        self.assertIs(p.content.currentWidget(),p.pages['capture'])
        from panel_kit import Button
        with patch.object(p.window_panel,'open_panel') as show:
            p.capture_link.click()
            show.assert_called_once_with()
            show.reset_mock()
            p.links['settings'].click()
            next(b for b in p.pages['settings'].findChildren(Button) if b.text()=='窗口设置').click()
            show.assert_called_once_with()

    def test_navigation_only(self):
        p=self.p
        with patch.object(p.daily,'begin') as daily,patch.object(p.coffee,'start') as play:
            p.tasks.filters['battle'].click()
            self.assertNotIn('daily',p.links)
            self.assertNotIn('游戏',[s.text() for s in p.sections])
            p.links['settings'].click()
            from panel_kit import Button
            next(b for b in p.pages['settings'].findChildren(Button) if b.text()=='任务设置').click()
            self.assertTrue(p.links['tasks'].isChecked())
            self.assertIs(p.content.currentWidget(),p.tasks)
            self.assertEqual(p.tasks.selected,'daily')
            p.tasks.filters['manual'].click()
            for key in ('daily','vine','coffee','hotel'):
                self.assertNotIn(key,p.links)
                self.assertIn(key,p.tasks.quick)
                self.assertIn(key,p.tasks.matches('manual'))
                self.assertNotIn(key,p.tasks.matches('trigger'))
                p.tasks.rows[key].click()
                self.assertTrue(p.links['tasks'].isChecked())
            daily.assert_not_called()
            play.assert_not_called()
            self.assertFalse(p.running or p.entering or p.brewing)
        self.assertTrue(p.links['about'].isVisible())
        p.fold()
        self.assertFalse(p.links['about'].caption.isVisible())
        p.links['about'].click()
        self.assertIs(p.content.currentWidget(),p.pages['about'])
        self.assertEqual(p.history.currentData(),VERSION)
        self.assertNotIn('keys',p.links)
        self.assertNotIn('keys',p.pages)
        self.assertIn('F8',p.start.accessibleName())
        self.assertNotIn('未找到本地更新说明',p.history_text.text())
        current=p.history_text.text()
        with patch.object(p.updates,'check') as check:
            p.history.setCurrentIndex(1)
            self.assertNotEqual(current,p.history_text.text())
            self.assertNotIn('未找到本地更新说明',p.history_text.text())
            check.assert_not_called()
            p.update_button.click()
            check.assert_called_once()

    def test_hotel_lifetime(self):
        p=self.p
        self.assertFalse(p.worker.cfg['hotel'])
        self.assertTrue(p.worker.cfg['quest'])
        p.tasks.quick['hotel'].click()
        self.assertTrue(p.worker.cfg['hotel'] and p.running and p.worker.live)
        self.assertFalse(p.worker.cfg['quest'] or p.worker.cfg['talk'])
        self.assertFalse(p.daily_go.isEnabled() or p.brew.isEnabled() or p.vine_go.isEnabled())
        self.assertIn('停止',p.hotel_go.text())
        saved=json.loads(p.cfgpath.read_text(encoding='utf-8'))
        self.assertNotIn('hotel',saved)
        self.assertTrue(saved['quest'])
        with patch('app.down',side_effect=lambda key:key==0x77):
            p.keys()
        self.assertFalse(p.worker.live or p.hotel_active or p.running)
        self.assertTrue(p.worker.cfg['quest'])
        self.assertTrue(p.brew.isEnabled() and p.daily_go.isEnabled())
        p.hotel_go.click()
        self.assertTrue(p.worker.cfg['hotel'])
        p.worker.halted.emit('退房离店')
        self.assertFalse(p.running or p.worker.cfg['hotel'])
        self.assertIn('退房',p.hotel_status.text())
        p.start.click()
        self.assertTrue(p.running)
        self.assertFalse(p.worker.cfg['hotel'])
        p.start.click()
