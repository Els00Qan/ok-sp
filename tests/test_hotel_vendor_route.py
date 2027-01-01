"""QA85 offline Route-level checks for the bounded clerk search."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from hotel_motion import Feedback
from hotel_protocol import PREFIX
from hotel_route import Route


def make_route(*, background=True, enabled=True, floor=10, total=12):
    route = Route()
    route.background = background
    route.vendor_search_enabled = enabled
    route.client_size = (1280, 720)
    route.window = 1
    route.floor, route.total = floor, total
    route.confirmed_room = (floor, total)
    route.room_probe = ((floor, total), -0.05)
    route.inside_shop = True
    route.marker_room = (floor, total)
    return route


def frame():
    img = np.zeros((720, 1280, 3), np.uint8)
    img[300:304, 300:304] = 80
    g = img[:, :, 0].copy()
    return img, g


class RouteVendorLookup(unittest.TestCase):
    def observe(self, route, img, g, now, marker, *, stage="doors",
                vendor_prompt=False, battle="", reader=None):
        marker_ref = {"value": marker}
        def supply_door(*args, **kwargs):
            value = marker_ref["value"]
            return None if value is None else ("supply", value[0], value[1])
        patches = [
            patch("hotel_route.floor_number", return_value=route.confirmed_room or (route.floor, route.total)),
            patch("hotel.timed_battle", return_value=battle),
            patch("hotel_route.doorway", return_value=None),
            patch("hotel_route.supply_door", side_effect=supply_door),
            patch("hotel_shop.vendor_prompt", return_value=vendor_prompt),
            patch("hotel.score", return_value=.9),
            patch("hotel_route.interaction_label", return_value="F"),
            patch("hotel_route.interaction_badge", return_value=False),
            patch.object(route.motion, "observe", return_value=Feedback()),
        ]
        from contextlib import ExitStack
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            return route.observe(img, g, stage, now, reader or Mock(words=Mock(return_value=[])))

    def test_route_proposes_short_left_side_step_and_waits_for_delivery(self):
        route = make_route()
        img, g = frame()
        # Frame 1: first sighting only; no action.
        seen = self.observe(route, img, g, 0., (303, 194))
        self.assertEqual(seen.action, "")
        self.assertIn("核对店员标志", seen.label)
        self.assertIsNone(route.vendor_search.attempted_room)
        # Frame 2: second fresh stable sighting creates a proposal; Route.propose
        # still needs one more matching frame before it exposes an action.
        seen = self.observe(route, img, g, .2, (303, 194))
        self.assertEqual(seen.action, "")
        self.assertEqual(route.vendor_search.attempted_room, (10, 12))
        self.assertEqual(route.vendor_search.steps, ())
        # Frame 3: same proposal matches and yields only a lateral move.
        seen = self.observe(route, img, g, .4, (303, 194))
        self.assertEqual(seen.action, "left")
        self.assertEqual(seen.point, (606, 388))
        self.assertEqual(route.pending, "vendor_side_left")
        # A proposal alone never increments the delivered-step counter.
        self.assertEqual(route.vendor_search.steps, ())
        self.assertNotEqual(seen.action, "F")
        self.assertNotEqual(seen.action, "click")
        # Hotel.record/Route.record is called only after a successful send.
        self.assertTrue(route.record("left", .4))
        self.assertEqual(route.vendor_search.steps, ("left",))
        self.assertIsNotNone(route.vendor_search.after)

    def test_no_progress_retreats_once_and_restores_normal_route(self):
        route = make_route()
        img, g = frame()
        for now in (0., .2):
            self.observe(route, img, g, now, (303, 194))
        side = self.observe(route, img, g, .4, (303, 194))
        self.assertEqual(side.action, "left")
        route.record("left", .4)
        # During the camera settling period the route must wait.
        waiting=self.observe(route, img, g, .6, (303, 194))
        self.assertEqual(waiting.action, "")
        self.assertEqual(route.vendor_search.phase, "side")
        # Marker did not move toward the aim after the delivered step.
        retreat = self.observe(route, img, g, 1.05, (303, 194))
        self.assertIn("退回原路径", retreat.label)
        self.assertEqual(retreat.action, "")  # first retreat proposal waits for match
        self.assertEqual(route.vendor_search.phase, "retreat")
        retreat = self.observe(route, img, g, 1.25, (303, 194))
        self.assertEqual(retreat.action, "right")
        self.assertEqual(route.pending, "vendor_back_right")
        self.assertEqual(route.vendor_search.retreat_sent, 0)
        route.record("right", 1.25)
        self.assertEqual(route.vendor_search.retreat_sent, 1)
        self.assertEqual(route.vendor_search.phase, "done")
        # Even if the marker is still visible, the same room never retries.
        for now in (1.8, 2., 2.2, 2.4):
            seen = self.observe(route, img, g, now, (303, 194))
            self.assertNotEqual(route.pending, "vendor_side_left")
            self.assertNotIn("核对店员标志", seen.label)
        self.assertEqual(route.vendor_search.steps, ("left",))

    def test_progress_allows_next_bounded_side_step(self):
        route = make_route()
        img, g = frame()
        for now in (0., .2):
            self.observe(route, img, g, now, (303, 194))
        side = self.observe(route, img, g, .4, (303, 194))
        self.assertEqual(side.action, "left")
        route.record("left", .4)
        # NPC marker moved right toward the aim by 127 px: clear progress.
        seen = self.observe(route, img, g, 1.05, (430, 194))
        self.assertEqual(seen.action, "")
        self.assertIn("确认店员位置", seen.label)
        seen = self.observe(route, img, g, 1.25, (430, 194))
        self.assertEqual(seen.action, "")  # propose first sighting
        seen = self.observe(route, img, g, 1.45, (430, 194))
        self.assertEqual(seen.action, "left")
        self.assertEqual(route.vendor_search.steps, ("left",))
        route.record("left", 1.45)
        self.assertEqual(route.vendor_search.steps, ("left", "left"))

    def test_existing_vendor_prompt_hands_off_without_f_or_extra_step(self):
        route = make_route()
        img, g = frame()
        for now in (0., .2):
            self.observe(route, img, g, now, (303, 194))
        side = self.observe(route, img, g, .4, (303, 194))
        self.assertEqual(side.action, "left")
        route.record("left", .4)
        # Existing hotel verification reports a 购买 prompt and F badge.
        seen = self.observe(route, img, g, 1.05, (430, 194), vendor_prompt=True)
        self.assertEqual(seen.action, "")
        self.assertIn("店员提示", seen.label)
        self.assertEqual(route.vendor_search.phase, "done")
        self.assertEqual(route.vendor_search.retreat, ())
        self.assertNotEqual(seen.action, "F")

    def test_battle_cancels_active_search_without_movement(self):
        route = make_route()
        img, g = frame()
        for now in (0., .2):
            self.observe(route, img, g, now, (303, 194))
        side = self.observe(route, img, g, .4, (303, 194))
        self.assertEqual(side.action, "left")
        route.record("left", .4)
        seen = self.observe(route, img, g, 1.05, (430, 194), battle="normal")
        self.assertNotIn(seen.action, ("left", "right", "F"))
        self.assertEqual(route.vendor_search.phase, "done")
        self.assertEqual(route.vendor_search.retreat, ())
        # No retry in the same room once the fight/cancel ends.
        for now in (.8, 1., 1.2):
            self.observe(route, img, g, now, (303, 194))
            self.assertNotEqual(route.pending, "vendor_side_left")

    def test_foreground_and_auto_shop_disabled_never_attempt(self):
        img, g = frame()
        for label, kwargs in (("foreground", dict(background=False)),
                              ("disabled", dict(enabled=False))):
            with self.subTest(case=label):
                route = make_route(**kwargs)
                for now in (0., .2, .4, .6):
                    seen = self.observe(route, img, g, now, (303, 194))
                    self.assertNotEqual(seen.action, "F")
                    self.assertNotIn("店员", seen.label)
                self.assertIsNone(route.vendor_search.attempted_room)
                self.assertFalse(route.vendor_search.active)

    def test_shop_exit_and_stage_change_cancel_without_movement(self):
        route = make_route()
        img, g = frame()
        for now in (0., .2):
            self.observe(route, img, g, now, (303, 194))
        side = self.observe(route, img, g, .4, (303, 194))
        self.assertEqual(side.action, "left")
        route.record("left", .4)
        route.cancel_vendor_search()
        self.assertEqual(route.vendor_search.phase, "done")
        self.assertEqual(route.vendor_search.retreat, ())
        # A shop_exit observation marks vendor=True and cancels as well.
        route2 = make_route()
        route2.vendor_search.phase = "side"
        route2.vendor_search.attempted_room = (10, 12)
        seen = self.observe(route2, img, g, 0., (303, 194), stage="shop_exit")
        self.assertNotIn("店员", seen.label)
        self.assertEqual(route2.vendor_search.phase, "done")

    def test_renewal_keeps_once_per_room_guard_and_reset_only_carries_it(self):
        route = make_route()
        route.vendor_search.attempted_room = (10, 12)
        route.vendor_search.phase = "done"
        renewed = route.renewed()
        self.assertEqual(renewed.vendor_search.attempted_room, (10, 12))
        self.assertEqual(renewed.vendor_search.phase, "done")
        reset = route.renewed(reset=True)
        self.assertEqual(reset.vendor_search.attempted_room, (10, 12))
        self.assertEqual(reset.vendor_search.phase, "idle")
        self.assertEqual(reset.vendor_search.steps, ())
        # A room change in the same route gets a fresh guard.
        route.floor, route.total = 10, 12
        route.vendor_search = type(route.vendor_search)()
        blank = np.zeros((720, 1280), np.uint8)
        route._door_enter_room(blank, 0., 11)
        self.assertIsNone(route.vendor_search.attempted_room)
        self.assertEqual(route.confirmed_room, (10, 12))


if __name__ == "__main__":
    unittest.main()
