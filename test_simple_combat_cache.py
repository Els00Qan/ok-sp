"""The successful simple-mode verification is shared for the rest of the day."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np


class VerificationCache(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'runtime'/'simple_combat_verified.json'
        p=patch('simple_combat.cache_path',return_value=self.path)
        p.start()
        self.addCleanup(p.stop)

    def test_last_success_is_used_only_on_the_same_local_day(self):
        from datetime import date
        from simple_combat import remember_verified, verified_today
        self.assertFalse(verified_today())
        self.assertTrue(remember_verified('2000-01-01'))
        self.assertFalse(verified_today())
        self.assertTrue(remember_verified())
        self.assertTrue(verified_today())
        self.assertIn(date.today().isoformat(),self.path.read_text(encoding='utf8'))

    def test_missing_or_corrupt_cache_does_not_skip(self):
        from simple_combat import verified_today
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.path.write_text('not json',encoding='utf8')
        self.assertFalse(verified_today())

    def test_daily_setup_skips_the_menu_walk_when_today_was_verified(self):
        from daily import Route
        route=Route.__new__(Route)
        route.note=Mock()
        with patch('daily.Setup') as setup, patch('daily.verified_today',return_value=True):
            route.setup()
        setup.assert_not_called()
        self.assertIn('跳过',route.note.call_args.args[0])

    def test_worker_takes_cached_setup_at_start(self):
        from actions import DEFAULTS
        from simple_combat import remember_verified
        from vision import Seen
        from worker import Worker
        self.assertTrue(remember_verified())
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,background=True),False,prepare=True)
        events=[]
        w.event.connect(events.append)
        counter=iter(range(12))
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.Setup') as setup,
              patch('worker.Guard.observe',return_value=None),
              patch.object(w,'check_combat') as check,
              patch.object(w.exit,'wait',side_effect=lambda _:next(counter,12)>=11)):
            win.GetForegroundWindow.return_value=1
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            vis.return_value.scan.return_value=Seen('等待画面')
            w.loop()
        check.assert_not_called()
        setup.assert_called()
        self.assertEqual(w.checked,1)
        self.assertFalse(w.preparing)
        self.assertTrue(any('跳过重复检测' in text for text in events))

    def test_successful_setup_remembers_today(self):
        from actions import DEFAULTS
        from simple_combat import Step
        from worker import Worker
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,background=True),True)
        setup=Mock(verified=False,ready=True)
        setup.propose.return_value=Step('核对设置')
        setup.observe.return_value=Step('核对设置')
        with (patch('worker.w.GetForegroundWindow',return_value=1),
              patch('worker.read_only',return_value=False),
              patch('worker.remember_verified') as remember):
            ok=w.check_combat(setup,Mock(),1,False,None,
                              np.zeros((720,1280,3),np.uint8),w.version)
        self.assertTrue(ok)
        self.assertEqual(w.checked,1)
        self.assertFalse(w.preparing)
        remember.assert_called_once()


if __name__=='__main__':
    import unittest
    unittest.main()
