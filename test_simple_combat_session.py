"""A successful simple-mode check is reused only within this assistant process."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np


class SessionVerification(TestCase):
    def setUp(self):
        from simple_combat import forget_verified
        forget_verified()
        self.addCleanup(forget_verified)

    def test_mark_is_in_memory_and_clears_when_process_restarts(self):
        from simple_combat import verified_this_run, remember_verified, forget_verified
        self.assertFalse(verified_this_run())
        remember_verified()
        self.assertTrue(verified_this_run())
        # A fresh assistant process starts with this module global reset.
        forget_verified()
        self.assertFalse(verified_this_run())

    def test_daily_setup_skips_the_menu_walk_in_the_same_run(self):
        from daily import Route
        route=Route.__new__(Route)
        route.note=Mock()
        with patch('daily.Setup') as setup, patch('daily.verified_this_run',return_value=True):
            route.setup()
        setup.assert_not_called()
        self.assertIn('跳过',route.note.call_args.args[0])

    def test_worker_takes_cached_setup_without_restarting_the_check(self):
        from actions import DEFAULTS
        from simple_combat import remember_verified
        from vision import Seen
        from worker import Worker
        remember_verified()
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

    def test_successful_setup_marks_only_this_run(self):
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
