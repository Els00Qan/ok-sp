"""Coffee-only mouse timing. All game and cursor I/O is simulated."""
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock, patch

import actions
import coffee
from vision import Seen


class CoffeeTiming(TestCase):
    def gesture(self,bg,coffee_click=True,stop_at=99):
        elapsed=0.
        trace=[]
        def tick(t):
            nonlocal elapsed
            elapsed+=t
        def event(key):trace.append((key,round(elapsed,3)))
        def post(h,msg,*args):
            for code,key in ((512,'move'),(513,'down'),(514,'up')):
                if msg==code:event(key)
        with ExitStack() as stack:
            def mock(key,**kw):return stack.enter_context(patch('actions.'+key,**kw))
            win=mock('w')
            win.GetForegroundWindow.return_value=2 if bg else 1
            win.GetClientRect.return_value=(0,0,1280,720)
            win.IsIconic.return_value=False
            win.WindowFromPoint.return_value=1
            win.ClientToScreen.return_value=win.GetCursorPos.return_value=(400,400)
            win.PostMessage.side_effect=post
            mock('win32process.GetWindowThreadProcessId',return_value=(1,2))
            mock('down',return_value=False)
            mock('is_game',return_value=True)
            mock('time',sleep=tick,monotonic=lambda:elapsed)
            move=mock('win32api.SetCursorPos',side_effect=lambda p:event('move'))
            send=mock('send',side_effect=lambda k,up:event('up' if up else 'down'))
            method=actions.background_input if bg else actions.perform
            result=method(1,'click',Seen('事务','click',(800,800)),
                          dict(background=True,coffee_click=coffee_click),
                          lambda:elapsed<stop_at,(720,1280))
            if bg:
                move.assert_not_called()
                send.assert_not_called()
        return result,trace

    def test_foreground_and_window_message(self):
        for bg in (False,True):
            ok,events=self.gesture(bg)
            self.assertTrue(ok)
            self.assertEqual(events[:2],[('move',0.),('down',.100)])
            self.assertEqual(events[2][0],'up')
            self.assertGreaterEqual(events[2][1],.196)
            self.assertEqual(len(events),3)

    def test_cancel_before_and_during_press(self):
        for bg in (False,True):
            ok,trace=self.gesture(bg,stop_at=.08)
            self.assertFalse(ok)
            self.assertEqual(trace,[('move',0.)])
            ok,trace=self.gesture(bg,stop_at=.125)
            self.assertFalse(ok)
            self.assertEqual([k for k,t in trace],['move','down','up'])

    def test_other_tasks_and_keys_keep_original_timing(self):
        for bg,delay in ((False,.034),(True,.035)):
            ok,events=self.gesture(bg,False)
            self.assertTrue(ok)
            self.assertEqual(events[1],('down',delay))
        self.assertEqual(actions.duration('Space',{'coffee_click':True},.058),.058)

    def test_bridge_pause_is_scoped(self):
        for slow,delay in ((True,.100),(False,.05)):
            with patch('coffee.Capture'),patch('coffee.win32process.GetWindowThreadProcessId'):
                b=coffee.Bridge(1,Mock(baseline=(2560,1440)),Mock(),True,Mock())
            b.check=Mock(return_value=False)
            b.dims=(720,1280)
            b.coffee_click=slow
            with patch('coffee.perform',return_value=True) as send:
                b.click((100,200))
            self.assertEqual(send.call_args.args[3]['coffee_click'],slow)
            b.stop.wait.assert_called_once_with(delay)
