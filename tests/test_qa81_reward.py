"""QA81-R: ordinary reward approaches keep motion attempts only on progress."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from daily import RewardApproach, RewardSearchStopped


class OrdinaryRewardProgress(unittest.TestCase):
    def test_reported_long_durations_keep_walking_budget_only_with_progress(self):
        for duration in (16,59,61):
            with self.subTest(duration=duration):
                finder=RewardApproach()
                route=Mock()
                route.plan.background=False
                state={'prompt':False,'calls':0}
                def marker(img):
                    state['calls']+=1
                    # Slow continuous progress while the marker stays centred.
                    return (640,380-state['calls']*.5)
                with patch('daily.dv.navigation',return_value='world'), \
                     patch('daily.dv.prompt',side_effect=lambda img,kind,reader=None:state['prompt']), \
                     patch('daily.dv.marker',side_effect=marker):
                    for n in range(1,int(round(duration/.2))+1):
                        self.assertFalse(finder.step(route,None,round(n*.2,3)))
                    # The motion caps reset, but the absolute 120s window from
                    # the first trusted marker does not.
                    self.assertTrue(finder.timed)
                    self.assertEqual(sum(c.args[0]=='walk' for c in route.send.call_args_list),2)
                    self.assertGreater(finder.moves,36)
                    route.note.assert_called_once()
                    self.assertAlmostEqual(finder.deadline,120.4,places=3)
                    state['prompt']=True
                    self.assertFalse(finder.step(route,None,round(duration+.2,3)))
                    self.assertTrue(finder.step(route,None,round(duration+.4,3)))
                self.assertEqual(sum(c.args[0]=='F' for c in route.send.call_args_list),1)

    def test_scenery_progress_keeps_walk_budget_when_marker_is_pinned(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        dark=np.zeros((720,1280,3),np.uint8)
        light=np.full((720,1280,3),255,np.uint8)
        state={'prompt':False}
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',side_effect=lambda img,kind,reader=None:state['prompt']), \
             patch('daily.dv.marker',return_value=(640,300)):
            for i in range(100):
                img=dark if (i//2)%2==0 else light
                self.assertFalse(finder.step(route,img,round((i+1)*.2,3)))
            state['prompt']=True
            self.assertFalse(finder.step(route,light,20.2))
            self.assertTrue(finder.step(route,light,20.4))
        self.assertEqual(sum(c.args[0]=='F' for c in route.send.call_args_list),1)

    def test_background_strafe_progress_keeps_turn_budget(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=True
        route.h=10
        finder.bypass=Mock(return_value=False)
        state={'prompt':False,'calls':0}
        def marker(img):
            state['calls']+=1
            return (1000-state['calls']*.5,170)
        with patch('daily.w.GetForegroundWindow',return_value=11), \
             patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',side_effect=lambda img,kind,reader=None:state['prompt']), \
             patch('daily.dv.marker',side_effect=marker):
            for n in range(1,101):
                self.assertFalse(finder.step(route,None,round(n*.2,3)))
            self.assertTrue(finder.strafe)
            state['prompt']=True
            self.assertFalse(finder.step(route,None,20.2))
            self.assertTrue(finder.step(route,None,20.4))
        self.assertEqual(sum(c.args[0]=='F' for c in route.send.call_args_list),1)

    def test_progress_leaves_weekly_and_ordinary_absolute_limits_in_place(self):
        for weekly in (False, True):
            finder=RewardApproach(weekly=weekly)
            finder.start_timing(1.)
            finder.moves, finder.turns, finder.back_steps=35,20,17
            deadline=finder.deadline
            for i in range(1,9):
                finder.mark_progress(None,(550+12*i,250),i)
            actual=(finder.progress_moves,finder.progress_turns,finder.progress_back)
            self.assertEqual(actual,(0,0,0) if weekly else (35,20,17))
            self.assertEqual(finder.deadline,deadline)
            finder.invalidate_view()
            self.assertEqual(finder.deadline,deadline)
            self.assertEqual((finder.moves,finder.turns,finder.back_steps),(35,20,17))

    def test_stalled_marker_still_hits_terminal_motion_cap(self):
        finder=RewardApproach()
        finder.moves=36
        route=Mock()
        route.plan.background=False
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',return_value=(640,160)):
            self.assertFalse(finder.step(route,None,1.))
            with self.assertRaises(RewardSearchStopped) as caught:
                finder.step(route,None,1.2)
        self.assertTrue(caught.exception.final)
        route.send.assert_not_called()


if __name__=='__main__':
    unittest.main()
