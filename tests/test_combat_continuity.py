"""Automatic combat may resume on new evidence, never on the interrupted frame."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import actions
import combat
from tests import test_input_lifecycle as pulse_harness
from rotation_trial import CENTERS, same_holder
from tests import test_rotation_trial as trial
from tests.test_character_rotation import OPENERS, battle_as
from tests.test_gravity_route import advance, live_hud
from tests.test_rotation_feedback import FRAME


class DefenseContinuity(TestCase):
    @staticmethod
    def control(state, director, now, move='', visible=''):
        state['clock'] = now
        guard = SimpleNamespace(in_combat=True, pending=None, prompt='',
                                visible_ray=visible, details={})
        return director.control(FRAME, now, None, Mock(), state['dispatch'], 0,
                                {'guard': True, 'dodge': True}, lambda: True,
                                FRAME.shape, guard, move)

    def test_short_skill_after_defense_for_every_role(self):
        for rid, order in OPENERS.items():
            for move in ('guard', 'dodge'):
                with self.subTest(role=rid, move=move), battle_as(rid) as (s, dr, _, actions):
                    advance(s, dr, .5, .6)
                    self.assertFalse(self.control(s, dr, .61, move))
                    for stamp in (.66, .71):
                        self.control(s, dr, stamp)
                        self.assertEqual(actions, [])
                    self.control(s, dr, .76)
                    self.assertEqual(actions, ['trial_'+order[0]])

    def test_warning_still_visible_and_second_flash_win_over_first_skill(self):
        with battle_as('1013') as (s, dr, _, actions):
            advance(s, dr, .5, .6)
            self.control(s, dr, .61, 'guard')
            for stamp in (.76, .82, .92):
                self.control(s, dr, stamp, visible='guard')
            self.control(s, dr, .98, 'dodge')
            for stamp in (1.04, 1.09):
                self.control(s, dr, stamp)
            self.assertEqual(actions, [])
            self.control(s, dr, 1.14)
            self.assertEqual(actions, ['trial_E'])

    def test_confirm_role_and_bright_icon_on_the_same_two_frames(self):
        for first in (True, False):
            with self.subTest(first=first), battle_as('1013', ready='E') as (s, dr, _, actions):
                advance(s, dr, .5, .6)
                dr.interrupt(.62, lost=True)
                s['lit']['E'] = first
                advance(s, dr, .71)
                self.assertEqual(actions, [])
                s['lit']['E'] = True
                advance(s, dr, .85)
                self.assertEqual(actions, ['trial_E'] if first else [])
                advance(s, dr, .95)
                self.assertEqual(actions, ['trial_E'])

    def test_keep_only_unsent_short_attack_inside_same_visit(self):
        for reason in ({'defense': 'guard'}, {'defense': 'dodge'}, {'lost': True}):
            with self.subTest(reason=reason), battle_as('1013') as (s, dr, _, actions):
                advance(s, dr, .5, .6, .7, .8)
                self.assertEqual(actions, ['trial_E'])
                s['lit']['E'] = False
                dr.interrupt(.81, **reason)
                advance(s, dr, .90, .95, 1.06, 1.2)
                self.assertEqual(actions, ['trial_E'])
                advance(s, dr, 1.25)
                self.assertEqual(actions, ['trial_E', 'attack'])
                dr.interrupt(1.26, **reason)
                advance(s, dr, 1.31, 1.41, 1.46, 1.51)
                self.assertEqual(actions.count('attack'), 1)

    def test_one_read_before_a_scan_gap_does_not_authorize_a_follow_up(self):
        with battle_as('1013') as (s, dr, _, actions):
            advance(s, dr, .5, .6, .7, .8)
            dr.interrupt(.81, defense='dodge')
            advance(s, dr, .85, 1.24)
            self.assertEqual(actions, ['trial_E'])
            advance(s, dr, 1.32)
            self.assertEqual(actions, ['trial_E', 'attack'])

    def test_no_extension_past_expiration_and_no_replay_after_manual_takeover(self):
        for manual in (True, False):
            with self.subTest(manual=manual), battle_as('1013') as (s, dr, _, actions):
                advance(s, dr, .5, .6, .7, .8)
                s['lit']['E'] = False
                deadline = dr.rotation.cycle.deadline
                if manual:
                    dr.interrupt(.81)
                    dr.interrupt(.83, lost=True)
                    dr.interrupt(.84, defense='guard')
                    self.assertGreaterEqual(dr.rotation.resume, 1.16)
                else:
                    dr.interrupt(deadline-.05, defense='dodge')
                self.assertEqual(dr.rotation.cycle.remaining, 0)
                advance(s, dr, deadline+.15, deadline+.22, deadline+.29)
                self.assertNotIn('attack', actions)

    def test_no_handoff_of_a_tap_to_a_different_character(self):
        with battle_as('1013') as (s, dr, _, actions):
            advance(s, dr, .5, .6, .7, .8)
            dr.interrupt(.81, defense='guard')
            s['slot'] = 2
            advance(s, dr, 1.24, 1.31, 1.38, 1.45)
            self.assertEqual(dr.rotation.slot, 2)
            self.assertNotIn('attack', actions)

    def test_movement_before_first_press_can_replan_but_never_repeat_the_opener(self):
        with live_hud() as (s, dr, _, actions):
            advance(s, dr, .5, .6)
            with patch('rotation_driver.down', return_value=True):
                advance(s, dr, .7)
            dr.interrupt(.75)
            advance(s, dr, .8, 1.)
            self.assertEqual(actions, [])
            advance(s, dr, 1.11, 1.18)
            self.assertEqual(actions, ['trial_2'])
            dr.interrupt(1.2)
            self.assertIsNone(dr.rotation.gravity)
            self.assertIsNone(dr.switch_op)

    def test_switch_receipt_survives_a_flash_but_needs_two_new_portraits(self):
        for reason in ({'defense': 'guard'}, {'lost': True}):
            with self.subTest(reason=reason), live_hud() as (s, dr, journal, actions):
                advance(s, dr, .5, .6, .7)
                op = dr.switch_op
                self.assertIsNotNone(op)
                s['slot'] = 2
                advance(s, dr, .75)
                dr.interrupt(.8, **reason)
                advance(s, dr, .96)
                self.assertIs(dr.switch_op, op)
                advance(s, dr, 1.03)
                self.assertIsNone(dr.switch_op)
                self.assertEqual(actions, ['trial_2'])
                ids = [row['op_id'] for row in journal.snapshot()
                       if row['kind'] == 'rotation' and 'op_id' in row]
                self.assertEqual(len(ids), 2)
                self.assertEqual(ids[0], ids[1])


class LostHUD(TestCase):
    def test_brief_recheck_never_extends_itself(self):
        priority = combat.PriorityFrame(lambda: 0.)
        self.assertFalse(priority.reacquiring(0.))
        priority.track(1., True)
        self.assertFalse(priority.reacquiring(.99))
        self.assertFalse(priority.track(1.55, False))
        self.assertTrue(priority.reacquiring(1.55))
        self.assertFalse(priority.reacquiring(1.66))

    def test_bright_scene_needs_independent_timer_actor_and_skill(self):
        values = (.80, .83, .40, .43, .50, .89)
        with patch('combat.hud_scores', return_value=values) as scores, \
                patch('hotel.score', return_value=.9) as timer, \
                patch('rotation_trial.active_slot', return_value=3) as slot, \
                patch('rotation_trial.read_portrait', return_value='1013') as portrait, \
                patch('rotation_trial.skill_signal', return_value=True) as skill:
            self.assertTrue(combat.active(FRAME))
            for anchor, missing in ((timer, .4), (slot, None), (portrait, None),
                                    (skill, False), (skill, None)):
                prior = anchor.return_value
                anchor.return_value = missing
                self.assertFalse(combat.active(FRAME))
                anchor.return_value = prior
            for index in (0, 1, 4, 5):
                scores.return_value = values[:index]+(.25,)+values[index+1:]
                self.assertFalse(combat.active(FRAME))

    def test_stable_holder_needs_rim_other_badges_full_party_and_its_skill(self):
        team = ('1001', '1509', '1013', '1505')
        for slot in range(1, 5):
            image = trial.RotationTests.bright_ground(slot)
            with self.subTest(slot=slot), patch('rotation_trial.read_team', return_value=team) as read, \
                    patch('rotation_trial.skill_signal', return_value=True) as lit:
                self.assertTrue(same_holder(image, slot, team))
                self.assertEqual(lit.call_args.args[1], team[slot-1])
                self.assertFalse(same_holder(image, slot % 4 + 1, team))
                for value in (None, False):
                    lit.return_value = value
                    self.assertFalse(same_holder(image, slot, team))
                lit.return_value = True
                for actual in (None, team[::-1], team[:3]):
                    read.return_value = actual
                    self.assertFalse(same_holder(image, slot, team))
                read.return_value = team
                blank = image.copy()
                x, y = CENTERS[slot % 4]
                blank[y+9:y+24, x-16:x+1] = 155
                self.assertFalse(same_holder(blank, slot, team))
                x, y = CENTERS[slot-1]
                image[y-28:y+28, x-28:x+28] = 155
                self.assertFalse(same_holder(image, slot, team))

    def test_never_infer_a_switch_from_the_last_holder(self):
        with live_hud() as (s, dr, _, actions):
            advance(s, dr, .5, .6, .7)
            self.assertEqual(actions, ['trial_2'])
            s['slot'] = None
            with patch('rotation_driver.same_holder', return_value=True) as recover:
                advance(s, dr, .78, .85)
                recover.assert_not_called()
                self.assertEqual(actions, ['trial_2'])
                self.assertEqual(dr.rotation.slot, 1)
                self.assertEqual(dr.rotation.target, 2)

class ReturnTiming(TestCase):
    @staticmethod
    def rows():
        return [
            dict(seq=12, time=4., kind='input', move='guard', result='sent', pressed=True),
            dict(seq=13, time=4.3, kind='input', move='dodge', result='sent', pressed=True),
            dict(seq=14, time=4.5, kind='rotation', automatic=True, slot=1,
                 key='<redacted>', target_slot=2, sent=True),
            dict(seq=15, time=4.8, kind='rotation', automatic=True, slot=2, reason='切人已确认'),
            dict(seq=16, time=4.95, kind='rotation', automatic=True, slot=2,
                 key='<redacted>', skill='E', sent=True),
            dict(seq=17, time=5.3, kind='rotation_tap', slot=2, sent=True),
        ]

    def test_delivery_to_first_attack_searches_redacted_archives_and_marks_switches(self):
        import i18n
        from combat_review import review_timeline, filter_records, _display_record
        rows = self.rows()
        timeline = review_timeline(reversed(rows))
        self.assertFalse(any('_after_defense' in r for r in rows))
        matches = filter_records(timeline, text='防御后首招 闪避')
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['_after_defense'], ('dodge', 'E', 650, True))
        self.addCleanup(i18n.set_language, i18n.get_language())
        i18n.set_language('en_US')
        self.assertIn('650 ms', _display_record(matches[0]))
        self.assertEqual(len(filter_records(timeline, text='First attack after defense', localized=True)), 1)

    def test_focus_gap_wrong_mode_or_uncertain_input_cuts_timing(self):
        from combat_review import review_timeline
        for index, changes in ((1, {'pressed': False}), (1, {'result': 'unknown'}),
                               (2, {'seq': 1}), (2, {'kind': 'combat_focus'}),
                               (2, {'reason': '手动操作，暂停打轴'}),
                               (2, {'automatic': False}), (3, {'kind': 'configure'}),
                               (4, {'sent': False, 'pressed': True}), (4, {'time': 99.})):
            rows = self.rows()
            rows[index].update(changes)
            with self.subTest(index=index, changes=changes):
                self.assertFalse(any('_after_defense' in r for r in review_timeline(rows)))

    def test_a_tap_counts_without_crediting_a_hit(self):
        from combat_review import review_timeline
        attack = dict(seq=13, time=4.31, kind='rotation_tap', slot=2, sent=True)
        result = review_timeline([self.rows()[0], attack])
        self.assertEqual(result[1]['_after_defense'], ('guard', 'A', 310, False))


class SampleWhileDown(pulse_harness.InputFixture):
    def test_short_attack_samples_once_between_down_and_up(self):
        for mode in ('foreground', 'background'):
            for move in ('attack', 'trial_E', 'trial_Q', 'trial_2'):
                with self.subTest(mode=mode, move=move):
                    at = []
                    self.mode(mode)
                    self.messages.clear()
                    self.attempt = actions.InputAttempt(during_press=lambda: at.append(len(self.messages)))
                    self.assertTrue(self.dispatch(move, quest=True, quest_fight=True, rotation_tap=True))
                    self.attempt.sample_once()
                    self.assertEqual(at, [1])
                    self.assertEqual(len(self.messages), 2)
                    self.assertFalse(self.physical)

    def test_stopping_or_probe_failure_cannot_strand_a_key(self):
        for mode in ('foreground', 'background'):
            for stop in (False, True):
                with self.subTest(mode=mode, stop=stop):
                    self.mode(mode)
                    self.live = True
                    self.messages.clear()
                    def sample():
                        self.live = not stop
                        raise RuntimeError('frame unavailable')
                    self.attempt = actions.InputAttempt(during_press=sample)
                    ok = self.dispatch('trial_E', quest=True, quest_fight=True)
                    self.assertEqual(bool(ok), not stop)
                    self.assertIsNone(self.attempt.during_press)
                    self.assertEqual(len(self.messages), 2)
                    self.assertFalse(self.physical)

    def test_rejected_press_does_not_start_a_probe(self):
        self.live = False
        sample = Mock()
        self.attempt = actions.InputAttempt(during_press=sample)
        self.assertFalse(self.dispatch('trial_Q', quest=True, quest_fight=True))
        sample.assert_not_called()
        self.assertFalse(self.messages)


class DefenseSample(TestCase):
    def test_only_accept_completed_matching_frame_once(self):
        from concurrent.futures import Future
        from viewport import Viewport
        p = combat.PriorityFrame(lambda: 2.)
        self.addCleanup(p.close)
        scope, layout = (20, (4, 6), 3, True), Viewport.detect(FRAME)
        for owner, image, start, stamp in (
                (scope, FRAME, 1.96, 1.97),
                (scope, FRAME, 1.88, 1.89),
                (scope, FRAME, 1.96, 1.93),
                (scope, FRAME, 1.96, 2.3),
                (scope, FRAME[::2,::2], 1.96, 1.97),
                (scope, None, 1.96, 1.97),
                (scope[:-1]+(False,), FRAME, 1.96, 1.97),
                ((20, (4, 7), 3, True), FRAME, 1.96, 1.97),
                ((20, (4, 6), 4, True), FRAME, 1.96, 1.97)):
            future = Future()
            future.set_result((image, stamp))
            p.pulse = owner, layout, start, future
            value = p.take_pulse(scope)
            if owner == scope and image is FRAME and start == 1.96 and stamp == 1.97:
                self.assertIs(value[0], FRAME)
                self.assertEqual(value[1:], (stamp, start))
            else:
                self.assertIsNone(value)
            self.assertIsNone(p.take_pulse(scope))

    def test_skips_pending_and_failed_reads_without_waiting(self):
        from concurrent.futures import Future
        p = combat.PriorityFrame(lambda: 5.)
        self.addCleanup(p.close)
        pending = Future()
        p.pulse = (1,), None, 4.95, pending
        self.assertLess(p.delay(None, .025), .005)
        self.assertIsNone(p.take_pulse((1,)))
        self.assertTrue(pending.cancelled())
        failed = Future()
        failed.set_exception(RuntimeError('window lost'))
        p.pulse = (1,), None, 4.95, failed
        self.assertIsNone(p.take_pulse((1,)))
        self.assertEqual(p.delay(None, .025), .025)

    def test_only_the_live_wgc_session_can_supply_new_frames(self):
        import screen
        import numpy as np
        cam = screen.Capture.__new__(screen.Capture)
        cam.sig, cam.method, cam.validator = (20, 1280, 720, 4), 'WGC', None
        cam.cam = Mock()
        cam.prev = np.full_like(FRAME[::13,::13], 15)
        probe = cam.defense_probe(20)
        with patch('screen.w.GetClientRect', return_value=(0, 0, 1280, 720)), \
                patch('screen.win32process.GetWindowThreadProcessId', return_value=(2, 4)) as pid, \
                patch('screen.is_game', return_value=True):
            for image in (None, FRAME, FRAME+15, FRAME[:300]+20, FRAME[:,:,0]+20,
                          FRAME[:,:,:2]+20, FRAME.astype(np.float32)+20):
                cam.cam.get_frame_for_probe.return_value = image
                self.assertIsNone(probe())
            raw = FRAME+20
            cam.cam.get_frame_for_probe.return_value = raw
            copied = probe()
            raw.fill(0)
            self.assertEqual(int(copied.min()), 20)
            self.assertEqual(int(cam.prev.max()), 15)
            cam.cam.get_frame_for_probe.return_value = FRAME+35
            pid.return_value = (2, 5)
            self.assertIsNone(probe())
            pid.return_value = (2, 4)
            cam.cam = Mock()
            self.assertIsNone(probe())
            cam.cam.get_frame_for_probe.assert_not_called()
            cam.method = 'BitBlt'
            self.assertIsNone(cam.defense_probe(20))
            cam.method = 'WGC HDR'
            self.assertIsNone(cam.defense_probe(21))
            self.assertIsNotNone(cam.defense_probe(20))
            cam.validator = Mock()
            self.assertIsNone(cam.defense_probe(20))

    def test_automatic_skill_passes_the_sample_to_the_actual_input_attempt(self):
        with battle_as('1013') as (s, dr, _, commands):
            callbacks = []
            def capture(h, action, seen, opts, valid, shape):
                callbacks.append(opts['attempt'].during_press)
                return True
            s['dispatch_impl'] = capture
            sample = Mock()
            for tick in (.5, .6, .7, .8):
                s['clock'] = tick
                dr.tick(FRAME, tick, None, Mock(), s['dispatch'], 0, {}, lambda: True,
                        FRAME.shape, during_press=sample)
                if commands:
                    break
            self.assertEqual(commands, ['trial_E'])
            self.assertEqual(callbacks, [sample])
            sample.assert_not_called()


class DefenseOnlyWorker(pulse_harness.InputFixture):
    def test_extra_sample_can_only_dispatch_a_defense(self):
        from team_workshop import automatic_rotation
        from tests.test_defense import hud
        from worker import Worker
        for where in ('foreground', 'background'):
            for move in ('', 'guard', 'dodge'):
                with self.subTest(where=where, move=move):
                    self.mode(where)
                    worker = Worker()
                    worker.configure(dict(actions.DEFAULTS, auto_combat=True, assume_combat=True,
                                          background=True, mouse_guard=False, combat_background=True,
                                          guard=True, dodge=True, team_rotation=automatic_rotation()), True)
                    pulse = hud(move, move), self.now-.05, self.now-.06
                    with (patch('worker.Capture') as cam, patch('worker.Vision'), patch('worker.w', self.win),
                          patch('worker.is_game', return_value=True), patch('worker.locate', return_value=self.h),
                          patch('worker.read_only', return_value=False), patch('worker.CLOCK', side_effect=lambda:self.now),
                          patch('worker.perform', return_value=True) as front,
                          patch('worker.background_input', return_value=True) as back,
                          patch('worker.PriorityFrame.take_pulse', return_value=pulse) as read,
                          patch('rotation_driver.down', return_value=False),
                          patch.object(worker.exit, 'wait', side_effect=[False, True])):
                        worker.loop()
                    read.assert_called_once()
                    cam.return_value.grab.assert_not_called()
                    sent, unused = (back, front) if self.bg else (front, back)
                    self.assertEqual([c.args[1] for c in sent.call_args_list], [move] if move else [])
                    unused.assert_not_called()
                    if move:
                        rows = worker.journal.snapshot()
                        self.assertTrue(any(r['kind'] == 'defense' and r.get('during_input') for r in rows))


class AutomaticMouseDelivery(pulse_harness.InputFixture):
    def setUp(self):
        super().setUp()
        from team_workshop import automatic_rotation
        self.holds = actions.ComboHolds()
        self.addCleanup(self.holds.release)
        self.attempt = actions.InputAttempt()
        self.opts = dict(team_rotation=automatic_rotation(), assume_combat=True,
                         combo_holds=self.holds, automatic_hold_actor='1509', combo_seconds=.48,
                         quest=True, quest_fight=True, rotation_tap=True)

    def test_background_mouse_commands_bracket_the_owned_press_only(self):
        wc = actions.wc
        for move, down, up in (('guard', wc.WM_RBUTTONDOWN, wc.WM_RBUTTONUP),
                               ('attack', wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP),
                               ('trial_mdown', wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP)):
            with self.subTest(move=move):
                self.messages.clear()
                self.attempt = actions.InputAttempt()
                before = self.now
                self.assertTrue(self.dispatch(move, **self.opts))
                self.assertTrue(self.attempt.mouse_notified)
                self.assertEqual(self.attempt.pressed_at, before)
                if move == 'trial_mdown':
                    self.assertEqual(len(self.messages), 2)
                    self.assertTrue(self.holds.release())
                    self.assertTrue(self.holds.release())
                self.assertEqual([m[1] for m in self.messages], [wc.WM_ACTIVATEAPP, down, up, wc.WM_ACTIVATEAPP])
                self.assertEqual([self.messages[i][2] for i in (0, 3)], [1, 0])
                self.assertTrue(all(m[0] == self.h for m in self.messages))
                self.send.assert_not_called()
                self.win.SetForegroundWindow.assert_not_called()

    def test_no_notification_for_keyboard_manual_axis_or_foreground(self):
        for where, move, overrides in (('background', 'trial_Q', {}), ('background', 'dodge', {}),
                                       ('background', 'guard', {'team_rotation': {'roster':True}}),
                                       ('foreground', 'guard', {}), ('foreground', 'attack', {})):
            with self.subTest(where=where, move=move):
                self.mode(where)
                self.messages.clear()
                self.attempt = actions.InputAttempt()
                self.assertTrue(self.dispatch(move, **dict(self.opts, **overrides)))
                self.assertFalse(self.attempt.mouse_notified)
                self.assertEqual(len(self.messages), 2)
                self.assertFalse(self.physical)

    def test_stop_between_notification_and_down_closes_only_the_notification(self):
        def post(*m):
            self.messages.append(m)
            self.live = False
        self.win.PostMessage.side_effect = post
        self.assertFalse(self.dispatch('guard', **self.opts))
        self.assertFalse(self.attempt.pressed)
        self.assertEqual([m[1:] for m in self.messages],
                         [(actions.wc.WM_ACTIVATEAPP, 1, 6), (actions.wc.WM_ACTIVATEAPP, 0, 6)])

    def test_real_foreground_takes_over_and_still_gets_the_up(self):
        wc = actions.wc
        def post(*m):
            self.messages.append(m)
            if m[1] == wc.WM_RBUTTONDOWN:
                self.mode('foreground')
        self.win.PostMessage.side_effect = post
        self.assertFalse(self.dispatch('guard', **self.opts))
        self.assertEqual([m[1] for m in self.messages], [wc.WM_ACTIVATEAPP, wc.WM_RBUTTONDOWN, wc.WM_RBUTTONUP])
        self.send.assert_not_called()

    def test_reused_window_does_not_get_a_release_or_app_notification(self):
        def post(*m):
            self.messages.append(m)
            if m[1] == actions.wc.WM_RBUTTONDOWN:
                self.owner = (7, 8)
        self.win.PostMessage.side_effect = post
        self.assertFalse(self.dispatch('guard', **self.opts))
        self.assertEqual([m[1] for m in self.messages], [actions.wc.WM_ACTIVATEAPP, actions.wc.WM_RBUTTONDOWN])

    def test_finish_failed_notification_without_duplicate_up(self):
        wc = actions.wc
        remaining = [1]
        def post(*m):
            if m[1] == wc.WM_ACTIVATEAPP and not m[2] and remaining[0]:
                remaining[0] -= 1
                raise RuntimeError('notification unavailable')
            self.messages.append(m)
        self.win.PostMessage.side_effect = post
        self.assertTrue(self.dispatch('trial_mdown', **self.opts))
        with patch.object(actions.log, 'exception'):
            self.assertFalse(self.holds.release())
        self.assertTrue(self.holds.retry_release())
        self.assertEqual([m[1] for m in self.messages], [wc.WM_ACTIVATEAPP, wc.WM_LBUTTONDOWN,
                                                        wc.WM_LBUTTONUP, wc.WM_ACTIVATEAPP])


class OverlappingGoldDefense(TestCase):
    @staticmethod
    def overlapping_beams():
        import cv2
        import numpy as np
        img = np.full((720, 1280, 3), 35, np.uint8)
        x, y = 640, 324
        white = (250, 252, 255)
        cv2.circle(img, (x, y + 61), 37, (164, 224, 252), -1)
        cv2.circle(img, (x, y + 32), 16, white, -1)
        img[y - 224:y + 257, x] = (148, 199, 218)
        img[y - 92:y + 93, x] = white
        img[y, x - 94:x + 95] = white
        img[y + 32, x - 210:x + 211] = (149, 203, 222)
        return img

    def test_recover_second_cross_only_in_extended_detection(self):
        import numpy as np
        guard = combat.Guard()
        img = self.overlapping_beams()
        before = img.copy()
        self.assertEqual(guard.cue(img), ('', ()))
        guard.upper_ray = True
        self.assertEqual(guard.cue(img), ('guard', (640, 356)))
        np.testing.assert_array_equal(img, before)
        with patch.object(guard, 'is_gold', return_value=False):
            self.assertEqual(guard.cue(img), ('', ()))

    def test_require_all_four_distant_rays_before_accepting_other_cross(self):
        guard = combat.Guard()
        guard.upper_ray = True
        x, y = 640, 356
        for direction in (-1, 1):
            for horizontal in (False, True):
                with self.subTest(direction=direction, horizontal=horizontal):
                    img = self.overlapping_beams()
                    if horizontal:
                        img[y, x + direction * 174 - 20:x + direction * 174 + 21] = 35
                    else:
                        img[y + direction * 174 - 20:y + direction * 174 + 21, x] = 35
                    self.assertEqual(guard.cue(img), ('', ()))

    def test_require_a_warm_halo_and_a_second_line(self):
        guard = combat.Guard()
        guard.upper_ray = True
        cold = self.overlapping_beams()
        cold[:, :, 0] = cold[:, :, 2]
        self.assertEqual(guard.cue(cold), ('', ()))
        single = self.overlapping_beams()
        single[356] = 35
        self.assertEqual(guard.cue(single), ('', ()))
