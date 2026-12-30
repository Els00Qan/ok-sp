"""Ordinary reward approach progress and absolute-window regression tests."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from daily import RewardApproach, RewardSearchStopped


class RewardApproachProgress(unittest.TestCase):
    def test_pre_target_time_does_not_consume_approach_window_and_progress_has_absolute_cap(self):
        route=Mock()
        finder=RewardApproach()
        state={'mode':'menu','calls':0}
        def marker(img):
            state['calls']+=1
            return (700+(state['calls']*20)%250,180)
        with patch('daily.dv.navigation',side_effect=lambda img:state['mode']), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=marker):
            # Post-fight animation / initial search before any trusted target.
            for t in (10,30,55):
                self.assertFalse(finder.step(route,None,t))
            self.assertFalse(finder.timed)
            state['mode']='world'
            self.assertFalse(finder.step(route,None,55.2))
            self.assertFalse(finder.step(route,None,55.4))
            self.assertTrue(finder.timed)
            self.assertEqual(finder.deadline,55.4+finder.ORDINARY_APPROACH)
            self.assertGreater(finder.deadline,65)
            # Slow but real progress is allowed well past the old 65s cap.
            for i in range(57):
                t=57.4+i*2
                self.assertFalse(finder.step(route,None,t))
            self.assertFalse(finder.step(route,None,175.))
            with self.assertRaises(RewardSearchStopped):
                finder.step(route,None,176.)

    def test_stuck_marker_without_progress_stops_and_never_renews_window(self):
        route=Mock()
        finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',return_value=(900,180)):
            self.assertFalse(finder.step(route,None,1.))
            self.assertFalse(finder.step(route,None,1.2))
            self.assertTrue(finder.timed)
            deadline=finder.deadline
            raised=None
            for t in (1.4+i*.5 for i in range(120)):
                try:
                    finder.step(route,None,t)
                except RewardSearchStopped as exc:
                    raised=t
                    break
            self.assertIsNotNone(raised)
            self.assertLess(raised,25.)
            self.assertEqual(finder.deadline,deadline)
        self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])

    def test_lost_target_search_stops_before_absolute_window(self):
        route=Mock()
        finder=RewardApproach()
        img=np.zeros((720,1280,3),np.uint8)
        visible=[True]
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=lambda image:(708,119) if visible[0] else None):
            self.assertFalse(finder.step(route,img,1.))
            self.assertFalse(finder.step(route,img,1.2))
            self.assertTrue(finder.timed)
            deadline=finder.deadline
            visible[0]=False
            raised=None
            for t in range(2,60):
                try:
                    finder.step(route,img,t)
                except RewardSearchStopped:
                    raised=t
                    break
            self.assertIsNotNone(raised)
            self.assertLess(raised,40)
            self.assertEqual(finder.deadline,deadline)

    def test_take_requires_two_consecutive_matching_prompts(self):
        route=Mock()
        finder=RewardApproach()
        prompt=[False]
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',side_effect=lambda img,kind,reader=None:prompt[0]), \
             patch('daily.dv.marker',return_value=(640,160)):
            self.assertFalse(finder.step(route,None,1.))
            self.assertFalse(finder.step(route,None,1.2))
            self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])
            prompt[0]=True
            self.assertFalse(finder.step(route,None,2.0))
            self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])
            prompt[0]=False
            self.assertFalse(finder.step(route,None,2.2))
            self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])
            prompt[0]=True
            self.assertFalse(finder.step(route,None,3.0))
            self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])
            self.assertTrue(finder.step(route,None,3.2))
            self.assertEqual([c.args[0] for c in route.send.call_args_list].count('F'),1)

    def test_invalidate_view_keeps_approach_window_but_clears_positions(self):
        route=Mock()
        finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',return_value=(900,180)):
            self.assertFalse(finder.step(route,None,1.))
            self.assertFalse(finder.step(route,None,1.2))
            self.assertTrue(finder.timed)
            deadline=finder.deadline
            finder.invalidate_view()
            self.assertTrue(finder.active)
            self.assertTrue(finder.timed)
            self.assertEqual(finder.deadline,deadline)
            self.assertIsNone(finder.target)
            self.assertIsNone(finder.progress_view)
            self.assertIsNone(finder.prior)

    def test_restarted_elapsed_origin_does_not_rewind_or_inflate_budget(self):
        route=Mock()
        finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',return_value=(900,180)):
            self.assertFalse(finder.step(route,None,1.))
            self.assertFalse(finder.step(route,None,1.2))
            self.assertFalse(finder.step(route,None,5.))
            deadline=finder.deadline
            self.assertEqual(finder.elapsed,5.)
            self.assertFalse(finder.step(route,None,.1))
            self.assertEqual(finder.elapsed,5.)
            self.assertFalse(finder.step(route,None,.2))
            self.assertEqual(finder.elapsed,5.1)
            self.assertEqual(finder.deadline,deadline)

    def test_expired_window_does_not_start_fresh_timing_or_dispatch_f(self):
        for trusted in (False,True):
            finder=RewardApproach()
            route=Mock()
            with patch('daily.dv.navigation',return_value='world'), \
                 patch('daily.dv.prompt',return_value=False) as prompt, \
                 patch('daily.dv.marker',return_value=(900,180)):
                if trusted:
                    finder.step(route,None,1.)
                    finder.step(route,None,1.2)
                    prompt.return_value=True
                    finder.step(route,None,finder.deadline-.1)
                else:
                    finder.step(route,None,64.8)
                route.send.reset_mock()
                with self.assertRaises(RewardSearchStopped):finder.step(route,None,finder.deadline+.1)
                route.send.assert_not_called()

    def test_original_motion_caps_stay_terminal_during_extra_approach_time(self):
        for field,value,pos,strafe,bg in (('turns',120,(900,170),False,False),
                                          ('turns',35,(900,170),True,True),
                                          ('moves',36,(640,160),False,False),
                                          ('back_steps',18,(640,500),False,True)):
            with self.subTest(field=field,value=value):
                finder=RewardApproach()
                setattr(finder,field,value)
                finder.strafe=strafe
                finder.bypass=Mock(return_value=False)
                route=Mock(h=10)
                route.plan.background=bg
                with patch('daily.dv.navigation',return_value='world'), \
                     patch('daily.w.GetForegroundWindow',return_value=11), \
                     patch('daily.dv.prompt',return_value=False), \
                     patch('daily.dv.marker',return_value=pos):
                    finder.step(route,None,1.)
                    with self.assertRaises(RewardSearchStopped) as caught:finder.step(route,None,1.2)
                self.assertTrue(caught.exception.final)
                route.send.assert_not_called()

    def test_small_marker_bobbing_does_not_keep_stalled_camera_alive(self):
        finder=RewardApproach()
        route=Mock()
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=[(900,170)]*2+[(905,176)]*2+[(900,170)]*2):
            for t in (1.,1.2,12.,12.2,22.):finder.step(route,None,t)
            with self.assertRaises(RewardSearchStopped):finder.step(route,None,22.2)
        self.assertEqual(route.send.call_count,2)

    def test_reported_long_approach_still_uses_two_verified_interact_frames(self):
        for duration in (16,59,61,75):
            with self.subTest(duration=duration):
                finder=RewardApproach()
                route=Mock()
                pos=(1000,160)
                with patch('daily.dv.navigation',return_value='world'), \
                     patch('daily.dv.prompt',return_value=False) as prompt, \
                     patch('daily.dv.marker',side_effect=lambda img:pos):
                    for t in range(0,duration,10):
                        pos=(1000-4*t,160)
                        finder.step(route,None,4+t)
                        finder.step(route,None,4.2+t)
                    prompt.return_value=True
                    self.assertFalse(finder.step(route,None,4.2+duration))
                    self.assertTrue(finder.step(route,None,4.4+duration))
                self.assertEqual(sum(c.args[0]=='F' for c in route.send.call_args_list),1)


if __name__=='__main__':
    unittest.main()
