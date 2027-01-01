"""Exploration uses a second capture on every input route. No desktop IO."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

import actions
import worker
from screen import StaleFrame
from viewport import Viewport
from vision import Seen


class Recheck(unittest.TestCase):
    def setUp(self):
        self.frame=np.zeros((720,1280,3),np.uint8)
        self.cam=Mock(method='wgc')
        self.cam.grab.return_value=self.frame
        self.scope=(17,(81,91),Viewport.detect(self.frame),'wgc',30)
        self.seen=Seen('开荒辅助 · 自动交互 · 拾取','F',(1500,800))
        self.assist=Mock()
        self.assist.same_seen.side_effect=lambda first,other:first==other
        self.allowed=Mock(return_value=True)
        self.win=self.enterContext(patch('worker.w'))
        self.win.GetForegroundWindow.return_value=30
        self.enterContext(patch('worker.down',return_value=False))
        self.enterContext(patch('worker.read_only',return_value=False))
        self.identity=self.enterContext(patch('worker.is_game',return_value=(81,91)))
        self.active=self.enterContext(patch('worker.active',return_value=False))
        self.detect=self.enterContext(patch('worker.explore_assist_seen',return_value=self.seen))

    def check(self):
        return worker.recheck_exploration(self.cam,self.scope,True,self.allowed,
                                         self.assist,Mock(),dict(auto_interact=True),self.seen)

    def test_rechecks_after_capture_and_denies_changed_target(self):
        self.assertTrue(self.check())
        self.cam.grab.assert_called_once_with(17)
        self.assertTrue(self.detect.call_args.kwargs['recheck'])
        self.detect.return_value=Seen('开荒辅助 · 自动交互 · 采集','F',(1500,800))
        self.assertFalse(self.check())
        self.detect.return_value=None
        self.assertFalse(self.check())
        self.detect.return_value=self.seen
        self.identity.side_effect=[(81,91),(81,99)]
        self.assertFalse(self.check())

    def test_no_input_across_freshness_combat_stop_or_layout_change(self):
        with patch('worker.CLOCK',side_effect=[2.,2.6]):
            self.assertFalse(self.check())
        self.active.return_value=True
        self.assertFalse(self.check())
        self.active.return_value=False
        self.cam.grab.return_value=np.zeros((1080,1920,3),np.uint8)
        self.assertFalse(self.check())
        self.cam.grab.side_effect=StaleFrame('stale')
        self.assertFalse(self.check())
        self.cam.grab.reset_mock()
        self.allowed.return_value=False
        self.assertFalse(self.check())
        self.cam.grab.assert_not_called()
        self.allowed.return_value=True
        self.win.GetForegroundWindow.return_value=17
        self.assertFalse(self.check())
        self.cam.grab.assert_not_called()


class InputDelivery(unittest.TestCase):
    def setUp(self):
        self.win=self.enterContext(patch('actions.w'))
        self.win.GetClientRect.return_value=(0,0,1280,720)
        self.win.IsIconic.return_value=False
        self.win.ClientToScreen.side_effect=lambda h,p:p
        self.win.WindowFromPoint.return_value=10
        self.win.GetCursorPos.return_value=(1000,600)
        self.win.GetCursorInfo.return_value=(1,None,(1000,600))
        self.enterContext(patch('actions.down',return_value=False))
        self.enterContext(patch('actions.win32process.GetWindowThreadProcessId',return_value=(5,6)))
        self.enterContext(patch('actions.same_target',return_value=True))
        self.enterContext(patch('actions.is_game',return_value=True))
        self.enterContext(patch('actions.win32api.SetCursorPos'))
        self.enterContext(patch('actions.time.sleep'))
        self.enterContext(patch('actions.duration',return_value=0))
        self.send=self.enterContext(patch('actions.send'))

    def test_last_moment_recheck_in_foreground_and_posted_input(self):
        for move in ('F','grapple','click'):
            for bg,sync in ((False,False),(True,False),(True,True)):
                for confirmed in (False,True):
                    with self.subTest(move=move,bg=bg,sync=sync,confirmed=confirmed):
                        self.win.PostMessage.reset_mock()
                        self.send.reset_mock()
                        self.win.GetForegroundWindow.return_value=20 if bg else 10
                        verify=Mock(return_value=confirmed)
                        attempt=actions.InputAttempt(before_press=verify)
                        cfg=dict(actions.DEFAULTS,background=bg,auto_grapple=True,auto_interact=True,
                                 cursor_sync=sync,mouse_guard=False,attempt=attempt)
                        seen=Seen('开荒辅助 · 校验',move,(2000,1200))
                        fn=actions.background_input if bg else actions.perform
                        sent=fn(10,move,seen,cfg,lambda:True,(720,1280))
                        verify.assert_called_once_with()
                        self.assertEqual(attempt.pressed,confirmed)
                        self.assertEqual(sent,confirmed)
                        if bg:
                            presses=[c for c in self.win.PostMessage.call_args_list
                                     if c.args[1] in (actions.wc.WM_KEYDOWN,actions.wc.WM_LBUTTONDOWN)]
                            self.assertEqual(len(presses),int(confirmed))
                        else:
                            self.assertEqual(self.send.call_count,2*int(confirmed))
