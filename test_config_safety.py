"""Settings corruption, read failure and atomic replacement safety tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import app
from screen import Capture


class ConfigSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        base=tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root=Path(base.name)

    def panel(self):
        with patch('app.CONFIG',self.root),patch('app.Worker.loop'), \
             patch('app.locate',return_value=0),patch('app.read_only',return_value=False), \
             patch.object(Capture,'preferred','WGC'):
            return app.Panel()

    def test_corrupt_json_is_backed_up_and_not_overwritten_before_confirm(self):
        path=self.root/'settings-standard.json'
        broken='{"daily_name": "实战锻炼", '
        path.write_text(broken,encoding='utf8')
        p=self.panel()
        try:
            p.timer.stop()
            p.window_monitor.stop()
            backups=list(self.root.glob('settings-standard.corrupt-*.json'))
            self.assertEqual(len(backups),1)
            self.assertEqual(backups[0].read_text(encoding='utf8'),broken)
            self.assertIn('已备份',p.config_warning)
            self.assertTrue(p.config_write_blocked)
            self.assertEqual(path.read_text(encoding='utf8'),broken)
            p.config_write_blocked=False
            p.save_config()
            self.assertIsInstance(json.loads(path.read_text(encoding='utf8')),dict)
        finally:
            p.close()

    def test_unreadable_config_is_not_overwritten(self):
        path=self.root/'settings-standard.json'
        path.mkdir()
        p=self.panel()
        try:
            p.timer.stop()
            p.window_monitor.stop()
            self.assertTrue(p.config_write_blocked)
            self.assertIn('读取失败',p.config_warning)
            self.assertTrue(path.is_dir())
        finally:
            p.close()

    def test_undecodable_config_is_backed_up(self):
        path=self.root/'settings-standard.json'
        raw=b'{"daily_name":"\xff\xfe"}'
        path.write_bytes(raw)
        p=self.panel()
        try:
            p.timer.stop()
            p.window_monitor.stop()
            backup=list(self.root.glob('settings-standard.corrupt-*.json'))
            self.assertEqual(len(backup),1)
            self.assertEqual(backup[0].read_bytes(),raw)
            self.assertIn('无法解码',p.config_warning)
            self.assertTrue(p.config_write_blocked)
            self.assertEqual(path.read_bytes(),raw)
        finally:
            p.close()

    def test_atomic_write_keeps_previous_json_on_replace_failure(self):
        path=self.root/'settings.json'
        path.write_text('{"old": 1}',encoding='utf8')
        with patch('app.os.replace',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                app._atomic_write_text(path,'{"new": 2}')
        self.assertEqual(json.loads(path.read_text(encoding='utf8')),{'old':1})
        app._atomic_write_text(path,'{"new": 2}')
        self.assertEqual(json.loads(path.read_text(encoding='utf8')),{'new':2})


if __name__=='__main__':
    unittest.main()
