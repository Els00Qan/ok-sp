"""Slow door OCR requires fresh confirmation of the door or grapple prompt."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from actions import DEFAULTS
from vision import Seen
from worker import HotelNavigation, HOTEL_NAV_REFRESH, StayWords, Worker, same_door_view
from hotel_route import Route
from tests.test_hotel_nav11 import RoomText, swords


class HotelDoorLatency(unittest.TestCase):
    def run_door(self, latency, same_view, action='turn_left', held=None):
        worker = Worker()
        worker.configure(dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True,
                              hotel_claim=False, hotel_grapple=True,
                              assume_combat=True, background=True), True)
        checks = []

        def observe(hotel, *args):
            hotel.stage = 'doors'
            hotel.route.floor = 9
            if action == 'F':
                hotel.route.pending = 'grapple'
                hotel.route.door_hint = ('supply', 469, 300)
            checks.append(latency)
            clock.return_value += latency
            return Seen('希尔伯特旅馆 · 对准普通战斗门', action, (938, 600))

        with (patch('worker.Capture') as cam, patch('worker.Vision'),
              patch('worker.w') as win, patch('worker.is_game', return_value=True),
              patch('worker.locate', return_value=1),
              patch('worker.read_only', return_value=False),
              patch('worker.CLOCK', return_value=1.) as clock,
              patch('worker.Guard.observe', return_value=None),
              patch('worker.Hotel.observe', observe), patch('worker.Hotel.record'),
              patch('worker.same_door_view', return_value=same_view) as same,
              patch('worker.same_grapple_view', return_value=same_view) as hook,
              patch('worker.down', side_effect=lambda key: key == held),
              patch('worker.perform') as front,
              patch('worker.background_input', return_value=True) as back,
              patch.object(worker.exit, 'wait',
                           side_effect=lambda _: back.called or len(checks) >= 2)):
            win.GetForegroundWindow.return_value = 2
            win.IsWindow.return_value = True
            win.IsIconic.return_value = False
            cam.return_value.grab.return_value = np.zeros((720, 1280, 3), np.uint8)
            worker.loop()
        return worker, front, back, hook if action == 'F' else same

    def test_early_refresh_and_reported_delays_use_the_new_frame(self):
        for delay in (.149, .151, .578, .969, .985, 1.031, 1.156):
            with self.subTest(delay=delay):
                worker, front, back, same = self.run_door(delay, True)
                front.assert_not_called()
                back.assert_called_once()
                self.assertEqual(same.called, delay > .15)
                row, = [r for r in worker.journal.snapshot() if r['kind'] == 'input']
                self.assertEqual(row['recognition_ms'], round(delay * 1000))
                self.assertEqual(row['ready_age_ms'], 149 if delay < .15 else 0)
                if delay > .15:
                    _, front, back, _ = self.run_door(delay, False)
                    front.assert_not_called()
                    back.assert_not_called()

    def test_renewal_reuses_only_identical_crops_within_one_click(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        reader = Mock()
        reader.words.side_effect = [[('续订客房', 960, 640)], [('登记入住', 960, 640)], [], []]
        once = StayWords(reader)
        rect = (705, 590, 1275, 702, .90, 1.5)
        first = once.words(image, *rect)
        image[5, 10] = 255
        self.assertEqual(once.words(image, *rect), first)
        reader.words.assert_called_once()
        image[630, 950] = 255
        self.assertEqual(once.words(image, *rect)[0][0], '登记入住')
        self.assertFalse(once.words(image, *rect[:-1], 2.))
        self.assertFalse(StayWords(reader).words(image, *rect))
        self.assertEqual(reader.words.call_count, 4)

    def test_slow_revalidation_itself_needs_a_recent_unchanged_frame(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        latest = image.copy()
        for changed in (False, True):
            with self.subTest(changed=changed):
                if changed:
                    latest[620:658, 925:1000] = 255
                grab = Mock(side_effect=[image, latest])
                with patch('worker.CLOCK', side_effect=[1., 1.16, 1.17]):
                    actual = HotelNavigation.recheck(grab, lambda _: True, 2., refresh_at=HOTEL_NAV_REFRESH)
                self.assertEqual(actual, (None, 'target_changed') if changed else (1.17, ''))
                self.assertEqual(grab.call_count, 2)

    def test_never_resume_a_queued_door_walk_over_loading_a_lobby_or_a_timed_fight(self):
        route = Route()
        route.floor, route.total = route.confirmed_room = (1, 12)
        route.door_hint = ('normal', 610, 221)
        route.pending = 'normal'
        route.last = ('normal', 'walk', (610, 221))
        previous = np.repeat(swords([610])[:, :, None], 3, axis=2)
        reader = RoomText()
        with patch('worker.room', return_value='doors') as stage, patch('hotel.timed_battle', return_value='') as timer:
            self.assertTrue(same_door_view(previous, previous, reader, route))
            for battle in ('normal', 'boss'):
                timer.return_value = battle
                self.assertFalse(same_door_view(previous, previous, reader, route))
            timer.return_value = ''
            for kind, brightness in (('', 0), ('', 255), ('lobby', 238), ('approach', 18)):
                with self.subTest(kind=kind, brightness=brightness):
                    stage.return_value = kind
                    self.assertFalse(same_door_view(previous, np.full_like(previous, brightness), reader, route))

    def test_only_the_same_walk_can_survive_a_wall_animation(self):
        v = RoomText()
        route = Route()
        route.floor, route.total = route.confirmed_room = (1, 12)
        route.door_hint = ('normal', 610, 221)
        route.pending = 'normal'
        route.last = ('normal', 'walk', (610, 221))
        def scene(x):
            return np.repeat(swords([x])[:, :, None], 3, axis=2)
        original = scene(610)
        current = scene(610)
        current[96:346, 926:1176] = 70
        with patch('worker.room', return_value='doors') as stage, patch('hotel.timed_battle', return_value=''):
            self.assertFalse(same_door_view(original, current, v))
            self.assertTrue(same_door_view(original, current, v, route))
            self.assertFalse(route.steps or route.door_progress or route.passage)
            v.number = '1/8'
            self.assertFalse(same_door_view(original, current, v, route))
            v.number = '1/12'
            v.blocked.add(610)
            self.assertFalse(same_door_view(original, current, v, route))
            v.blocked.clear()
            moved = scene(660)
            self.assertFalse(same_door_view(original, moved, v, route))
            moved[96:346, 926:1176] = 70
            self.assertFalse(same_door_view(original, moved, v, route))
            stage.return_value = 'cards'
            self.assertFalse(same_door_view(original, current, v, route))
            stage.return_value = 'doors'
            for action in ('turn_right', 'back', 'left'):
                route.last = ('normal', action, (610, 221))
                self.assertFalse(same_door_view(original, current, v, route))
            route.pending = 'cross'
            self.assertFalse(same_door_view(original, current, v, route))

    def test_approach_lane_reappearing_cancels_a_pending_retreat(self):
        route = Route()
        route.pending, route.approach_x = 'retreat', 610
        current = np.repeat(np.roll(swords([610]), -100, axis=0)[:, :, None], 3, axis=2)
        empty = np.zeros_like(current)
        with patch('worker.room', return_value='doors'):
            self.assertTrue(same_door_view(empty, empty, RoomText(), route))
            self.assertFalse(same_door_view(empty, current, RoomText(), route))

    def test_search_can_tolerate_uniform_lighting_with_a_static_hud(self):
        route = Route()
        route.background, route.pending = True, 'search'
        previous = np.full((720, 1280, 3), 44, np.uint8)
        current = previous + 8
        current[:222, :220] = previous[:222, :220]
        with patch('worker.room', return_value='doors'):
            self.assertTrue(same_door_view(previous, current, RoomText(), route))
            current[102:117, 39:70] = 245
            self.assertFalse(same_door_view(previous, current, RoomText(), route))

    def test_diagnostic_delays_need_fresh_same_door_view(self):
        for action, delay in (('turn_left', .828), ('turn_left', .89), ('turn_left', 1.094),
                              ('walk', .812), ('F', .1), ('F', .578), ('walk', 1.922), ('F', 1.922)):
            with self.subTest(action=action, delay=delay, same_view=True):
                worker, front, back, same = self.run_door(delay, True, action)
                self.assertTrue(same.called)
                back.assert_called_once()
                front.assert_not_called()
                self.assertEqual(back.call_args.args[1], action)
            with self.subTest(action=action, delay=delay, same_view=False):
                worker, front, back, same = self.run_door(delay, False, action)
                self.assertTrue(same.called)
                front.assert_not_called()
                back.assert_not_called()
                self.assertFalse([r for r in worker.journal.snapshot()
                                  if r['kind'] == 'input'])

    def test_grapple_defers_to_manual_input_even_after_matching(self):
        for key in (1, ord('F')):
            with self.subTest(key=key):
                _, front, back, hook = self.run_door(.578, True, 'F', held=key)
                self.assertTrue(hook.called)
                front.assert_not_called()
                back.assert_not_called()

    def test_clearly_stale_door_move_is_never_sent(self):
        for action in ('turn_left', 'walk', 'F'):
            for delay in (2., 3.):
                with self.subTest(action=action, delay=delay):
                    worker, front, back, same = self.run_door(delay, True, action)
                    same.assert_not_called()
                    front.assert_not_called()
                    back.assert_not_called()
                    self.assertFalse([r for r in worker.journal.snapshot()
                                      if r['kind'] == 'input'])


if __name__ == '__main__':
    unittest.main()
