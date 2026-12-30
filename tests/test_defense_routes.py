"""Trace simulated defense from captured HUD to journal on both combat routes."""
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from actions import DEFAULTS
from combat import Guard, PriorityFrame
from combat_dispatch import attack_options
from combat_review import describe_record
from daily import Route
from daily_vision import Plan
from execution_prompt import detect_execution_prompt
from project_paths import ASSETS
from replay import Journal
from role_policy import Policies
from rotation_driver import Director
from team_workshop import automatic_rotation
from tests.test_defense import hud
from tests.test_defense_tactics import bar, CLEAR, RED, YELLOW
from viewport import Viewport
from worker import Worker


class ClipEnd(Exception):
    pass


def frame(now, percent=95, prompt='', ray=CLEAR):
    image = hud() if percent is None else bar(percent)
    if prompt:
        image[434:520, 598:682] = hud(prompt, prompt)[434:520, 598:682]
    return now, image, ray


class DefenseRoutes(unittest.TestCase):
    def replay(self, route, bg, frames, *, rotation=False, allow=True, sent=True, stale=False,
               handoff=False):
        """Use real combat controllers with all OS capture and delivery replaced."""
        journal = Journal(2048)
        plan = automatic_rotation(instance=True) if rotation else None
        calls = []
        assists = Mock()
        assists.p.worker.journal = journal
        attack = Mock(held=False, posted=None, defend_until=0., hits=0, resume_target=None)
        clock = Mock(return_value=frames[0][0])
        index = -1

        def capture(*_):
            nonlocal index
            index += 1
            if index >= len(frames):
                raise ClipEnd()
            stamp, img, _ = frames[index]
            clock.return_value = stamp
            if route == 'daily':
                run.stamp = stamp
                if handoff and index > 0:
                    win.GetForegroundWindow.return_value = 1 if bg else 2
            return img

        def wait(_):
            if index+1 >= len(frames):
                return True
            clock.return_value = frames[index+1][0]
            if handoff and index >= 0:
                win.GetForegroundWindow.return_value = 1 if bg else 2
            return False

        def dispatch(h, move, seen, cfg, valid, layout):
            self.assertEqual(h, 1)
            calls.append((clock.return_value, move))
            if sent:
                cfg['attempt'].pressed = True
                cfg['attempt'].pressed_at = clock.return_value + .018
            else:
                cfg['attempt'].refused_by = 'manual_input'
            return sent

        def cue(_):
            return frames[index][2]

        def check_profile(*args, **kwargs):
            if stale == 'profile':
                clock.return_value += .22
            return allow

        def update(*args, **kwargs):
            if stale == 'release' and kwargs.get('reaction'):
                clock.return_value += .22
            return False

        assists.allow.side_effect = check_profile
        attack.update.side_effect = update
        if route == 'worker':
            run = Worker()
            run.journal = journal  # The worker can switch to a larger journal.
            run.assists = assists
            run.attack = attack
            run.configure(dict(DEFAULTS, auto_combat=True, assume_combat=True, guard=True, dodge=True,
                               dodge_ms=200, background=True, combat_background=True, team_rotation=plan), True)
        else:
            job = SimpleNamespace(assists=assists, rotation_plan=plan, account_locked=False)
            run = Mock(plan=Plan(auto_combat=True, assume_combat=True, background=True), job=job,
                       stamp=0., epoch=0, h=1, attack=attack, frame_adapter=True)
            run.frame.side_effect = capture

        with ExitStack() as stack:
            apply = stack.enter_context
            apply(patch('defense_hp.active_slot', return_value=1))
            apply(patch('defense_hp.read_portrait', return_value='actor'))
            apply(patch.object(Guard, 'cue', side_effect=cue))
            apply(patch.object(Director, 'tick',
                               side_effect=lambda *a, **kw: calls.append((clock.return_value, 'rotation')) or True))
            win = apply(patch(route + '.w'))
            win.GetForegroundWindow.return_value = 2 if bg else 1
            win.IsWindow.return_value = True
            win.IsIconic.return_value = False
            foreground = apply(patch(route + '.perform', side_effect=dispatch))
            background = apply(patch(route + '.background_input', side_effect=dispatch))
            if route == 'worker':
                apply(patch('worker.CLOCK', clock))
                apply(patch('worker.Vision'))
                apply(patch('worker.locate', return_value=1))
                apply(patch('worker.is_game', return_value=True))
                apply(patch('worker.read_only', return_value=False))
                apply(patch('worker.Capture')).return_value.grab.side_effect = capture
                apply(patch.object(run.exit, 'wait', side_effect=wait))
                run.loop()
            else:
                apply(patch('daily.clock', clock))
                with self.assertRaises(ClipEnd):
                    Route.battle(run)
            (foreground if bg else background).assert_not_called()
            win.SetForegroundWindow.assert_not_called()
        return journal.snapshot(), calls

    def test_link_seen_decision_input_and_stable_hp_loss_in_both_focus_modes(self):
        for route in ('worker', 'daily'):
            for bg in (True, False):
                with self.subTest(route=route, bg=bg):
                    rows, calls = self.replay(route, bg, [frame(1., 95, 'guard'), frame(1.21, 88), frame(1.41, 88)])
                    self.assertEqual(calls, [(1., 'guard')])
                    cue, = [r for r in rows if r.get('decision') == 'first']
                    press, = [r for r in rows if r['kind'] == 'input']
                    hp, = [r for r in rows if r['kind'] == 'defense_hp']
                    self.assertEqual(hp['warning_id'], cue['warning_id'])
                    self.assertEqual(press['warning_id'], cue['warning_id'])
                    self.assertEqual(hp['input_seq'], press['seq'])
                    self.assertEqual((press['source'], hp['source']), ('prompt', 'prompt'))
                    self.assertEqual((hp['seen_at'], hp['decided_at'], hp['sent_at'], hp['observed_at']),
                                     (1., 1., 1.018, 1.41))
                    self.assertEqual((hp['direction'], hp['hp_before'], hp['hp_after']), ('down', 95, 88))
                    self.assertTrue(all(r['background'] == bg for r in (cue, press, hp)))

    def test_missing_bar_keeps_its_own_reason_and_does_not_change_dispatch(self):
        for route in ('worker', 'daily'):
            with self.subTest(route=route):
                rows, calls = self.replay(route, True, [frame(1., None, 'dodge'), frame(1.2, 83), frame(1.41, 83)])
                self.assertEqual(calls, [(1., 'dodge')])
                hp, = [r for r in rows if r['kind'] == 'defense_hp']
                self.assertEqual((hp['direction'], hp['reason'], hp['injury']), ('unknown', 'bar_unknown', 'unknown'))
                self.assertIsNone(hp['hp_before'])

    def test_wait_blocks_rotation_and_new_parry_preempts_without_losing_dodge(self):
        for route in ('worker', 'daily'):
            for bg in (True, False):
                with self.subTest(route=route, bg=bg):
                    clip = [frame(.94), frame(1., ray=RED), frame(1.06), frame(1.13, ray=YELLOW),
                            frame(1.16, prompt='guard'), frame(1.18), frame(1.22), frame(1.44), frame(1.63)]
                    rows, calls = self.replay(route, bg, clip, rotation=True)
                    self.assertEqual([c for c in calls if 1. <= c[0] < 1.4], [(1.13, 'guard'), (1.22, 'dodge')])
                    armed, = [r for r in rows if r.get('decision') == 'ray_pending']
                    first, second = [r for r in rows if r['kind'] == 'input']
                    self.assertNotEqual(first['warning_id'], second['warning_id'])
                    self.assertEqual(second['warning_id'], armed['warning_id'])
                    results = [r for r in rows if r['kind'] == 'defense_hp']
                    self.assertEqual([r['input_seq'] for r in results], [first['seq'], second['seq']])
                    self.assertTrue(all(r['injury'] == 'unknown' for r in results))

    def test_deny_or_refuse_records_the_gate_without_reporting_damage(self):
        for route in ('worker', 'daily'):
            for refusal in ('profile', 'input'):
                with self.subTest(route=route, refusal=refusal):
                    rows, calls = self.replay(route, False, [frame(1., prompt='guard'), frame(1.21, 80)],
                                              allow=refusal != 'profile', sent=False)
                    self.assertFalse(any(r['kind'] == 'defense_hp' for r in rows))
                    decision, = [r for r in rows if r.get('decision') == 'first']
                    result, = [r for r in rows if r['kind'] in ('defense_skipped', 'input')]
                    self.assertEqual(decision['warning_id'], result['warning_id'])
                    if refusal == 'profile':
                        self.assertEqual(calls, [])
                        self.assertEqual(result['reason'], 'profile_disabled')
                    else:
                        self.assertEqual(result['result'], 'not_sent')
                        self.assertIn('检测到手动输入', describe_record(result))

    def test_single_hud_gap_cuts_hp_evidence_without_extending_the_timer(self):
        for route in ('worker', 'daily'):
            with self.subTest(route=route):
                clip = [frame(.94), frame(1., ray=RED), frame(1.06), (1.09, np.zeros_like(hud()), CLEAR),
                        frame(1.15), frame(1.22), frame(1.44), frame(1.63)]
                rows, calls = self.replay(route, False, clip, rotation=True)
                self.assertEqual([c for c in calls if 1. <= c[0] <= 1.22], [(1.22, 'dodge')])
                hp, = [r for r in rows if r['kind'] == 'defense_hp']
                self.assertEqual((hp['seen_at'], hp['reason']), (1., 'baseline_missing'))

    def test_echo_and_new_same_colour_warning_are_distinct(self):
        for route in ('worker', 'daily'):
            with self.subTest(route=route):
                clip = [frame(.94), frame(1., ray=YELLOW), frame(1.06, prompt='guard'),
                        frame(1.10), frame(1.16), frame(1.22, ray=YELLOW), frame(1.45), frame(1.62)]
                rows, calls = self.replay(route, True, clip, rotation=True)
                self.assertEqual([t for t, action in calls if action == 'guard'], [1., 1.22])
                echo, = [r for r in rows if r.get('merged_source') == 'prompt']
                first, second = [r for r in rows if r['kind'] == 'input']
                self.assertEqual(first['warning_id'], echo['warning_id'])
                self.assertNotEqual(first['warning_id'], second['warning_id'])

    def test_focus_change_cuts_measurement_without_double_sending_same_caption(self):
        for route in ('worker', 'daily'):
            for bg in (True, False):
                with self.subTest(route=route, bg=bg):
                    clip = [frame(1., prompt='guard'), frame(1.09, 84, 'guard'), frame(1.26, 84), frame(1.49, 84)]
                    rows, calls = self.replay(route, bg, clip, handoff=True)
                    self.assertEqual(calls, [(1., 'guard')])
                    hp, = [r for r in rows if r['kind'] == 'defense_hp']
                    self.assertEqual((hp['reason'], hp['background']), ('interrupted', bg))

    def test_stale_decision_is_linked_to_the_skipped_input(self):
        for route, gate in (('worker','profile'), ('daily','profile'), ('worker','release'), ('daily','release')):
            with self.subTest(route=route, gate=gate):
                rows, calls = self.replay(route, False, [frame(1., prompt='dodge'), frame(1.35)], stale=gate)
                self.assertFalse(calls)
                self.assertFalse(any(r['kind'] in ('input','defense_hp') for r in rows))
                decision, = [r for r in rows if r.get('decision') == 'first']
                refused, = [r for r in rows if r['kind'] == 'defense_skipped']
                self.assertEqual((refused['warning_id'], refused['reason']), (decision['warning_id'], 'stale_frame'))


class ExecutionPriority(unittest.TestCase):
    """Use a real F keycap template and the actual flash classifiers."""
    def setUp(self):
        self.f = hud()
        with np.load(ASSETS/'anchors.npz', allow_pickle=False) as bank:
            key = bank['f']
        cv2.circle(self.f, (855, 220), 27, (36, 36, 214), -1, cv2.LINE_AA)
        cv2.circle(self.f, (855, 220), 21, (245, 245, 245), 2, cv2.LINE_AA)
        self.f[212:229,847:864] = cv2.resize(key, (17,17), interpolation=cv2.INTER_CUBIC)[:,:,None]
        self.red = self.f.copy()
        self.yellow = self.f.copy()
        for start, end in [((190,300),(590,300)), ((390,120),(390,480))]:
            cv2.line(self.red, start, end, (155,85,248), 4)
            cv2.line(self.yellow, start, end, (155,225,248), 4)
        self.guard = Guard()
        self.cfg = dict(guard=True, dodge=True, auto_combat=True, assume_combat=True)
        self.layout = Viewport.detect(self.f)
        self.cam = Mock()
        self.cam.grab.return_value = self.red
        self.clock = Mock()
        self.priority = PriorityFrame(self.clock)
        self.assertIsNotNone(detect_execution_prompt(self.red))
        self.assertEqual(self.guard.cue(self.f)[0], '')
        self.assertEqual(self.guard.cue(self.red)[0], 'dodge')
        self.assertEqual(self.guard.cue(self.yellow)[0], 'guard')

    def test_adjacent_different_flashes_are_independent_in_both_orders(self):
        for first, second in ((self.yellow, self.red), (self.red, self.yellow)):
            with self.subTest(first='yellow' if first is self.yellow else 'red'):
                g = Guard()
                actions = []
                for stamp, image in ((1., first), (1.032, second), (1.065, second),
                                     (1.12, self.f), (1.18, self.f), (1.242, self.f)):
                    move = g.observe(image, stamp, enabled=self.cfg)[2]
                    if move:
                        actions.append((move, g.event_link()['warning_id']))
                    if g.details.get('decision') == 'ray_pending':
                        pending = g.event_link()['warning_id']
                self.assertEqual([a[0] for a in actions], ['guard', 'dodge'])
                self.assertNotEqual(actions[0][1], actions[1][1])
                self.assertEqual(actions[1][1], pending)

    def test_two_distinct_parries_during_one_long_dodge_wait(self):
        moves = []
        for stamp, image in ((1., self.red), (1.04, self.yellow), (1.08, self.f),
                             (1.13, self.f), (1.19, self.yellow), (1.38, self.f), (1.605, self.f)):
            move = self.guard.observe(image, stamp, 600, enabled=self.cfg)[2]
            if move:
                moves.append((move, self.guard.event_link()['warning_id']))
        self.assertEqual([a[0] for a in moves], ['guard', 'guard', 'dodge'])
        self.assertEqual(len({a[1] for a in moves}), 3)

    def recheck(self):
        return self.priority.check(self.cam, 42, (42,1), self.layout, self.guard, self.cfg)

    def test_continuous_handled_ray_never_stalls_attack_recheck(self):
        self.assertEqual(self.guard.observe(self.red, 1., 0)[2], 'dodge')
        for dt in (.03, .12, .22, .37, .51, .69, .89, 1.02, 1.22):
            self.clock.return_value = 1. + dt + .024
            options = attack_options(self.cfg, self.guard, 1.+dt, self.clock, self.recheck)
            self.assertFalse(options['attack_recheck']())
            self.assertIsNone(self.priority.take((42,1)))
            self.assertFalse(self.guard.observe(self.red, self.clock(), 0)[2])
        for stamp in (2.29, 2.36):
            self.guard.observe(self.f, stamp)
        self.clock.return_value = 2.44
        self.assertTrue(attack_options(self.cfg, self.guard, 2.41, self.clock, self.recheck)['attack_recheck']())
        self.assertIs(self.priority.take((42,1))[0], self.red)

    def prepare(self, script):
        stack = ExitStack()
        self.addCleanup(stack.close)
        apply = stack.enter_context
        apply(patch('rotation_driver.time')).monotonic = self.clock
        apply(patch('rotation_driver.down', return_value=False))
        apply(patch('rotation_driver.read_team', return_value=('1505','1509','1502','1501')))
        self.slot = apply(patch('rotation_driver.active_slot', return_value=1))
        apply(patch('rotation_driver.lit_skill', return_value=True))
        apply(patch('rotation_driver.gauge', return_value=None))
        policy = Policies(None)
        self.assertIsNone(policy.set_script('1505', script))
        self.cfg['team_rotation'] = policy.plan(auto_execute=True)
        self.driver = Director(self.cfg['team_rotation'], Journal(), Mock())
        self.driver.background = True
        self.addCleanup(self.driver.reset)
        self.dispatch = Mock(return_value=True)
        self.attack = Mock()
        for t in (10., 10.25, 10.35):
            self.tick(t, hud())
        self.tick(10.5, self.f)
        self.dispatch.assert_not_called()

    def tick(self, t, img, *, peek=False):
        self.clock.return_value = t + (.024 if peek else 0)
        move = self.guard.observe(img, t, enabled=self.cfg)[2]
        self.driver.control(img, t, None, self.attack, self.dispatch, 42, self.cfg, lambda:True,
                            self.layout, self.guard, move, recheck=self.recheck if peek else None)
        return move

    def keys(self):
        return [c.args[1] for c in self.dispatch.call_args_list]

    def red_wait(self):
        img, stamp, _ = self.priority.take((42,1))
        self.assertIs(img, self.red)
        self.assertFalse(self.tick(stamp, img))
        self.assertTrue(self.guard.pending)
        self.assertFalse(self.tick(stamp+.09, self.f))
        self.assertEqual(self.tick(stamp+.21, self.f), 'dodge')

    def test_red_preempts_target_request_and_f_requires_new_actor_confirmation(self):
        self.prepare('F(2)')
        self.tick(10.6, self.f, peek=True)
        self.red_wait()
        self.dispatch.assert_not_called()
        for t in (10.95, 11.07, 11.2, 11.31, 11.42):
            self.tick(t, self.f)
        self.assertEqual(self.keys(), ['trial_2'])
        self.slot.return_value = 2
        for t in (11.51, 11.62, 11.75):
            self.tick(t, self.f)
        self.assertEqual(self.keys(), ['trial_2'])
        for t in (11.88, 12.01, 12.12):
            self.tick(t, self.f)
        self.assertEqual(self.keys(), ['trial_2','F'])

    def test_red_after_target_switch_cancels_stale_f_without_replaying_switch(self):
        self.prepare('F(1509)')
        self.tick(10.6, self.f)
        self.assertEqual(self.keys(), ['trial_2'])
        self.slot.return_value = 2
        for t in (10.9, 11., 11.1):
            self.tick(t, hud())
        self.tick(11.2, self.f)
        self.tick(11.3, self.f, peek=True)
        self.red_wait()
        for t in (11.68, 11.82, 11.96, 12.10, 12.22):
            self.tick(t, self.f)
        self.assertEqual(self.keys(), ['trial_2'])
        self.assertFalse(self.driver.rotation.pending_exec)
