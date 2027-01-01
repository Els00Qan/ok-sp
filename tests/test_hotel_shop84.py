"""Offline QA84 regression checks for the Modern shop exit and silver arch.

All frames are synthetic and all detector/OCR boundaries are local to this
file. No sample directory or live game access is required.
"""
import unittest
from unittest.mock import patch

import numpy as np

from hotel_motion import Feedback
from hotel_protocol import PREFIX
from hotel_route import Route
from vision import Seen
from worker import same_door_view


def shop_route(floor=4):
    route = Route()
    route.background = True
    route.client_size = (1280, 720)
    route.window = 1
    route.floor, route.total = floor, 12
    route.confirmed_room = (floor, 12)
    route.inside_shop = True
    route.door_id = 3
    route.walks = 2
    return route


def choose(route, img, g, now, floor):
    route.now = now
    return route._choose_door(img, g, now, None, floor)


IMG = np.zeros((720, 1280, 3), np.uint8)
GRAY = np.zeros((720, 1280), np.uint8)


def fresh_gray():
    g = GRAY.copy()
    g[300:380, 500:580] = 5
    return g


def frame(floor=4, mist=0):
    img = np.zeros((720, 1280, 3), np.uint8)
    img[2, 2, 0] = floor
    if mist:
        img[16:470, 825:1210] = mist
    return img


class FloorReader:
    """Minimal OCR reader for the room fraction crop, driven by a pixel."""
    def __init__(self, fixed=None):
        self.fixed = fixed

    def words(self, img, l, t, r, b, *args):
        if (l, t, r, b) != (19, 95, 106, 128):
            return []
        floor = self.fixed if self.fixed is not None else int(img[2, 2, 0])
        if not 1 <= floor <= 12:
            return []
        return [(f'{floor}/12', 60, 110)]


def cross_route(floor=4, now=8.):
    route = shop_route(floor)
    route.pending = 'cross'
    route.last = ('cross', 'walk', (640, 80))
    route.silver_until = 10.
    route.now = now
    route.vendor = False
    return route


class WorkerSilverCrossRecheck(unittest.TestCase):
    def check(self, route, previous, current, reader, centers=(429, 430),
              rooms=('doors', 'doors'), battles=(False, False)):
        # worker.room/timed_battle see the current frame first, then previous.
        # centers are previous, then current.
        with patch('worker.room', side_effect=list(rooms)), \
                patch('hotel.timed_battle', side_effect=list(battles)), \
                patch('hotel.door_objective', return_value=True), \
                patch('hotel_route.silver_shop_centre',
                      side_effect=list(centers)):
            return same_door_view(previous, current, reader, route)

    def test_animated_silver_arch_cross_is_verified_by_two_fresh_samples(self):
        reader = FloorReader()
        # Mist animation spoils generic whole-scene stability but not the
        # complete-arch check.
        for floor in (4, 10):
            route = cross_route(floor)
            with self.subTest(floor=floor):
                self.assertTrue(self.check(route, frame(floor),
                                           frame(floor, mist=50), reader,
                                           centers=(429, 430)))
        self.assertTrue(self.check(cross_route(10), frame(10),
                                   frame(10, mist=50), reader,
                                   centers=(429, 453)))
        self.assertFalse(self.check(cross_route(10), frame(10),
                                    frame(10, mist=50), reader,
                                    centers=(429, 454)))
        for centers in ((412, 462), (429, 462), (462, 412),
                        (429, None), (None, 430)):
            with self.subTest(centers=centers):
                self.assertFalse(self.check(cross_route(4), frame(4),
                                            frame(4, mist=50), reader,
                                            centers=centers))

    def test_silver_cross_recheck_rejects_forged_or_unsafe_state(self):
        reader = FloorReader()
        previous, current = frame(4), frame(4, mist=50)
        # Same floor-10 pair with route.confirmed_room forged to 4/12.
        self.assertFalse(self.check(cross_route(4), frame(10),
                                    frame(10, mist=50), reader,
                                    centers=(429, 430)))
        for old, new in ((4, 10), (10, 4)):
            with self.subTest(old=old, new=new):
                self.assertFalse(self.check(cross_route(4), frame(old),
                                            frame(new, mist=50), reader,
                                            centers=(429, 430)))
        self.assertFalse(self.check(cross_route(4), previous, current, None))
        self.assertFalse(self.check(cross_route(4), previous, current, reader,
                                    rooms=('lobby', 'doors')))
        self.assertFalse(self.check(cross_route(4), previous, current, reader,
                                    rooms=('doors', 'lobby')))
        self.assertFalse(self.check(cross_route(4), previous, current, reader,
                                    battles=(True, False)))
        self.assertFalse(self.check(cross_route(4), previous, current, reader,
                                    battles=(False, 'normal')))
        # Violent scene jump and duplicate sampled frames.
        self.assertFalse(self.check(cross_route(4), previous, frame(4, mist=60),
                                    reader, centers=(429, 430)))
        same = frame(4)
        self.assertFalse(self.check(cross_route(4), same, same.copy(), reader,
                                    centers=(429, 429)))
        self.assertFalse(self.check(cross_route(4), same, same, reader,
                                    centers=(429, 429)))
        cases = []
        route = cross_route(4)
        route.background = False
        cases.append(('background', route))
        route = cross_route(4)
        route.vendor = True
        cases.append(('vendor', route))
        route = cross_route(4)
        route.last = ('silver_align', 'left', (640, 360))
        cases.append(('last action', route))
        route = cross_route(4)
        route.last = None
        cases.append(('missing last action', route))
        route = cross_route(4)
        route.floor, route.total = 10, 12
        cases.append(('route room', route))
        route = cross_route(4)
        route.now = 11.
        cases.append(('stale silver window', route))
        route = cross_route(4)
        route.confirmed_room = (3, 12)
        cases.append(('other room', route))
        for label, route in cases:
            with self.subTest(case=label):
                self.assertFalse(self.check(route, previous, current, reader))


class SilverRecovery(unittest.TestCase):
    def recent_route(self, floor=4):
        route = shop_route(floor)
        route.inside_shop = False
        route.leaf_steps = 2
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=None):
            self.assertFalse(choose(route, IMG, GRAY, 1., floor).action)
            step = choose(route, IMG, GRAY, 1.2, floor)
            self.assertEqual(step.action, 'left')
            self.assertTrue(route.record('left', 1.2))
        return route

    def test_clipped_silver_recovery_respects_leaf_budget_inside_shop(self):
        route = shop_route(4)
        route.leaf_steps = 2
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=None):
            self.assertFalse(choose(route, IMG, GRAY, 1., 4).action)
            step = choose(route, IMG, GRAY, 1.2, 4)
        self.assertEqual(step.action, 'left')
        self.assertEqual(route.pending, 'silver_align')
        self.assertTrue(route.record('left', 1.2))
        self.assertEqual(route.leaf_steps, 3)
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=None):
            repeated = choose(route, IMG, GRAY, 1.4, 4)
        self.assertFalse(repeated.action)
        self.assertIn('银色门框', repeated.label)
        self.assertEqual(route.leaf_steps, 3)

        exhausted = shop_route(4)
        exhausted.leaf_steps = 3
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=None), \
                patch.object(exhausted, '_door_leaf', return_value=None), \
                patch.object(exhausted, '_door_recover', return_value=True):
            self.assertIs(choose(exhausted, IMG, GRAY, 1., 4), True)
        self.assertEqual(exhausted.leaf_steps, 3)

    def test_leaf_budget_falls_through_to_original_recovery(self):
        route = shop_route(4)
        route.inside_shop = False
        route.leaf_steps = 3
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch.object(route, '_door_leaf', return_value=None), \
                patch.object(route, '_door_recover', return_value=True):
            self.assertIs(choose(route, IMG, GRAY, 1., 4), True)

    def test_last_silver_step_at_leaf_budget_keeps_fresh_arch_cross(self):
        route = self.recent_route(4)
        self.assertEqual(route.leaf_steps, 3)
        with patch('hotel_route.silver_shop_edge', return_value=None), \
                patch('hotel_route.silver_shop_centre', return_value=462):
            first = choose(route, IMG, GRAY, 1.4, 4)
            self.assertFalse(first.action)
            second = choose(route, IMG, fresh_gray(), 1.6, 4)
        self.assertEqual(second.action, 'walk')
        self.assertEqual(route.pending, 'cross')

    @staticmethod
    def scene_frame(level):
        g = GRAY.copy()
        g[300:380, 500:580] = level
        return g

    def test_silver_fast_cross_requires_two_stable_complete_centres(self):
        route = self.recent_route(4)
        with patch('hotel_route.silver_shop_edge', return_value=None), \
                patch('hotel_route.silver_shop_centre', side_effect=[412, 462, 462]):
            first = choose(route, IMG, GRAY, 1.4, 4)
            jumped = choose(route, IMG, fresh_gray(), 1.6, 4)
            stable = choose(route, IMG, self.scene_frame(9), 1.8, 4)
        self.assertFalse(first.action)
        self.assertFalse(jumped.action)
        self.assertEqual(stable.action, 'walk')

        route = self.recent_route(4)
        with patch('hotel_route.silver_shop_edge', return_value=None), \
                patch('hotel_route.silver_shop_centre', side_effect=[429, 430]):
            first = choose(route, IMG, GRAY, 1.4, 4)
            stable = choose(route, IMG, fresh_gray(), 1.6, 4)
        self.assertFalse(first.action)
        self.assertEqual(stable.action, 'walk')

    def test_silver_fast_cross_drops_evidence_after_missing_or_stale_centre(self):
        route = self.recent_route(4)
        with patch('hotel_route.silver_shop_edge', return_value=None), \
                patch('hotel_route.silver_shop_centre', side_effect=[462, None, 462, 462]):
            actions = [choose(route, IMG, g, t, 4).action
                       for g, t in zip((GRAY, fresh_gray(), self.scene_frame(9),
                                        self.scene_frame(13)), (1.4, 1.6, 1.8, 2.0))]
        self.assertEqual(actions, ['', '', '', 'walk'])

        route = self.recent_route(4)
        with patch('hotel_route.silver_shop_edge', return_value=None), \
                patch('hotel_route.silver_shop_centre', return_value=462):
            first = choose(route, IMG, GRAY, 1.4, 4)
            stale = choose(route, IMG, fresh_gray(), 3.5, 4)
            fresh = choose(route, IMG, self.scene_frame(9), 3.7, 4)
        self.assertFalse(first.action)
        self.assertFalse(stale.action)
        self.assertEqual(fresh.action, 'walk')

    def test_silver_step_at_leaf_budget_waits_for_arch_instead_of_sweeping(self):
        route = self.recent_route(4)
        blind = Seen(PREFIX + 'blind', 'walk', (200, 200))
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=None), \
                patch.object(route, '_door_leaf', return_value=blind) as leaf, \
                patch.object(route, '_door_recover', return_value=True):
            seen = choose(route, IMG, GRAY, 1.4, 4)
        self.assertFalse(seen.action)
        self.assertIn('银色门框', seen.label)
        leaf.assert_not_called()

    def test_lost_arch_shortly_after_silver_step_waits_without_sweep(self):
        route = self.recent_route(4)
        blind = Seen(PREFIX + 'blind', 'walk', (200, 200))
        with patch('hotel_route.silver_shop_edge', return_value=None), \
                patch('hotel_route.silver_shop_centre', return_value=None), \
                patch.object(route, '_door_leaf', return_value=blind) as leaf, \
                patch.object(route, '_door_recover', return_value=True):
            for now in (1.4, 1.8):
                seen = choose(route, IMG, GRAY, now, 4)
                self.assertFalse(seen.action)
                self.assertNotEqual(route.pending, 'search')
        leaf.assert_not_called()

    def test_exhausted_leaf_budget_waits_when_border_remains(self):
        route = shop_route(4)
        route.inside_shop = False
        route.leaf_steps = 3
        route.silver_until = 9.
        blind = Seen(PREFIX + 'blind', 'walk', (200, 200))
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=None), \
                patch.object(route, '_door_leaf', return_value=blind) as leaf:
            seen = choose(route, IMG, GRAY, 1., 4)
        self.assertFalse(seen.action)
        self.assertIn('银色门框', seen.label)
        leaf.assert_not_called()

    def test_expired_silver_window_falls_back_without_blind_walk(self):
        route = shop_route(4)
        route.inside_shop = False
        route.leaf_steps = 3
        route.silver_until = 0.
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=None), \
                patch.object(route, '_door_leaf', return_value=None), \
                patch.object(route, '_door_recover', return_value=True):
            self.assertIs(choose(route, IMG, GRAY, 1., 4), True)

    def test_consumed_leaf_budget_does_not_block_fresh_arch_cross(self):
        for floor in (4, 10):
            route = shop_route(floor)
            route.inside_shop = False
            route.leaf_steps = 3
            route.silver_until = 9.
            with self.subTest(floor=floor), \
                    patch('hotel_route.silver_shop_edge', return_value=None), \
                    patch('hotel_route.silver_shop_centre', return_value=430):
                first = choose(route, IMG, GRAY, 1., floor)
                self.assertFalse(first.action)
                second = choose(route, IMG, fresh_gray(), 1.2, floor)
            self.assertEqual(second.action, 'walk')
            self.assertEqual(route.pending, 'cross')

    def test_blocked_silver_step_suppresses_repeat_only_within_window(self):
        route = self.recent_route(4)
        blocked = Feedback(still=True, stale_side=True, move='left', confidence=.9)
        with patch.object(route.motion, 'observe', return_value=blocked), \
                patch.object(route.gate, 'observe', return_value=None):
            route.now = 1.4
            route.feedback(GRAY, 1.4)
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=None):
            early = choose(route, IMG, GRAY, 1.6, 4)
            repeat = choose(route, IMG, fresh_gray(), 2.0, 4)
        for seen in (early, repeat):
            self.assertFalse(seen.action)
            self.assertIn('银色门框', seen.label)
        self.assertIsNone(route.pending)
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=462), \
                patch.object(route, '_door_leaf', return_value=None) as leaf, \
                patch.object(route, '_door_recover', return_value=True) as recover:
            late = choose(route, IMG, fresh_gray(), 10., 4)
            much_late = choose(route, IMG, fresh_gray(), 100., 4)
        self.assertIs(late, True)
        self.assertIs(much_late, True)
        leaf.assert_called()
        self.assertEqual(recover.call_count, 2)
        self.assertFalse(route.silver_blocked)
        self.assertEqual(route.silver_until, 0.)

    def test_blocked_silver_step_still_reevaluates_fresh_complete_arch(self):
        route = self.recent_route(4)
        blocked = Feedback(still=True, stale_side=True, move='left', confidence=.9)
        with patch.object(route.motion, 'observe', return_value=blocked), \
                patch.object(route.gate, 'observe', return_value=None):
            route.now = 1.4
            route.feedback(GRAY, 1.4)
        with patch('hotel_route.silver_shop_edge', return_value=201), \
                patch('hotel_route.silver_shop_centre', return_value=462):
            first = choose(route, IMG, GRAY, 1.6, 4)
            same = choose(route, IMG, GRAY, 1.8, 4)
            fresh = choose(route, IMG, fresh_gray(), 2.0, 4)
        self.assertFalse(first.action)
        self.assertFalse(same.action)
        self.assertEqual(fresh.action, 'walk')
        self.assertEqual(route.pending, 'cross')

    def test_silver_recovery_never_fires_in_other_room_states(self):
        cases = (
            ('normal floor 3', 3, 12, (3, 12), False, ''),
            ('checkout floor 12', 12, 12, (12, 12), False, ''),
            ('shop exit vendor f4', 4, 12, (4, 12), True, ''),
            ('shop exit vendor f10', 10, 12, (10, 12), True, ''),
            ('8-room run', 4, 8, (4, 8), False, ''),
            ('already supply approach', 4, 12, (4, 12), False, 'supply'),
        )
        for label, floor, total, confirmed, vendor, focus in cases:
            with self.subTest(case=label):
                route = shop_route(floor)
                route.total = total
                route.confirmed_room = confirmed
                route.vendor = vendor
                route.focus_kind = focus
                with patch('hotel_route.silver_shop_edge', return_value=201) as edge, \
                        patch('hotel_route.silver_shop_centre', return_value=462) as centre, \
                        patch.object(route, '_door_leaf',
                                     return_value=Seen(PREFIX + '等待核对', None)):
                    seen = choose(route, IMG, GRAY, 1., floor)
                edge.assert_not_called()
                centre.assert_not_called()
                self.assertNotIn(seen.action, ('left', 'right', 'back', 'walk'))


if __name__ == '__main__':
    unittest.main()
