"""QA85: background hourglass turns are verified without touching foreground search."""
import sys
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import Mock, patch

import cv2
import numpy as np

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


import hotel
Approach = hotel.Approach
Hotel = hotel.Hotel
APPROACH_TURNS = hotel.APPROACH_TURNS


def scene(noise=0, wall=0):
    """Textured 720p grayscale sides; room_view std > 9 and no dark interior."""
    y, x = np.mgrid[0:720, 0:1280]
    base = (((x // 17 + y // 13 + wall) % 7) * 12 + 48).astype(np.int16)
    rng = np.random.default_rng(noise + 1000)
    noise = rng.integers(-1, 2, size=base.shape, dtype=np.int16)
    return np.clip(base + noise, 0, 255).astype(np.uint8)


def observe(path, g, now, *, background=True):
    img = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    return path.observe(img, g, now, background=background)


def deliver(path, g, now, *, background=True):
    seen = observe(path, g, now, background=background)
    assert seen.action == "turn_right", seen.action
    path.record(seen.action, now + .05, background=background)
    return seen


class ApproachBackgroundSearch(TestCase):
    def setUp(self):
        self.find = patch("hotel.find_glass", return_value=None)
        self.find.start()
        self.addCleanup(self.find.stop)

    def test_two_delivered_still_background_turns_stall_without_a_third_turn(self):
        path = Approach()
        self.assertFalse(observe(path, scene(0, 0), 0.).action)
        deliver(path, scene(0, 0), 1.3)
        self.assertEqual(path.missing_turns, 1)
        seen = observe(path, scene(1, 0), 1.9)
        self.assertFalse(seen.action)
        self.assertEqual(path.ineffective_turns, 1)
        self.assertFalse(path.background_stalled)
        deliver(path, scene(1, 0), 2.6)
        self.assertEqual(path.missing_turns, 2)
        seen = observe(path, scene(2, 0), 3.2)
        self.assertFalse(seen.action)
        self.assertIn("后台转动无效", seen.label)
        self.assertTrue(path.background_stalled)
        self.assertEqual(path.ineffective_turns, 2)
        # No third rotation while waiting for the existing reset path.
        for t in (3.8, 5.0, 6.2):
            seen = observe(path, scene(3, 0), t)
            self.assertFalse(seen.action)
        self.assertEqual(path.missing_turns, 2)
        self.assertEqual(path.steps, 0)

    def test_changed_view_resets_consecutive_failures_and_keeps_searching(self):
        path = Approach()
        self.assertFalse(observe(path, scene(0, 0), 0.).action)
        deliver(path, scene(0, 0), 1.3)
        self.assertFalse(observe(path, scene(1, 0), 1.9).action)
        self.assertEqual(path.ineffective_turns, 1)
        deliver(path, scene(1, 0), 2.6)
        # A real camera rotation changes both side-wall crops: not a stall.
        seen = observe(path, scene(2, 1), 3.2)
        self.assertFalse(seen.action)
        self.assertEqual(path.ineffective_turns, 0)
        self.assertFalse(path.background_stalled)
        seen = observe(path, scene(2, 1), 4.0)
        self.assertEqual(seen.action, "turn_right")
        self.assertEqual(path.missing_turns, 3)

    def test_late_camera_pan_or_capture_gap_breaks_pair(self):
        for wall, elapsed in ((2, 2.6), (0, 6.6)):
            path = Approach()
            observe(path, scene(), 0.)
            deliver(path, scene(), 1.3)
            observe(path, scene(1, 0), 1.9)
            self.assertEqual(path.ineffective_turns, 1)
            self.assertFalse(observe(path, scene(2, wall), elapsed).action)
            self.assertFalse(path.background_stalled)
            self.assertEqual(path.ineffective_turns, 0)

    def test_target_reappearing_clears_stall_and_never_requests_reset(self):
        path = Approach()
        self.assertFalse(observe(path, scene(0, 0), 0.).action)
        deliver(path, scene(0, 0), 1.3)
        self.assertFalse(observe(path, scene(1, 0), 1.9).action)
        deliver(path, scene(1, 0), 2.6)
        self.assertFalse(observe(path, scene(2, 0), 3.2).action)
        self.assertTrue(path.background_stalled)
        with patch("hotel.find_glass", return_value=(600, 320, 80)):
            seen = observe(path, scene(2, 0), 3.4)
        self.assertFalse(seen.action)
        self.assertFalse(path.background_stalled)
        self.assertEqual(path.ineffective_turns, 0)
        self.assertEqual(path.missing_turns, 0)
        self.assertIsNone(path.turn_verify)

    def test_undelivered_turn_does_not_count_as_an_ineffective_attempt(self):
        path = Approach()
        self.assertFalse(observe(path, scene(0, 0), 0.).action)
        seen = observe(path, scene(0, 0), 1.3)
        self.assertEqual(seen.action, "turn_right")
        self.assertIsNotNone(path.search_view)
        # No record(): the gesture was refused/unsent and must not be verified.
        self.assertIsNone(path.turn_verify)
        again = observe(path, scene(1, 0), 1.9)
        self.assertEqual(again.action, "turn_right")
        self.assertEqual(path.ineffective_turns, 0)
        self.assertFalse(path.background_stalled)
        self.assertIsNone(path.turn_verify)
        # The next delivered still turn is only the first confirmed failure.
        path.record(again.action, 1.95, background=True)
        self.assertFalse(observe(path, scene(2, 0), 2.5).action)
        self.assertEqual(path.ineffective_turns, 1)
        self.assertFalse(path.background_stalled)

    def test_blank_frame_and_interrupt_never_fabricate_a_stall(self):
        path = Approach()
        self.assertFalse(observe(path, scene(0, 0), 0.).action)
        deliver(path, scene(0, 0), 1.3)
        blank = np.zeros((720, 1280), np.uint8)
        seen = observe(path, blank, 1.9)
        self.assertFalse(seen.action)
        self.assertEqual(path.ineffective_turns, 0)
        self.assertFalse(path.background_stalled)
        deliver(path, scene(1, 0), 2.6)
        self.assertFalse(observe(path, scene(2, 0), 3.2).action)
        path.interrupt()
        self.assertEqual(path.ineffective_turns, 0)
        self.assertFalse(path.background_stalled)
        self.assertIsNone(path.turn_verify)
        self.assertIsNone(path.search_view)

    def test_foreground_search_keeps_all_six_turns_budget(self):
        path = Approach()
        self.assertFalse(observe(path, scene(0, 0), 0., background=False).action)
        now = 1.3
        for expected in range(1, APPROACH_TURNS + 1):
            seen = observe(path, scene(expected, 0), now, background=False)
            self.assertEqual(seen.action, "turn_right")
            path.record(seen.action, now + .05, background=False)
            self.assertEqual(path.missing_turns, expected)
            self.assertFalse(path.background_stalled)
            now += 1.4
        seen = observe(path, scene(9, 0), now + 1.2, background=False)
        self.assertFalse(seen.action)
        self.assertFalse(path.background_stalled)


class HotelBackgroundCallSite(TestCase):
    def make_hotel(self, background):
        h = Hotel()
        h.session_seen = True
        h.foreground = not background
        h.route.background = background
        h.route.observe = Mock(return_value=None)
        h.route.record = Mock(return_value=False)
        h.route.interrupt = Mock()
        h.chest.observe = Mock(return_value=None)
        h.phone.observe = Mock(return_value=None)
        h.recovery.watch = Mock(return_value=None)
        h.timer.reset = Mock()
        h.timer.protects = Mock(return_value=False)
        return h

    def patches(self):
        return (patch("hotel.room", return_value=""),
                patch("hotel.room_objective", return_value="approach"),
                patch("hotel.timed_battle", return_value=""),
                patch("hotel.score", return_value=.9),
                patch("hotel.find_glass", return_value=None),
                patch("hotel.floor_number", return_value=(7, 12)),
                patch("daily_vision.has", return_value=False),
                patch("daily_vision.prompt", return_value=False))

    def test_background_two_still_turns_use_existing_glass_reset(self):
        h = self.make_hotel(True)
        reader = Mock()
        reader.words.return_value = []
        cfg = {"hotel": True, "hotel_start": True, "hotel_route": True,
               "hotel_mode": "full"}
        turns = []
        final = None
        now = 10.0
        ps = self.patches()
        [p.start() for p in ps]
        self.addCleanup(lambda: [p.stop() for p in reversed(ps)])
        for i in range(40):
            img = cv2.cvtColor(scene(i, 0), cv2.COLOR_GRAY2BGR)
            seen = h.observe(img, None, reader, cfg, now)
            if seen.action == "turn_right":
                turns.append(now)
                h.record(seen, now + .05)
            elif seen.action == "menu":
                final = seen
                break
            now += .30
        self.assertIsNotNone(final)
        self.assertEqual(len(turns), 2)
        self.assertEqual(final.label, hotel.GLASS_RESET_LABEL)
        self.assertEqual(h.path.missing_turns, 2)
        self.assertTrue(h.path.background_stalled)
        self.assertEqual((h.recovery.floor, h.recovery.total_rooms), (7, 12))
        self.assertEqual(h.recovery.last, ("pause", 7))
        self.assertTrue(h.recovery.unstuck_allowed)
        self.assertTrue(h.recovery.unstuck_permitted)
        # The reset itself is not counted until its menu click is delivered.
        self.assertEqual(h.recovery.resets_by_room, {})

    def test_foreground_call_site_still_keeps_turning_before_six(self):
        h = self.make_hotel(False)
        reader = Mock()
        reader.words.return_value = []
        cfg = {"hotel": True, "hotel_start": True, "hotel_route": True,
               "hotel_mode": "full"}
        turns = 0
        now = 10.0
        ps = self.patches()
        [p.start() for p in ps]
        self.addCleanup(lambda: [p.stop() for p in reversed(ps)])
        for i in range(24):
            img = cv2.cvtColor(scene(i, 0), cv2.COLOR_GRAY2BGR)
            seen = h.observe(img, None, reader, cfg, now)
            if seen.action == "turn_right":
                turns += 1
                h.record(seen, now + .05)
            self.assertNotEqual(seen.action, "menu")
            now += .30
        self.assertGreaterEqual(turns, 3)
        self.assertFalse(h.path.background_stalled)

    def test_battle_and_stage_change_clear_background_tracking(self):
        h = self.make_hotel(True)
        reader = Mock()
        reader.words.return_value = []
        cfg = {"hotel": True, "hotel_start": True, "hotel_route": True,
               "hotel_mode": "full"}
        img = np.zeros((720, 1280, 3), np.uint8)
        h.path.background = True
        h.path.turn_verify = (np.zeros((30, 96), np.uint8), 1.)
        h.path.ineffective_turns = 1
        h.path.background_stalled = True
        h.path.stalled_view = np.ones((30, 96), np.uint8)
        h.last_frame = 19.9
        with patch("hotel.boss_hud", return_value=False), \
             patch("hotel.timed_battle", return_value=""), \
             patch("hotel.score", return_value=0.):
            h.observe(img, ("战斗中", (), ""), reader, cfg, 20.)
        self.assertFalse(h.path.background_stalled)
        self.assertEqual(h.path.ineffective_turns, 0)
        self.assertIsNone(h.path.turn_verify)
        h.path.background = True
        h.path.turn_verify = (np.zeros((30, 96), np.uint8), 2.)
        h.path.ineffective_turns = 1
        h.path.background_stalled = True
        h.path.stalled_view = np.ones((30, 96), np.uint8)
        h.last_frame = 20.9
        ps = self.patches()
        [p.start() for p in ps]
        self.addCleanup(lambda: [p.stop() for p in reversed(ps)])
        with patch("hotel.room_objective", return_value="start"):
            h.observe(img, None, reader, cfg, 21.)
        self.assertFalse(h.path.background_stalled)
        self.assertEqual(h.path.ineffective_turns, 0)
        self.assertIsNone(h.path.turn_verify)


if __name__ == "__main__":
    main()
