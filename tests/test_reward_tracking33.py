"""Post-battle reward tracking: off-camera cues, glare, fresh prompts and late frames."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

import daily_vision as dv
from daily import RewardApproach, RewardSearchStopped


class RewardTrackingSafety(unittest.TestCase):
    def test_foreground_edge_and_behind_arrows_only_turn(self):
        cases=(((181,294),'turn_left'),((1102,320),'turn_right'),
               ((640,542),'turn_left'),((753,542),'turn_right'))
        for pos,expected in cases:
            with self.subTest(pos=pos):
                finder=RewardApproach()
                route=Mock()
                route.plan.background=False
                with patch('daily.dv.navigation',return_value='world'), \
                     patch('daily.dv.prompt',return_value=False), \
                     patch('daily.dv.marker',return_value=pos), \
                     patch('daily.w.GetForegroundWindow',return_value=1):
                    self.assertFalse(finder.step(route,None,1.))
                    self.assertFalse(finder.step(route,None,1.2))
                moves=[c.args[0] for c in route.send.call_args_list]
                self.assertEqual(moves,[expected])
                self.assertFalse(any(m in ('walk','near','back') for m in moves))

    def test_first_prompt_stops_movement_even_when_prompt_and_guide_flicker(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        state={'prompt':False,'marker':(900,160)}
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',side_effect=lambda img,kind,reader=None:state['prompt']), \
             patch('daily.dv.marker',side_effect=lambda img:state['marker']):
            self.assertFalse(finder.step(route,None,1.))
            self.assertFalse(finder.step(route,None,1.2))
            moves_before=len(route.send.call_args_list)
            state['prompt']=True
            self.assertFalse(finder.step(route,None,1.4))
            # Losing the prompt or moving the old guide never resumes movement.
            state['prompt']=False
            state['marker']=(300,200)
            for t in (1.6,2.,2.4):
                self.assertFalse(finder.step(route,None,t))
            self.assertEqual(len(route.send.call_args_list),moves_before)
            self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])
            state['prompt']=True
            self.assertFalse(finder.step(route,None,3.))
            self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])
            self.assertTrue(finder.step(route,None,3.2))
            self.assertEqual([c.args[0] for c in route.send.call_args_list].count('F'),1)

    def test_late_or_repeated_frame_cannot_complete_f_confirmation(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',side_effect=[False,False,True,True,True,True]), \
             patch('daily.dv.marker',return_value=(640,160)):
            self.assertFalse(finder.step(route,None,1.))
            self.assertFalse(finder.step(route,None,1.2))
            self.assertFalse(finder.step(route,None,2.))     # first fresh prompt
            self.assertFalse(finder.step(route,None,2.))     # repeated timestamp
            self.assertFalse(finder.step(route,None,1.5))    # late frame
            self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])
            self.assertTrue(finder.step(route,None,2.2))
            self.assertEqual([c.args[0] for c in route.send.call_args_list].count('F'),1)

    def test_close_approach_requires_a_new_frame_after_each_step(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',return_value=(640,119)):
            self.assertFalse(finder.step(route,None,1.))
            self.assertFalse(finder.step(route,None,1.2))
            self.assertEqual(route.send.call_count,1)
            self.assertFalse(finder.step(route,None,1.2))
            self.assertEqual(route.send.call_count,1)
            self.assertFalse(finder.step(route,None,1.4))
            self.assertEqual(route.send.call_count,1)
            self.assertFalse(finder.step(route,None,1.6))
            self.assertEqual(route.send.call_count,2)
        self.assertEqual([c.args[0] for c in route.send.call_args_list],['near','near'])

    def test_flip_flopping_guide_stops_turning(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        points=[(330,215),(330,215),(950,180),(950,180),
                (330,215),(330,215),(950,180),(950,180)]
        durations=iter([1.,1.2,1.4,1.6,1.8,2.,2.2,2.4])
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=points):
            with self.assertRaises(RewardSearchStopped):
                for _ in points:finder.step(route,None,next(durations))
        moves=[c.args[0] for c in route.send.call_args_list]
        self.assertLessEqual(len(moves),3)
        self.assertNotIn('F',moves)

    def test_alternating_marker_does_not_renew_progress_window(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        pos=[(900,160),(900,160),(720,160),(720,160)]*18
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=pos):
            raised=None
            for i,t in enumerate(1+i*.5 for i in range(len(pos))):
                try:finder.step(route,None,t)
                except RewardSearchStopped:
                    raised=t
                    break
        self.assertIsNotNone(raised)
        self.assertLess(raised,25.)
        self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])

    def test_repeated_guide_loss_stops_instead_of_blind_chasing(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        points=[(640,160),(640,160),None,(640,160),(640,160),None,
                (640,160),(640,160),None,(640,160),(640,160),None]
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=points):
            with self.assertRaises(RewardSearchStopped):
                for i in range(len(points)):finder.step(route,None,1+i*.2)
        self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])


class RewardMarkerGlare(unittest.TestCase):
    def test_flat_overexposed_glare_is_not_a_reward_marker(self):
        white=np.full((720,1280,3),255,np.uint8)
        self.assertIsNone(dv.marker(white))
        glare=np.full((720,1280,3),240,np.uint8)
        self.assertIsNone(dv.marker(glare))

    def test_marker_on_a_bright_background_is_still_found(self):
        img=np.zeros((720,1280,3),np.uint8)
        img[190:400,600:900]=225
        x,y=753,294
        img[y-9:y+9,x-12:x+13]=dv.T['loot'][:,:,None]
        self.assertEqual(dv.marker(img),(x,y))

    def test_prompt_ocr_fallback_needs_key_and_action_on_the_same_row(self):
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        reader.words.side_effect=[[('F',632,375)],[('领取奖励',736,380)]]
        with patch('daily_vision.interaction_label',return_value='F'), \
             patch('vision.interaction_label',return_value='F'):
            self.assertTrue(dv.prompt(img,'take',reader))
        reader.words.side_effect=[[('F',632,375)],[('领取奖励',736,392)]]
        with patch('daily_vision.interaction_label',return_value='F'), \
             patch('vision.interaction_label',return_value='F'):
            self.assertFalse(dv.prompt(img,'take',reader))
        reader.words.side_effect=[[('领取奖励',736,380)],[('领取奖励',736,380)]]
        with patch('daily_vision.interaction_label',return_value='F'), \
             patch('vision.interaction_label',return_value='F'):
            self.assertFalse(dv.prompt(img,'take',reader))


if __name__=='__main__':
    unittest.main()
