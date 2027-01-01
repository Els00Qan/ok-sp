"""Background re-anchor once the verified crossing budget is spent.

Live background runs reached a battle threshold, spent all CROSS_CONTINUE_LIMIT
forward pulses, and then stalled with no inputs at all: the oblique side-sill
``leaf_diagonal`` proposal and the recovery ``retreat`` proposal alternated
frames and overwrote each other's two-frame confirmation token. Neither was
ever dispatched. These replay tests keep the decision exclusive.
"""
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from hotel_route import CROSS_CONTINUE_LIMIT, Route
from tests.test_hotel_route import draw


class BackgroundReanchor(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('hotel_route.doorway', return_value=None))
        for name in ('low_sill', 'close_arch', 'portal_lintel', 'front_opening',
                     'side_sill', 'door_handle', 'open_leaf', 'threshold_center',
                     'supply_opening', 'supply_door'):
            self.enterContext(patch('hotel_route.'+name, return_value=None))
        self.g = draw('floor2')
        # Background navigation rejects an all-black captured scene.
        self.g[130:540, 120:1160] = 80
        self.img = cv2.cvtColor(self.g, cv2.COLOR_GRAY2BGR)
        self.reader = Mock()
        self.reader.words.side_effect = (
            lambda img, x, y, right, bottom, th, sc:
            [('2/12', 56, 110)] if (x, y, right, bottom) == (19, 95, 106, 128) else [])

    def route(self, **values):
        r = Route()
        r.background = True
        r.floor, r.total = 2, 12
        r.confirmed_room = (2, 12)
        r.focus_kind = 'normal'
        r.approaching = True
        r.cross_near = True
        r.cross_steps = CROSS_CONTINUE_LIMIT
        r.walk_at = .5
        r.recover_at = 0.
        r.room_probe = ((2, 12), .8)
        for key, value in values.items():
            setattr(r, key, value)
        return r

    def frames(self, r, t, count=2):
        seen = None
        for i in range(count):
            seen = r.observe(self.img, self.g, 'doors', t + .3*i, self.reader)
        return seen

    def test_spent_crossing_budget_aligns_instead_of_alternating(self):
        r = self.route()
        with patch.object(Route, 'near_opening_center', return_value=310):
            for t in (1., 1.3):
                step = r.observe(self.img, self.g, 'doors', t, self.reader)
            self.assertEqual((step.action, r.pending), ('left', 'threshold'))
            # The oblique side-sill walk is never proposed with no budget.
            self.assertNotIn('斜穿', step.label)
            r.record(step.action, 1.4)
        self.assertEqual(r.cross_steps, 0)
        self.assertTrue(r.cross_near)
        with patch.object(Route, 'near_opening_center', return_value=310):
            for t in (2., 2.3):
                step = r.observe(self.img, self.g, 'doors', t, self.reader)
            self.assertEqual((step.action, r.pending), ('left', 'threshold'))

    def test_corrected_lane_resumes_a_bounded_crossing(self):
        r = self.route()
        with patch.object(Route, 'near_opening_center', return_value=310):
            for t in (1., 1.3):
                step = r.observe(self.img, self.g, 'doors', t, self.reader)
            self.assertEqual(step.action, 'left')
            r.record(step.action, 1.4)
        self.assertEqual((r.cross_steps, r.cross_near), (0, True))
        r.until = 0.
        with patch.object(Route, 'near_opening_center', return_value=525):
            for t in (2., 2.3):
                step = r.observe(self.img, self.g, 'doors', t, self.reader)
            self.assertEqual((step.action, r.pending), ('walk', 'cross'))
            r.record(step.action, 2.4)
        self.assertEqual(r.cross_steps, 1)

    def test_no_opening_geometry_backs_out_once_then_never_blinds(self):
        r = self.route()
        with patch.object(Route, 'near_opening_center', return_value=None):
            for t in (1., 1.3):
                step = r.observe(self.img, self.g, 'doors', t, self.reader)
            self.assertEqual((step.action, r.pending), ('back', 'retreat'))
            self.assertNotIn('斜穿', step.label)
            r.record(step.action, 1.4)
        self.assertEqual(r.back_steps, 1)
        self.assertFalse(r.cross_near)
        with patch.object(Route, 'near_opening_center', return_value=None):
            for i in range(8):
                step = r.observe(self.img, self.g, 'doors', 2. + .5*i, self.reader)
                self.assertNotEqual(step.action, 'walk')
                if step.action:
                    r.record(step.action, 2. + .5*i)


if __name__ == '__main__':
    unittest.main()
