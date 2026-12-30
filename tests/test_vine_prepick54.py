"""Offline Red Vine pre-pick transient layout regressions (issue #54).

These tests drive the real Vine.set_selection/_toggle_card inner rechecks
through the existing background WindowFixture.  No real window is captured,
moved or clicked.
"""
from itertools import count
from unittest.mock import Mock, call, patch

import win32con as wc

from tests.test_ui_guard import CARDS, cards_frame
from tests.test_vine_focus import WindowFixture
from tests.test_vine_takeover import screen
from vine import core, gray, Vine, VinePlan
from vine_vision import hand_layout, lifted


class HandFrames:
    """Scripted 8-card game frames for a real background selection run."""

    max_grabs=1000

    def __init__(self,goal,mode='normal'):
        self.goal=tuple(goal)
        self.interrupt_after=len(self.goal)-1
        self.mode=mode
        self.layout=hand_layout(gray(cards_frame(8)))
        self.picked=set()
        self.down=[]
        self.bad_points=[]
        self.grabs=0
        self.since_down=0
        self.used=False
        self.normal_cache={}
        self.shifted_cache={}
        self.swapped_cache={}
        self.mask=screen('board','rules') if mode=='mask' else None

    @property
    def after_prior_success(self):
        return (len(self.down)==self.interrupt_after and
                frozenset(self.picked)==frozenset(self.goal[:self.interrupt_after]))

    def expected(self):
        return [self.layout.point(j) for j in self.goal]

    def normal(self,picked):
        key=tuple(sorted(picked))
        if key not in self.normal_cache:
            self.normal_cache[key]=cards_frame(8,picked=key)
        return self.normal_cache[key]

    def shifted(self,picked):
        key=tuple(sorted(picked))
        if key not in self.shifted_cache:
            self.shifted_cache[key]=cards_frame(8,dx=-7,picked=key)
        return self.shifted_cache[key]

    def swapped(self,picked):
        key=tuple(sorted(picked))
        if key not in self.swapped_cache:
            frame=self.normal(key).copy()
            free=[j for j in range(8) if j not in picked]
            target=free[0]
            source=next(j for j in free[1:] if CARDS[j]!=CARDS[target])
            xs=self.layout.xs
            y=537+self.layout.dy
            frame[y:y+113,xs[target]:xs[target]+56]=frame[y:y+113,xs[source]:xs[source]+56]
            self.swapped_cache[key]=frame
        return self.swapped_cache[key]

    def grab(self,_):
        self.grabs+=1
        if self.grabs>self.max_grabs:
            raise AssertionError('布局异常时画面读取未有限停止')
        ready=self.after_prior_success and self.since_down>=2
        self.since_down+=1
        if ready:
            if self.mode=='transient':
                if not self.used:
                    self.used=True
                    return self.shifted(self.picked)
            elif self.mode=='persistent_shift':
                return self.shifted(self.picked)
            elif self.mode=='swap':
                return self.swapped(self.picked)
            elif self.mode=='mask':
                return self.mask
        return self.normal(self.picked)

    def post(self,h,msg,wparam=0,lparam=0):
        if msg!=wc.WM_LBUTTONDOWN:
            return
        x,y=lparam&0xffff,(lparam>>16)&0xffff
        self.down.append((x,y))
        for j in range(8):
            if (x,y) in (self.layout.point(j,False),self.layout.point(j,True)):
                if j in self.picked:
                    self.picked.remove(j)
                else:
                    self.picked.add(j)
                break
        else:
            self.bad_points.append((x,y))
        self.since_down=0


class PrePick54(WindowFixture):
    def setUp(self):
        super().setUp()
        self.bot=Vine(self.b,Mock(),VinePlan(cursor_sync=True),Mock())
        self.win.WindowFromPoint.return_value=2
        self.enterContext(patch('actions._attack_app_state',return_value=True))
        self.b.raw()
        clock=self.enterContext(patch('vine.time'))
        clock.monotonic.side_effect=count(0,.1)
        clock.perf_counter.side_effect=count(0,.01)

    def install(self,goal,mode):
        script=HandFrames(goal,mode)
        self.b.cam.grab.side_effect=script.grab
        self.win.PostMessage.side_effect=script.post
        return script

    def assert_transient_recovers_once(self,goal,after=None):
        script=self.install(goal,'transient')
        if after is not None:script.interrupt_after=after
        result=self.bot.set_selection(CARDS[:8],(),tuple(goal))
        self.assertTrue(script.used,'未命中前一张成功后的按下前错位')
        self.assertFalse(script.bad_points)
        self.assertEqual(script.down,script.expected())
        self.assertEqual(len(set(script.down)),len(script.down))
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP]*len(goal))
        self.assertEqual(lifted(gray(result)),tuple(sorted(goal)))
        self.send.assert_not_called()

    def test_first_lift_then_second_veto_keeps_all_five_straight_slots(self):
        with patch('vine.trace_ui') as trace:
            self.assert_transient_recovers_once((0,1,2,4,5),after=1)
            trace.assert_any_call('vine','hand_layout','resume_pick')

    def test_two_lifts_then_third_veto_keeps_all_five_flush_slots(self):
        self.assert_transient_recovers_once((0,1,2,3,6),after=2)

    def test_transient_after_3457_before_eighth_continues_once(self):
        self.assert_transient_recovers_once((2,3,4,6,7))

    def test_transient_after_12_before_third_continues_once(self):
        self.assert_transient_recovers_once((0,1,2))

    def test_transient_after_2_before_third_continues_once(self):
        self.assert_transient_recovers_once((1,2))

    def test_foreground_drift_after_slot_two_does_not_double_click(self):
        self.focus(1)
        self.win.WindowFromPoint.return_value=1
        self.b.last_background=False
        script=self.install((1,2),'transient')
        def click(key,up):
            if not up:
                x,y=self.win.GetCursorPos()
                script.post(1,wc.WM_LBUTTONDOWN,0,x|(y<<16))
        self.send.side_effect=click
        self.bot.set_selection(CARDS[:8],(),script.goal)
        self.assertTrue(script.used)
        self.assertEqual(script.down,script.expected())
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)]*2)
        self.assertFalse(self.buttons())

    def assert_persistent_abnormality_stops(self,mode):
        goal=(1,2)
        script=self.install(goal,mode)
        with self.assertRaises(core.BotError):
            self.bot.set_selection(CARDS[:8],(),goal)
        self.assertEqual(script.down,script.expected()[:-1])
        self.assertFalse(script.bad_points)
        self.assertEqual(self.buttons(),
                         [wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP]*(len(goal)-1))
        self.assertNotIn((817,462),script.down)
        self.assertNotIn((461,462),script.down)
        self.send.assert_not_called()

    def test_persistent_layout_shift_never_presses_or_submits(self):
        self.assert_persistent_abnormality_stops('persistent_shift')

    def test_replaced_hand_never_presses_or_submits(self):
        self.assert_persistent_abnormality_stops('swap')

    def test_overlay_mask_never_presses_or_submits(self):
        self.assert_persistent_abnormality_stops('mask')
