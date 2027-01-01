"""Offline hotel sweep tracker, target memory and bounded recovery checks."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_route import Route, TargetMemory, TARGET_RECOVERY_LIMIT
from hotel_sweep import SweepTracker, track_frames


def panorama(width=3840, height=270, seed=7):
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 256, (max(8, height // 3), max(20, width // 3)),
                         dtype=np.uint8)
    return cv2.resize(small, (width, height), interpolation=cv2.INTER_LINEAR)


def occluded(frame):
    frame = frame.copy()
    height, width = frame.shape[:2]
    # Fixed screen-space gray obstruction in the upper-left corner.
    frame[:max(8, height // 3), :max(20, width // 4)] = 128
    return frame


def crop_sequence(steps, return_after, *, width=960, frames=None):
    """Crop an ordered panorama window; returns to start exactly after N steps."""
    pano = panorama()
    step = pano.shape[1] // return_after
    count = steps if frames is None else frames
    result = []
    for k in range(count):
        start = (k * step) % pano.shape[1]
        frame = pano[:, start:start + width]
        if frame.shape[1] < width:
            frame = np.roll(pano, -start, axis=1)[:, :width]
        result.append(occluded(frame))
    return result


class SweepTrackerTests(unittest.TestCase):
    def test_still_views_must_be_consecutive(self):
        frame = panorama(width=960)
        for gap in (None, panorama(width=960, seed=19)):
            with self.subTest(invalid=gap is None):
                tracker = SweepTracker()
                for _ in range(3):
                    previous = tracker.observe(frame)
                self.assertTrue(previous.unturned)
                self.assertEqual(previous.still_steps, 2)
                broken = tracker.observe(gap)
                self.assertEqual(broken.still_steps, 0)
                self.assertFalse(broken.unturned)
                self.assertLessEqual(tracker.observe(frame).still_steps, 1)


    def test_external_shaped_sample_returns_without_hardcoded_step(self):
        for return_after in (16, 32):
            with self.subTest(return_after=return_after):
                frames = crop_sequence(return_after + 4, return_after)
                tracker = SweepTracker()
                for frame in frames:
                    result = tracker.observe(frame)
                self.assertTrue(result.complete, tracker.snapshot())
                self.assertEqual(result.state, 'complete')
                self.assertEqual(result.direction, 'right')
                self.assertEqual(result.return_step, return_after)
                self.assertFalse(result.oscillating)
                self.assertFalse(result.unturned)
                self.assertGreater(result.score, .7)
                self.assertGreater(result.net, .55)

    def test_no_turn_back_forth_and_ordered_return_are_distinct(self):
        pano = panorama()
        step = pano.shape[1] // 32
        def frame(k):
            start = (k * step) % pano.shape[1]
            return occluded(np.roll(pano, -start, axis=1)[:, :960])
        still = frame(0)
        result = track_frames([still] * 5)
        self.assertTrue(result['unturned'])
        self.assertFalse(result['complete'])
        self.assertFalse(result['oscillating'])
        self.assertEqual(result['state'], 'unturned')
        # Right for four views, then the same views in reverse: a sway.
        result = track_frames([frame(k) for k in (0, 1, 2, 3, 2, 1, 0)])
        self.assertTrue(result['oscillating'])
        self.assertFalse(result['complete'])
        self.assertFalse(result['unturned'])
        self.assertEqual(result['state'], 'oscillating')
        # A single cut back to the start view after leaving is not ordered.
        tracker = SweepTracker()
        for k in range(0, 20):
            tracker.observe(frame(k))
        cut = tracker.observe(frame(0))
        self.assertFalse(cut.complete)
        self.assertNotEqual(cut.state, 'complete')

    def test_right_turns_need_a_real_ordered_return(self):
        frames = crop_sequence(12, 10)
        tracker = SweepTracker()
        seen_complete = None
        for index, frame in enumerate(frames):
            result = tracker.observe(frame)
            if result.complete and seen_complete is None:
                seen_complete = index
        self.assertEqual(seen_complete, 10)
        self.assertEqual(tracker.return_step, 10)
        self.assertEqual(tracker.state, 'complete')
        self.assertTrue(tracker.complete)


class WordReader:
    def __init__(self, number='2/12', near=()):
        self.number = number
        self.near = list(near)

    def words(self, img, left, top, right, bottom, *args, **kwargs):
        if left == 19 and top == 95:
            return [(self.number, 55, 110)] if self.number else []
        if left <= 750 and right >= 640 and top <= 411 and bottom >= 340:
            return list(self.near)
        if left <= 744 < right and top <= 376 < bottom:
            return list(self.near)
        return []


def texture(seed=21):
    rng = np.random.default_rng(seed)
    return cv2.resize(rng.integers(15, 200, (180, 320), dtype=np.uint8),
                      (1280, 720), interpolation=cv2.INTER_LINEAR)


def observe(route, g, now, reader):
    image = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    return route.observe(image, g, 'doors', now, reader)


class RouteMemoryTests(unittest.TestCase):
    def setUp(self):
        self.route = Route()
        self.route.background = True
        self.route.window = 61
        self.route.client_size = (1920, 1200)
        self.reader = WordReader('2/12')
        self.marker = self.enterContext(
            patch('hotel_route.doorway', return_value=('normal', 480, 220)))
        self.enterContext(patch('hotel_route.threshold_center', return_value=None))
        self.enterContext(patch('hotel_route.supply_opening', return_value=None))
        self.enterContext(patch('hotel_route.supply_door', return_value=None))
        self.g = texture()

    def reliable_target(self):
        self.assertFalse(observe(self.route, self.g, .1, self.reader).action)
        step = observe(self.route, self.g, .3, self.reader)
        self.assertEqual(step.action, 'turn_left')
        self.assertTrue(self.route.record(step.action, .32))
        self.assertEqual(self.route.target_memory.kind, 'normal')
        self.assertGreaterEqual(self.route.target_memory.reliable, 2)
        self.assertEqual(self.route.target_memory.room, (2, 12))

    def test_memory_and_tried_side_survive_renewal_then_reset(self):
        self.reliable_target()
        self.route.propose('bypass', '绕障', (640, 360), 'right')
        self.route.propose('bypass', '绕障', (640, 360), 'right')
        self.assertTrue(self.route.record('right', .5))
        memory = self.route.target_memory
        self.assertIn('right', memory.sides)
        self.assertEqual(memory.failures, ((1, 1),))
        self.route.confirmed_room = (2, 12)
        self.route.marker_room = (2, 12)
        renewed = self.route.renewed()
        self.assertIsNotNone(renewed.target_memory)
        self.assertEqual(renewed.target_memory.kind, 'normal')
        self.assertIn('right', renewed.target_memory.sides)
        renewed.floor, renewed.total = 2, 12
        renewed.reset_door()
        self.assertIsNone(renewed.target_memory)
        self.assertFalse(renewed.sweep_complete)

    def test_loss_recovers_bounded_without_reversing_or_interacting(self):
        self.reliable_target()
        self.marker.return_value = None
        self.assertFalse(observe(self.route, self.g, 1.0, self.reader).action)
        self.assertFalse(observe(self.route, self.g, 1.2, self.reader).action)
        actions = []
        now = 2.5
        for _ in range(TARGET_RECOVERY_LIMIT * 3):
            first = observe(self.route, self.g, now, self.reader)
            second = observe(self.route, self.g, now + .2, self.reader)
            seen = second if second.action else first
            if seen.action:
                actions.append(seen.action)
                self.assertTrue(self.route.record(seen.action, now + .22))
            now += .35
            if self.route.target_memory.exhausted:
                break
        self.assertTrue(self.route.target_memory.exhausted)
        self.assertNotIn('F', actions)
        self.assertNotIn('turn_right', actions)
        self.assertLessEqual(self.route.target_memory.recoveries,
                              TARGET_RECOVERY_LIMIT)
        final = observe(self.route, self.g, now + .3, self.reader)
        self.assertTrue('恢复已达上限' in final.label or
                        '恢复已达上限' in self.route.recovery_reason)
        self.assertFalse(final.action)

    def test_wrong_door_and_healing_shop_never_activate(self):
        self.reliable_target()
        self.reader.near = [('恢复生命值', 744, 376)]
        self.route.grapple_enabled = True
        self.route.grapple_floors = set()
        clock = 1.0
        for kind, x, y in (('supply', 480, 220), ('event', 700, 250),
                           ('hard', 480, 220)):
            self.marker.return_value = (kind, x, y)
            for _ in range(5):
                seen = observe(self.route, self.g, clock, self.reader)
                clock += .25
                self.assertNotIn(seen.action, ('F', 'walk', 'click'))
                self.assertNotIn('开启', seen.label)
        self.assertEqual(self.route.target_memory.kind, 'normal')
        self.assertFalse(self.route.inside_shop)

    def test_same_side_event_is_not_the_right_hand_uncover_cue(self):
        self.reliable_target()
        self.marker.return_value = ('event', 480, 220)
        for now in (1.,1.2):
            self.assertFalse(observe(self.route, self.g, now, self.reader).action)
        self.assertEqual(self.route.target_memory.kind,'normal')

    def test_existing_double_door_uncover_cue_still_works(self):
        self.reliable_target()
        # The old sidestep cue for an avatar hiding the battle door stays in
        # charge instead of being duplicated by the new memory recovery.
        self.marker.return_value = ('event', 742, 220)
        self.assertFalse(observe(self.route, self.g, 1.0, self.reader).action)
        step = observe(self.route, self.g, 1.2, self.reader)
        self.assertEqual(step.action, 'left')
        self.assertEqual(self.route.pending, 'uncover')
        self.assertNotEqual(self.route.target_memory.kind, 'event')

    def test_near_door_loss_uses_bounded_back_recovery(self):
        self.route.floor, self.route.total = 2, 12
        self.route.target_memory = TargetMemory(
            (2, 12), 'normal', 480, 100, door_id=1, reliable=2,
            near=True, approaching=True, approach_x=480, at=.1)
        first = self.route.memory_recover(None, self.g, .5, self.reader)
        second = self.route.memory_recover(None, self.g, .7, self.reader)
        self.assertIsNotNone(first)
        self.assertEqual(second.action, 'back')
        self.assertEqual(self.route.pending, 'recover_target')
        self.assertTrue(self.route.record('back', .72))
        self.assertEqual(self.route.target_memory.recoveries, 1)
        self.assertEqual(self.route.target_memory.backs, 1)
        self.assertNotEqual(self.route.target_memory.last_recovery, 'F')


class RouteSweepTests(unittest.TestCase):
    def scan(self, background, frames, marker=None, count=15):
        route = Route()
        route.background = background
        route.window = 62
        route.client_size = (1920, 1200)
        reader = WordReader('3/12')
        with (patch('hotel_route.doorway', return_value=marker),
              patch('hotel_route.threshold_center', return_value=None),
              patch('hotel_route.supply_opening', return_value=None)):
            for i in range(count):
                # A new view is delivered only when a turn was actually sent.
                g = frames[route.searches % len(frames)]
                seen = observe(route, g, .43 * i, reader)
                if seen.action:
                    self.assertEqual(seen.action, 'turn_right')
                    route.record(seen.action, .43 * i + .02)
        return route, seen

    def test_delayed_render_cannot_lose_every_second_turn(self):
        wall = texture(22)
        reader = WordReader('3/12')
        for background in (True, False):
            route = Route()
            route.background = background
            route.window, route.client_size = 62, (1920, 1200)
            with (patch('hotel_route.doorway', return_value=None),
                  patch('hotel_route.threshold_center', return_value=None),
                  patch('hotel_route.supply_opening', return_value=None)):
                for i in range(12):
                    frame = np.roll(wall, -160 * i, axis=1)
                    # The additional early buffer still shows the previous wall.
                    for t in (.65 * i, .65 * i + .17):
                        seen = observe(route, frame, t, reader)
                        if seen.action:
                            self.assertEqual(seen.action, 'turn_right')
                            route.record(seen.action, t + .02)
                self.assertTrue(route.sweep_complete)
                self.assertEqual(route.searches, 8)
                self.assertFalse(route.reframes or route.pending)

    def test_one_frame_crest_does_not_restart_the_sweep(self):
        reader = WordReader('3/12')
        for background in (True, False):
            route = Route()
            route.background = background
            route.window, route.client_size = 62, (1920, 1200)
            wall = texture(22)
            with (patch('hotel_route.doorway', return_value=None) as marker,
                  patch('hotel_route.threshold_center', return_value=None),
                  patch('hotel_route.supply_opening', return_value=None)):
                for i in range(15):
                    marker.return_value = ('normal', 614, 213) if i == 4 else None
                    g = np.roll(wall, -160 * route.searches, axis=1)
                    seen = observe(route, g, .43 * i, reader)
                    if seen.action:
                        self.assertEqual(seen.action, 'turn_right')
                        route.record(seen.action, .43 * i + .02)
                self.assertTrue(route.sweep_complete)
                self.assertEqual(route.searches, 8)
                marker.return_value = ('normal', 614, 213)
                self.assertFalse(observe(route, g, 6.6, reader).action)
                self.assertEqual(observe(route, g, 6.9, reader).action, 'walk')
                route.record('walk', 6.95)
                self.assertFalse(route.sweep_complete)

    def test_rejected_event_cannot_hide_a_completed_sweep(self):
        wall = texture(22)
        frames = [np.roll(wall, -i * 160, axis=1) for i in range(8)]
        for background in (True, False):
            with self.subTest(background=background):
                route, seen = self.scan(background, frames, ('event', 600, 255))
                self.assertTrue(route.sweep_complete)
                self.assertEqual(route.searches, 8)
                self.assertIn('完整扫视', seen.label)
                self.assertFalse(route.pending or route.door_progress)

    def test_foreground_unresponsive_camera_stops_yaw_without_blind_walk(self):
        for light in (0, 8):
            with self.subTest(light=light):
                wall = texture()
                route, seen = self.scan(False, [wall, cv2.add(wall, light)])
                self.assertEqual(route.searches, 2)
                self.assertIn('镜头', seen.label)
                self.assertFalse(route.sweep_complete or route.pending)

    def test_repeated_views_without_optical_overlap_block_turns_until_a_real_door(self):
        for background in (True, False):
            for length in (2, 5):
                with self.subTest(background=background, length=length):
                    frames = [texture(k) for k in range(length)]
                    route, seen = self.scan(background, frames)
                    self.assertLessEqual(route.searches, 6)
                    self.assertIn('重复', seen.label)
                    self.assertFalse(route.sweep_complete or route.door_progress)
                    with (patch('hotel_route.doorway', return_value=('normal', 610, 221)),
                          patch('hotel_route.threshold_center', return_value=None)):
                        reader = WordReader('3/12')
                        self.assertFalse(observe(route, frames[0], 6.6, reader).action)
                        self.assertEqual(observe(route, frames[0], 6.9, reader).action, 'walk')

    def test_unmatched_new_scenery_and_one_cut_do_not_count_as_a_loop(self):
        frames = [texture(k) for k in range(16)]
        frames[5] = frames[0]
        for background in (True, False):
            route, _ = self.scan(background, frames)
            self.assertGreater(route.searches, 10)
            self.assertFalse(route.recovery_reason or route.sweep_complete)

    def test_search_retracing_the_same_path_stops_both_input_modes(self):
        base=texture(73)
        for background in (True,False):
            route=Route()
            route.background=background
            route.window=62
            route.client_size=(1920,1200)
            reader=WordReader('3/12')
            with (patch('hotel_route.doorway',return_value=None),
                  patch('hotel_route.threshold_center',return_value=None),
                  patch('hotel_route.supply_opening',return_value=None),
                  patch('hotel_route.supply_door',return_value=None)):
                actions=[]
                for k,index in enumerate([0,1,2,3,2,1,0,1,2,0]):
                    g=np.roll(base,-112*index,axis=1)
                    for now in (float(k),k+.2):
                        seen=observe(route,g,now,reader)
                        if seen.action:
                            actions.append((k,seen.action))
                            route.record(seen.action,now+.02)
                self.assertGreaterEqual(len(actions),4)
                self.assertTrue(all(k<6 and command=='turn_right' for k,command in actions))
                self.assertFalse(route.sweep_complete)
                self.assertIn('镜头往返',seen.label)
                route.battle_seen(now+5)
                self.assertIsNone(route.sweep_result)

    def test_real_search_sweep_returns_to_start_and_stops_turning(self):
        route = Route()
        route.background = True
        route.window = 62
        route.client_size = (1920, 1200)
        reader = WordReader('3/12')
        base = texture(22)
        steps = 8
        shift = 1280 // steps
        with (patch('hotel_route.doorway', return_value=None),
              patch('hotel_route.threshold_center', return_value=None),
              patch('hotel_route.supply_opening', return_value=None),
              patch('hotel_route.supply_door', return_value=None)):
            actions = []
            stopped = None
            for k in range(steps + 2):
                g = np.roll(base, (-k * shift), axis=1) if k < steps else base
                now = k * 1.0
                first = observe(route, g, now, reader)
                if first.action:
                    actions.append(first.action)
                    route.record(first.action, now + .02)
                second = observe(route, g, now + .2, reader)
                if second.action:
                    actions.append(second.action)
                    route.record(second.action, now + .22)
                if route.sweep_complete and not second.action:
                    stopped = second
                    break
            self.assertTrue(route.sweep_complete)
            self.assertIsNotNone(route.sweep.return_step)
            self.assertLessEqual(route.sweep.return_step, steps)
            self.assertIsNotNone(stopped)
            self.assertIn('完整扫视', stopped.label)
            self.assertEqual(actions, ['turn_right'] * route.sweep.return_step)
            route.battle_seen(now + 10.)
            self.assertFalse(route.sweep_complete)
            self.assertEqual(route.sweep.steps, 0)


class ExitSweepTests(unittest.TestCase):
    def setUp(self):
        from hotel import Checkout
        from unittest.mock import Mock
        self.reader=Mock()
        self.door=[]
        self.reader.words.side_effect=lambda img,x,*args:self.door if x==0 else []
        self.checkout=Checkout()
        self.checkout.begin('finish',0)
        self.wall=texture()
        for name,value in [('chest_prompt',False),('checkout_portal',[])]:
            p=patch('hotel.'+name,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def frame(self,now,dx=0):
        img=cv2.cvtColor(np.roll(self.wall,dx,axis=1),cv2.COLOR_GRAY2BGR)
        return self.checkout.observe(self.reader,img,'finish',now)

    def test_exit_stops_scanning_after_a_loop_and_rechecks_a_new_marker(self):
        self.checkout.background=True
        for i in range(8):
            self.assertFalse(self.frame(i,160*i).action)
            self.assertEqual(self.frame(i+.3,160*i).action,'turn_left')
            self.checkout.record(i+.3)
        self.assertFalse(self.frame(8.).action)
        self.assertFalse(self.frame(8.3).action)
        self.assertFalse(self.checkout.sent)
        self.door=[('退房离店',524,194)]
        self.assertFalse(self.frame(9.).action)
        self.assertEqual(self.frame(9.3).action,'walk')

    def test_frozen_foreground_exit_does_not_yaw_until_the_step_limit(self):
        for i in range(2):
            self.assertFalse(self.frame(i).action)
            self.assertEqual(self.frame(i+.3).action,'turn_left')
            self.checkout.record(i+.3)
        self.assertFalse(self.frame(2.).action)
        self.assertFalse(self.frame(2.3).action)
        # The exhausted sweep now re-anchors with the game's own position
        # reset instead of halting the whole checkout.
        self.assertEqual(self.frame(18.).action,'menu')
        self.assertEqual(self.checkout.retry_kind,'')
        self.assertFalse(self.checkout.sent)
        self.assertEqual(self.checkout.reset_state,'arm')
        self.checkout.record(18.05)
        self.assertEqual(self.checkout.reset_state,'verify')
        # A failed reset is retried from the pause menu instead of halting
        # the whole checkout with a manual prompt.
        self.assertEqual(self.frame(44.).action,'menu')
        self.assertEqual(self.checkout.retry_kind,'')
        self.assertFalse(self.checkout.halted)
        self.assertEqual(self.checkout.reset_state,'arm')

    def test_missed_reset_countdown_is_treated_as_done_instead_of_stopping(self):
        self.checkout.reset_state='wait'
        self.checkout.reset_at=0.
        self.checkout.idle_since=0.
        self.checkout.steps=40
        self.checkout.turns=70
        self.checkout.backs=9
        self.checkout.strafes=8
        img=cv2.cvtColor(self.wall,cv2.COLOR_GRAY2BGR)
        seen=self.checkout.observe(self.reader,img,'finish',30.)
        self.assertFalse(seen.action)
        self.assertIn('位置已重置',seen.label)
        self.assertEqual(self.checkout.reset_state,'')
        self.assertEqual(self.checkout.resets,1)
        self.assertFalse(self.checkout.halted)
        self.assertIsNone(self.checkout.idle_since)
        self.assertEqual((self.checkout.steps,self.checkout.turns,
                          self.checkout.backs,self.checkout.strafes),(0,0,0,0))

    def test_frozen_exit_caption_in_foreground_stops_alignment(self):
        self.door=[('退房离店',840,184)]
        for i in range(2):
            self.assertFalse(self.frame(i).action)
            self.assertEqual(self.frame(i+.3).action,'turn_right')
            self.checkout.record(i+.3)
        self.assertFalse(self.frame(2.).action)
        self.assertFalse(self.frame(2.3).action)
        self.assertEqual(self.checkout.retry_kind,'checkout_path')
        self.assertFalse(self.checkout.sent)

    def test_repeated_align_loss_reanchors_instead_of_soft_retry_loop(self):
        from hotel_protocol import CHECKOUT_RESET_LABEL
        self.door=[('退房离店',840,184)]
        self.assertFalse(self.frame(0.).action)
        self.assertEqual(self.frame(.3).action,'turn_right')
        self.checkout.record(.3)
        for at in (1.1,2.2):
            self.door=[]
            self.assertFalse(self.frame(at-.3).action)
            self.door=[('退房离店',840,184)]
            self.assertFalse(self.frame(at).action)
            self.assertEqual(self.frame(at+.3).action,'turn_right')
            self.checkout.record(at+.3)
        self.door=[]
        step=self.frame(3.)
        self.assertEqual(step.action,'menu')
        self.assertEqual(step.label,CHECKOUT_RESET_LABEL)
        self.assertFalse(self.checkout.halted)
        self.assertEqual(self.checkout.align_misses,3)

    def test_reset_waits_for_result_hud_before_resetting_again(self):
        self.checkout.reset_ready(100.)
        img=cv2.cvtColor(self.wall,cv2.COLOR_GRAY2BGR)
        with patch('daily_vision.navigation',return_value=''):
            first=self.checkout.observe(self.reader,img,'',106.)
            second=self.checkout.observe(self.reader,img,'',112.5)
        self.assertIn('等待退房结算或返回大世界',first.label)
        self.assertIn('等待退房结算或返回大世界',second.label)
        self.assertEqual(self.checkout.reset_state,'')
        self.assertEqual(self.checkout.resets,1)

    def test_looped_checkout_stops_at_selection_lobby_without_world_click(self):
        c=self.checkout
        c.phase='return'
        c.until=0.
        c.deadline=100.
        c.continue_at_lobby=True
        c.await_lobby=True
        img=cv2.cvtColor(self.wall,cv2.COLOR_GRAY2BGR)
        with patch('hotel.header',return_value=['希尔伯特旅馆']):
            first=c.observe(self.reader,img,'',1.)
            second=c.observe(self.reader,img,'',1.3)
        self.assertFalse(first.action)
        self.assertIn('核对返回选关界面',first.label)
        self.assertTrue(c.halted)
        self.assertIn('已退房并返回旅馆大厅选关界面',second.label)
        self.assertEqual(second.action,'')

    def test_unlooped_checkout_still_returns_to_world(self):
        c=self.checkout
        c.phase='return'
        c.until=0.
        c.deadline=100.
        c.continue_at_lobby=False
        c.await_lobby=True
        c.last=('hall',(1236,41))
        c.sent=set()
        img=cv2.cvtColor(self.wall,cv2.COLOR_GRAY2BGR)
        with patch('hotel.header',return_value=['希尔伯特旅馆']):
            seen=c.observe(self.reader,img,'',1.)
        self.assertEqual(seen.action,'click')
        self.assertFalse(c.halted)
        self.assertIn('返回大世界',seen.label)

    def test_tier_click_arms_the_lobby_handoff(self):
        from hotel import Checkout
        c=Checkout()
        c.phase='return'
        c.last=('tier',(1236,41))
        c.record(1.)
        self.assertTrue(c.await_lobby)
        self.assertEqual(c.phase,'return')

    def test_background_looped_checkout_also_stops_at_selection_lobby(self):
        c=self.checkout
        c.background=True
        c.phase='return'
        c.until=0.
        c.deadline=100.
        c.continue_at_lobby=True
        c.await_lobby=True
        img=cv2.cvtColor(self.wall,cv2.COLOR_GRAY2BGR)
        with patch('hotel.header',return_value=['希尔伯特旅馆']):
            first=c.observe(self.reader,img,'',1.)
            second=c.observe(self.reader,img,'',1.3)
        self.assertFalse(first.action)
        self.assertIn('核对返回选关界面',first.label)
        self.assertTrue(c.halted)
        self.assertIn('已退房并返回旅馆大厅选关界面',second.label)


if __name__ == '__main__':
    unittest.main()
