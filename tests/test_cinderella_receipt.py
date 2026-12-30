"""Cynthia II's launches, rotating cues and paid finisher. Fake dispatch only."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

import cv2

from resource_marks import bounce_prompt
from tests.test_character_rotation import SWAPS
from tests.test_gravity_route import _dial, advance, live_hud, prepare_return
from tests.test_tactics_runtime import feedback


E = 'trial_E'
FLUFF = '1505', 'fluff'


@contextmanager
def jumping(level=0):
    with live_hud() as row:
        s, d, _, _ = row
        prepare_return(s, d, 4, 'bounce')
        s['meters'][FLUFF] = level
        s['gold'] = None

        def prompt(_, *, full=False):
            return s['gold'] if full else s['dial']

        with patch('rotation_driver.bounce_prompt', side_effect=prompt):
            advance(s, d, .5, .6, .7)
            yield row


def first_arc(s, d):
    # The first E stays lit. The dial appears at +1.2s, before the
    # pointer reaches the highlight at +1.73s.
    s['dial'] = False
    advance(s, d, 1.90, 1.98, 2.10, 2.28)
    s['dial'] = True
    advance(s, d, 2.43, 2.51)


def gain(s, d, start, level):
    s['dial'] = None
    s['meters'][FLUFF] = level
    advance(s, d, start+.30, start+.40)


class JumpEvidence(TestCase):
    def test_first_dial_and_rising_fluff_are_distinct_from_a_paid_enhancement(self):
        with jumping() as (s, d, journal, actions):
            first_arc(s, d)
            gain(s, d, 2.43, 50)
            self.assertEqual(actions, [E, E])
            rows = feedback(journal)
            self.assertEqual([(x['reason'], x['before'], x['after']) for x in rows],
                             [('跃击转盘已出现', 0, 0), ('蓬松度已增加', 0, 50)])
            self.assertNotEqual(rows[0]['op_id'], rows[1]['op_id'])
            self.assertIsNone(d.rotation.tactics.relay)

    def test_new_arc_after_hud_blink_then_only_a_new_full_ring_can_finish(self):
        with jumping() as (s, d, journal, actions):
            first_arc(s, d)
            gain(s, d, 2.43, 50)
            s['dial'] = False
            advance(s, d, 3.36)
            d.interrupt(3.51, lost=True)
            s['dial'] = True
            advance(s, d, 3.59)
            self.assertEqual(actions, [E, E])
            s['dial'] = False
            advance(s, d, 3.69, 3.80, 3.90, 4.0)
            s['dial'] = True
            advance(s, d, 4.12)
            self.assertEqual(actions, [E]*3)
            gain(s, d, 4.12, 100)
            # This is beyond the original launch +3.8s ceiling.
            s['dial'] = True
            advance(s, d, 4.85, 4.94)
            self.assertEqual(actions, [E]*3)
            s['gold'] = True
            advance(s, d, 5.02, 5.13, 5.23)
            self.assertEqual(actions, [E]*4)
            self.assertNotIn('资源条连续下降', [r['reason'] for r in feedback(journal)])
            s['meters'][FLUFF] = 0
            advance(s, d, 5.55, 5.63, 5.70, 5.79, 5.92)
            self.assertEqual(actions.count(E), 4)
            self.assertIn(actions[-1], SWAPS)
            self.assertEqual([(r['before'], r['after']) for r in feedback(journal)],
                             [(0, 0), (0, 50), (50, 100), (100, 0)])

    def test_half_bar_needs_only_one_ordinary_cue_then_two_fresh_gold_frames(self):
        with jumping(50) as (s, d, journal, actions):
            first_arc(s, d)
            gain(s, d, 2.43, 100)
            s['gold'] = True
            advance(s, d, 3.34)
            s['slot'] = None
            advance(s, d, 3.46, 3.62, 3.84)
            s['slot'] = 4
            advance(s, d, 4.10)
            self.assertEqual(actions, [E, E])
            advance(s, d, 4.19, 4.28, 4.80, 5.02)
            self.assertEqual(actions, [E]*3)
            self.assertEqual([x['reason'] for x in feedback(journal)],
                             ['跃击转盘已出现', '蓬松度已增加'])
            self.assertIsNone(d.rotation.tactics.relay)

    def test_one_glint_sugar_or_a_persistent_glyph_never_confirms_a_jump(self):
        with jumping() as (s, d, journal, actions):
            s['meters']['1505', 'sugar'] = 0
            s['dial'] = True
            advance(s, d, 1.94)
            s['dial'] = None
            advance(s, d, 2.12, 2.25, 2.55, 2.74)
            self.assertEqual(actions.count(E), 1)
            self.assertEqual([x['reason'] for x in feedback(journal)], ['未确认图标变化'])
            self.assertIn(actions[-1], SWAPS)

    def test_last_dial_sample_before_timeout_can_pair_with_the_next_frame(self):
        with jumping() as (s, d, journal, actions):
            s['dial'] = False
            advance(s, d, 2.08)
            s['dial'] = True
            advance(s, d, 2.28)
            self.assertEqual(actions, [E, E])
            self.assertEqual([x['reason'] for x in feedback(journal)], ['跃击转盘已出现'])

    def test_transient_dim_before_a_gain_or_the_cost_does_not_end_review(self):
        with jumping(50) as (s, d, journal, actions):
            first_arc(s, d)
            s['dial'] = None
            s['lit']['E'] = False
            advance(s, d, 2.58, 2.66)
            gain(s, d, 2.43, 100)
            s['lit']['E'] = s['gold'] = True
            advance(s, d, 3.25, 3.36)
            self.assertEqual(actions, [E]*3)
            s['lit']['E'] = False
            advance(s, d, 3.46, 3.57, 3.65, 3.74)
            self.assertEqual(len(feedback(journal)), 2)
            s['meters'][FLUFF] = 0
            advance(s, d, 3.85, 3.92, 4.01)
            self.assertEqual([x['reason'] for x in feedback(journal)],
                             ['跃击转盘已出现', '蓬松度已增加', '资源条连续下降'])

    def test_refused_or_uncertain_second_press_cannot_create_a_finisher(self):
        for pressed in (False, True):
            with self.subTest(pressed=pressed), jumping(50) as (s, d, journal, actions):
                def refuse(_h, _action, _seen, opts, *_):
                    opts['attempt'].pressed = pressed
                    return False
                s['dispatch_impl'] = refuse
                first_arc(s, d)
                gain(s, d, 2.43, 100)
                s['gold'] = True
                advance(s, d, 3.22, 3.32, 3.48, 3.68, 3.88, 4.12)
                self.assertEqual(actions.count(E), 2)
                self.assertIsNone(d.rotation.tactics.relay)
                self.assertNotIn('蓬松度已增加', [x['reason'] for x in feedback(journal)])

    def test_no_launch_receipt_on_single_fluff_reading_or_a_stuck_dial(self):
        with jumping() as (s, d, journal, actions):
            first_arc(s, d)
            s['meters'][FLUFF] = 50
            advance(s, d, 2.72)
            s['meters'][FLUFF] = 0
            advance(s, d, 2.82, 3.05, 3.23, 3.44, 3.65, 3.85, 4.07)
            self.assertEqual(actions.count(E), 2)
            self.assertEqual([x['reason'] for x in feedback(journal)],
                             ['跃击转盘已出现', '未确认图标变化'])

    def test_controls_cancel_the_chain_even_when_a_fresh_full_circle_follows(self):
        for stop in ('guard', 'dodge', 'pending', 'manual', 'long_gap'):
            with self.subTest(stop=stop), jumping(50) as (s, d, _, actions):
                first_arc(s, d)
                gain(s, d, 2.43, 100)
                if stop == 'manual':
                    d.interrupt(3.)
                elif stop == 'long_gap':
                    d.interrupt(3.60, lost=True)
                else:
                    d.interrupt(3., defense=stop)
                s['gold'] = True
                advance(s, d, 3.72, 3.82, 3.92, 4.05, 4.30)
                self.assertEqual(actions.count(E), 2)

    def test_full_bar_never_replays_unchanged_e_or_credits_sugar_spend(self):
        with jumping(100) as (s, d, journal, actions):
            s['meters']['1505', 'sugar'] = 0
            s['gold'] = True
            advance(s, d, .82, 1., 1.18, 1.38, 1.62, 1.95, 2.25, 2.5)
            self.assertEqual(actions.count(E), 1)
            self.assertIsNone(d.rotation.tactics.relay)
            self.assertEqual([x['reason'] for x in feedback(journal)], ['未确认图标变化'])

    def test_full_reactor_and_full_fluff_on_arrival_allow_the_entry_attack_to_finish(self):
        with live_hud() as (s, d, _, actions), patch('rotation_driver.reactor_full', return_value=True):
            prepare_return(s, d, 4, 'bounce')
            s['meters'][FLUFF] = 100
            advance(s, d, .5, .6, .7, .85, 1.0, 1.16, 1.3)
            self.assertEqual(actions, [])
            advance(s, d, 1.50, 1.61, 1.72)
            self.assertEqual(actions, [E])


class FullCircle(TestCase):
    def test_full_ring_requires_its_own_shape_and_unique_pointer(self):
        ring = _dial(180, 0, 360)
        self.assertIsNone(bounce_prompt(ring))
        with jumping(50) as (s, d, _, actions):
            first_arc(s, d)
            gain(s, d, 2.43, 100)
            with patch('rotation_driver.bounce_prompt',
                       side_effect=lambda _, **kw: bounce_prompt(ring, **kw)):
                advance(s, d, 3.28, 3.39, 3.50)
            self.assertEqual(actions, [E]*3)
        self.assertIsNone(bounce_prompt(_dial(180), full=True))
        for y, x in ((345, 800), (424, 800)):
            bad = ring.copy()
            bad[y-9:y+9, x-9:x+9] = 255
            self.assertIsNone(bounce_prompt(bad, full=True))
        cv2.line(ring, (800,345), (800,280), (255,255,255), 4)
        self.assertIs(bounce_prompt(ring, full=True), False)
