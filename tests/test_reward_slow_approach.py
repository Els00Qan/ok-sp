"""Slow reward marker displacement must accumulate without credit for oscillation."""
import unittest
from unittest.mock import Mock,patch
from daily import RewardApproach,RewardSearchStopped

class GradualApproach(unittest.TestCase):
    def test_continuous_drift_is_not_a_revisited_marker(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False) as prompt, \
             patch('daily.dv.marker') as marker:
            # Four-pixel steps at a steady rate, never a 30px jump.
            for n in range(111):
                marker.return_value=(1080-4*n,185)
                self.assertFalse(finder.step(route,None,4+n*.6))
            self.assertAlmostEqual(finder.deadline,124.6)
            prompt.return_value=True
            self.assertFalse(finder.step(route,None,70.2))
            self.assertTrue(finder.step(route,None,70.4))
            self.assertEqual(sum(c.args[0]=='F' for c in route.send.call_args_list),1)

    def test_jitter_at_two_separate_locations_still_stalls(self):
        finder=RewardApproach()
        route=Mock()
        route.plan.background=False
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker') as marker:
            with self.assertRaises(RewardSearchStopped):
                for n in range(50):
                    marker.return_value=((750,752,901,897)[n%4],175+n%3)
                    finder.step(route,None,n*.5)
        self.assertLessEqual(n*.5,24.)
        self.assertNotIn('F',[c.args[0] for c in route.send.call_args_list])
