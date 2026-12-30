"""Replay Guard decisions against both directors. No capture, input or wall clock."""
from contextlib import contextmanager
import unittest
from unittest.mock import Mock, patch

from combat import Guard
from role_policy import Policies
from tests.test_character_rotation import battle_as
from tests.test_defense import hud
from tests.test_defense_tactics import thin_frame
from tests.test_rotation_feedback import harness


TEAM = ('1502', '1509', '1001', '1501')


def image(prompt='', yellow=False):
    pic = hud(prompt, prompt)
    if yellow:
        pic[45:480, 400:890] = thin_frame()[45:480, 400:890]
    return pic


class Replay:
    def __init__(self, row):
        self.state, self.director, self.log, self.moves = row
        self.guard = Guard()
        self.attack = Mock(held=None, posted=None)
        self.director.background = False
        self.cfg = dict(guard=True, dodge=True, auto_combat=True,
                        team_rotation=self.director.plan)
        self.defenses = []

    def feed(self, t, prompt='', *, yellow=False, red=False, delay=0, denied=False, motion=0):
        pic = image(prompt, yellow)
        if motion:
            pic[200:408, 450:830] = motion
        g = self.guard
        if red:
            with patch.object(g, 'cue', return_value=('dodge', (630, 210))):
                move = g.observe(pic, t, delay, enabled=self.cfg)[2]
        else:
            move = g.observe(pic, t, delay, enabled=self.cfg)[2]
        # The caller can veto a detected action based on character policy.
        if denied:
            assert move
            move = ''
        self.state['clock'] = t
        owned = self.director.control(pic, t, None, self.attack, self.state['dispatch'],
                                      42, self.cfg, lambda: True, pic.shape, g, move)
        if move and not owned:
            self.defenses.append((move, g.warning_number()))
        return owned


@contextmanager
def axis(script):
    policies = Policies(None)
    assert policies.set_script(TEAM[0], script) is None
    with harness(TEAM, policies.plan(), lit={'E': True, 'Q': True}) as row:
        r = Replay(row)
        for stamp in (10., 10.25, 10.35):
            r.feed(stamp)
        assert not r.moves
        yield r


class DefenseGap(unittest.TestCase):
    def test_latched_warning_after_one_clear_frame_preempts_ready_skill(self):
        for case in (dict(prompt='guard'), dict(prompt='dodge'),
                     dict(yellow=True), dict(red=True)):
            with self.subTest(case=case), battle_as('1013') as row:
                replay = Replay(row)
                for t in (.50, .60):
                    replay.feed(t)
                self.assertFalse(replay.feed(.61, **case))
                first = replay.guard.warning_number()
                replay.feed(.67)
                for t in (.73, .76, .82):
                    self.assertTrue(replay.feed(t, **case))
                    self.assertIn(replay.guard.details['decision'], ('latched', 'ray_latched'))
                    self.assertEqual(replay.guard.warning_number(), first)
                self.assertEqual(replay.moves, [])
                self.assertEqual(len(replay.defenses), 1)
                for t in (.90, .98, 1.05, 1.20):
                    replay.feed(t)
                self.assertEqual(replay.moves, ['trial_E'])

    def test_clear_hud_does_not_extend_defense_deadline(self):
        with battle_as('1013') as row:
            r = Replay(row)
            for t in (.50, .60):
                r.feed(t)
            self.assertFalse(r.feed(.61, yellow=True))
            for t in (.66, .71, .76):
                r.feed(t)
            self.assertEqual(r.moves, ['trial_E'])

    def test_first_prompt_is_immediate_but_denied_assist_does_not_own_latch(self):
        for move in ('guard', 'dodge'):
            with self.subTest(move=move), battle_as('1013') as row:
                r = Replay(row)
                r.feed(.5)
                r.feed(.6)
                r.feed(.61, move, denied=True)
                self.assertEqual((r.guard.details['decision'], r.guard.visible_ray), ('first', ''))
                self.assertIsNone(r.guard.pending)
                r.feed(.76, move)
                self.assertEqual(r.guard.details['decision'], 'latched')
                self.assertEqual(r.moves, ['trial_E'])
                self.assertFalse(r.defenses)

    def test_new_id_denied_after_valid_same_colour_must_not_pause(self):
        for case in (dict(prompt='guard'), dict(yellow=True)):
            with self.subTest(case=case), battle_as('1013') as row:
                r = Replay(row)
                r.feed(.50)
                r.feed(.60)
                self.assertFalse(r.feed(.61, **case))
                original = r.guard.warning_number()
                r.feed(.67)
                r.feed(.86, denied=True, **case)
                self.assertNotEqual(r.guard.warning_number(), original)
                r.feed(.90, **case)
                self.assertEqual(r.moves, ['trial_E'])
                self.assertEqual(r.defenses, [('guard', original)])

    def test_profile_switch_off_releases_old_warning(self):
        with battle_as('1013') as row:
            r = Replay(row)
            r.feed(.50)
            r.feed(.60)
            self.assertFalse(r.feed(.61, 'guard'))
            r.cfg['guard'] = False
            r.feed(.67, 'guard')
            r.cfg['guard'] = True
            r.feed(.76, 'guard')
            self.assertEqual(r.moves, ['trial_E'])

    def test_same_warning_cannot_consume_switch_or_repost_held_q(self):
        with axis('Q(.5), switch(2)') as r:
            r.feed(10.45)
            self.assertEqual(r.moves, ['trial_down:Q'])
            self.assertFalse(r.feed(10.50, yellow=True))
            original = r.guard.warning_number()
            self.assertFalse(r.director.rotation.held)
            r.feed(10.56)
            for t in (10.62, 10.72, 10.88, 11.02):
                r.feed(t, yellow=True)
                self.assertEqual(r.guard.warning_number(), original)
            self.assertEqual(r.moves, ['trial_down:Q'])
            for t in (11.10, 11.22, 11.42, 11.53):
                r.feed(t)
            self.assertEqual(r.moves, ['trial_down:Q', 'trial_2'])
            resumed = [event.get('warning_id') for event in r.log.snapshot()
                       if event.get('reason') == '防御后已续轴']
            self.assertEqual(resumed, [original])

    def test_short_clear_after_sustained_warning_releases_new_hold(self):
        with axis('Q(.5), switch(2)') as r:
            self.assertFalse(r.feed(10.45, 'guard'))
            original = r.guard.warning_number()
            for t in (10.54, 10.73, 10.85):
                r.feed(t, 'guard')
            r.feed(10.88)
            r.feed(10.91)
            self.assertEqual(r.moves, ['trial_down:Q'])
            self.assertTrue(r.director.rotation.held)
            with patch.object(r.director.holds, 'release', return_value=True) as release:
                for t in (10.94, 11.03):
                    self.assertTrue(r.feed(t, 'guard'))
                    self.assertEqual(r.guard.warning_number(), original)
                release.assert_called_once_with()
            self.assertFalse(r.director.rotation.held)
            self.assertEqual(r.defenses, [('guard', original)])
            for t in (11.20, 11.38, 11.49):
                r.feed(t)
            self.assertEqual(r.moves, ['trial_down:Q', 'trial_2'])

    def test_real_red_wait_repeated_interrupts_preserve_resume_and_deadline(self):
        with axis('attack(1), switch(3)') as r:
            self.assertFalse(r.feed(10.45))
            self.assertTrue(r.feed(10.49, red=True, delay=200))
            number = r.guard.warning_number(True)
            self.assertTrue(r.feed(10.56))
            self.assertFalse(r.feed(10.70))
            self.assertEqual(r.defenses, [('dodge', number)])
            self.assertEqual(r.director.resume_warning, number)
            self.assertTrue(r.director.defense_resume)
            self.assertTrue(r.director.rotation.resume_pending)
            self.assertAlmostEqual(r.director.rotation.attack_until, 11.45)
            for t in (10.8, 11.10, 11.38, 11.48):
                r.feed(t)
            self.assertEqual(r.moves, ['trial_3'])
            events = [event.get('warning_id') for event in r.log.snapshot()
                      if event.get('reason') == '防御后已续轴']
            self.assertEqual(events, [number])

    def test_partial_q_press_is_owned_by_axis_and_never_retried_while_lit(self):
        for script in ('Q(.2)', 'keydown(Q),keyup(Q)'):
            for error in (False, True):
                with self.subTest(script=script, error=error), axis(script) as r:
                    def partial(h, key, seen, cfg, *args):
                        cfg['attempt'].pressed = True
                        if error:
                            raise RuntimeError('after down')
                        return False
                    r.state['dispatch_impl'] = partial
                    if error:
                        with self.assertRaisesRegex(RuntimeError, 'after down'):
                            r.feed(10.45)
                    else:
                        r.feed(10.45)
                    r.state['dispatch_impl'] = None
                    self.assertIn((1, 'Q'), r.director.rotation.uncertain)
                    r.feed(10.50, 'dodge')
                    for n in range(1, 24):
                        r.feed(10.50 + n * .1)
                    self.assertEqual(r.moves, ['trial_down:Q'])
                    self.assertFalse(r.director.rotation.held)
                    self.assertIn((1, 'Q'), r.director.rotation.uncertain)

    def test_pending_dodge_supersedes_a_returning_yellow_warning(self):
        with axis('Q(.5), switch(2)') as r:
            r.feed(10.45)
            self.assertFalse(r.feed(10.50, yellow=True))
            yellow = r.guard.warning_number()
            r.feed(10.56)
            self.assertTrue(r.feed(10.62, yellow=True))
            self.assertEqual(r.guard.warning_number(), yellow)
            self.assertTrue(r.feed(10.66, red=True, delay=200))
            red = r.guard.warning_number(True)
            self.assertNotEqual(red, yellow)
            self.assertTrue(r.feed(10.74))
            self.assertFalse(r.feed(10.87))
            r.feed(10.90)
            self.assertTrue(r.feed(10.97, red=True, delay=200))
            self.assertIsNone(r.guard.pending)
            self.assertEqual(r.guard.warning_number(), red)
            self.assertEqual(r.defenses, [('guard', yellow), ('dodge', red)])
            for t in (11.12, 11.38, 11.52):
                r.feed(t)
            self.assertEqual(r.moves, ['trial_down:Q', 'trial_2'])
            events = [e.get('warning_id') for e in r.log.snapshot()
                      if e.get('reason') == '防御后已续轴']
            self.assertEqual(events, [red])

    def test_manual_interrupt_cannot_restore_old_resume_after_gap(self):
        with axis('Q(.5), switch(2)') as r:
            r.feed(10.45, 'guard')
            original = r.guard.warning_number()
            r.feed(10.51)
            r.director.interrupt(10.53)
            self.assertFalse(r.director.defense_resume)
            r.feed(10.57, 'guard')
            self.assertEqual(r.guard.warning_number(), original)
            self.assertFalse(r.director.defense_resume)
            for t in (10.99, 11.13, 11.24):
                r.feed(t)
            self.assertEqual(r.moves, ['trial_down:Q'])
            self.assertFalse([e for e in r.log.snapshot()
                              if e.get('reason') == '防御后已续轴'])

    def test_roster_change_and_battle_reset_forget_old_warning(self):
        for reason in ('roster', 'reset', 'expired'):
            with self.subTest(reason=reason), axis('Q(.5), switch(2)') as r:
                self.assertFalse(r.feed(10.45, 'guard'))
                original = r.guard.warning_number()
                r.feed(10.51)
                if reason == 'roster':
                    r.state['team'] = tuple(reversed(TEAM))
                    self.assertFalse(r.director.match(hud(), 10.54, fresh=True))
                elif reason == 'reset':
                    r.director.reset()
                else:
                    r.director.interrupt(16., lost=True)
                self.assertIsNone(r.director.rotation)
                self.assertIsNone(r.director.resume_warning)
                if reason != 'expired':
                    with patch.object(r.director, 'tick', return_value=True) as tick:
                        r.feed(10.57, 'guard')
                        self.assertEqual(r.guard.warning_number(), original)
                        tick.assert_called_once()
                r.guard.reset()
                self.assertFalse(r.feed(16.30, 'guard'))
                self.assertNotEqual(r.guard.warning_number(), original)

    def test_source_change_does_not_create_a_second_defense(self):
        for first, second in ((dict(yellow=True), dict(prompt='guard')),
                              (dict(prompt='guard'), dict(yellow=True))):
            with self.subTest(first=first), battle_as('1013') as row:
                r = Replay(row)
                r.feed(.50)
                r.feed(.60)
                self.assertFalse(r.feed(.61, **first))
                original = r.guard.warning_number()
                r.feed(.67)
                self.assertTrue(r.feed(.73, **second))
                self.assertEqual(r.guard.warning_number(), original)
                self.assertEqual(r.defenses, [('guard', original)])
                self.assertFalse(r.moves)

    def test_new_warning_after_two_clears_keeps_second_id(self):
        with axis('Q(.5), switch(2)') as r:
            self.assertFalse(r.feed(10.45, 'guard'))
            first = r.guard.warning_number()
            r.feed(10.50)
            r.feed(10.57, 'guard')
            r.feed(10.60)
            r.feed(10.66)
            self.assertFalse(r.feed(10.73, 'guard'))
            second = r.guard.warning_number()
            self.assertNotEqual(second, first)
            self.assertEqual(r.defenses, [('guard', first), ('guard', second)])
            for t in (10.84, 11.13, 11.24):
                r.feed(t)
            self.assertEqual(r.moves, ['trial_down:Q'])
            events = [e.get('warning_id') for e in r.log.snapshot()
                      if e.get('reason') == '防御后已续轴']
            self.assertEqual(events, [second])

    def test_guard_authorizes_its_own_repeat_but_rotation_never_synthesizes_one(self):
        with battle_as('1013') as row:
            r = Replay(row)
            r.guard.repeat_prompts = True
            r.feed(.50)
            r.feed(.60)
            self.assertFalse(r.feed(.61, 'guard'))
            original = r.guard.warning_number()
            self.assertTrue(r.feed(.70, 'guard'))
            self.assertFalse(r.feed(.78, 'guard', motion=30))
            self.assertEqual(r.guard.details['decision'], 'repeat')
            self.assertTrue(r.feed(.84, 'guard', motion=60))
            self.assertTrue(r.feed(.93, 'guard', motion=90))
            self.assertEqual(r.defenses, [('guard', original)] * 2)
            self.assertFalse(r.moves)

    def test_warning_id_and_hp_remain_linked_across_gap_on_both_routes(self):
        from tests.test_defense_routes import DefenseRoutes, frame
        for route in ('worker', 'daily'):
            for bg in (True, False):
                with self.subTest(route=route, background=bg):
                    frames = [frame(1.), frame(1.1), frame(1.2, 95, 'guard'),
                              frame(1.26), frame(1.32, 95, 'guard'),
                              frame(1.45, 84, 'guard'), frame(1.60, 84, 'guard')]
                    rows, calls = DefenseRoutes().replay(route, bg, frames, rotation=True)
                    first, = [row for row in rows if row.get('decision') == 'first']
                    press, = [row for row in rows if row['kind'] == 'input']
                    hp, = [row for row in rows if row['kind'] == 'defense_hp']
                    self.assertEqual(press['warning_id'], first['warning_id'])
                    self.assertEqual(hp['warning_id'], first['warning_id'])
                    self.assertEqual(hp['input_seq'], press['seq'])
                    self.assertEqual((hp['hp_before'], hp['hp_after']), (95, 84))
                    self.assertEqual([key for _, key in calls if key != 'rotation'], ['guard'])
                    self.assertFalse([key for t, key in calls if t >= 1.32])

    def test_returning_red_does_not_cancel_or_extend_existing_load_review(self):
        from tests.test_combat_commitment import arm
        from character_rotation import HOLD_A
        for ammo in (0, 33, None):
            with self.subTest(ammo=ammo), battle_as(
                    '1509', ready='E', bars={'lance': 0, 'heavy': 0}) as row:
                r = Replay(row)
                t = arm(row) + .05
                self.assertEqual(r.moves, [HOLD_A])
                self.assertTrue(r.feed(t, red=True, delay=100))
                number = r.guard.warning_number(True)
                self.assertFalse(r.feed(t+.11))
                self.assertEqual(r.defenses, [('dodge', number)])
                cycle = r.director.rotation.cycle
                self.assertAlmostEqual(cycle.load_retry_until, t+.95)
                r.state['meters']['1509', 'lance'] = ammo
                r.feed(t+.15)
                self.assertTrue(r.feed(t+.21, red=True, delay=100))
                self.assertEqual(r.guard.warning_number(), number)
                self.assertAlmostEqual(cycle.load_retry_until, t+.95)
                for n in range(1, 15):
                    r.feed(t+.21+n*.05)
                self.assertEqual(r.moves.count(HOLD_A), 2 if ammo == 0 else 1)
