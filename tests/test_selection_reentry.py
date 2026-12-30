"""Offline HUD / dispatch sequences for evidence, visits, defense and handoffs."""
import unittest
from unittest.mock import patch

from character_rotation import HOLD_A, HOLD_E
from combat_planner import AdaptiveRotation, SkillState
from team_workshop import free_rotation
from tests.test_character_rotation import SWAPS, battle_as
from tests.test_gravity_route import drive, live_hud
from tests.test_rotation_feedback import FRAME, tick_at

FREE = ('1004', '1003', '1013', '1505')
FEYS = ('1002', '1509', '1013', '1014')


def automatic(team=FREE):
    return AdaptiveRotation(SkillState(team, {}), automatic=True).configure(team, free_rotation(team))


def sample(r, now, slot, e=False, q=False, bars=None):
    r.observe_resource(now, slot, bars or {})
    r.state.record_icons(slot, now, e, q)
    return r.observe(now, slot, e, q)


def advance(row, at):
    s, driver, _, sent = row
    before = len(sent)
    tick_at(s, driver, at)
    return sent[before] if len(sent) > before else None


class BenchEvidence(unittest.TestCase):
    def test_unknown_retains_only_unexpired_observations_and_never_arms_a_cast(self):
        for lit in (False, True):
            with self.subTest(lit=lit):
                r = automatic()
                for t in (.5, .6):
                    r.state.record_icons(4, t, lit, lit)
                r.state.record_icons(4, 1.2, None, None)
                self.assertEqual(r.state.ready(4, 'Q', 1.3), lit)
                self.assertIs(r.state.icon(4, 'E', 1.3), lit)
                self.assertEqual(r._action(4, 'Q', 1.3, 3).evidence, 2 if lit else 0)
                self.assertIsNone(r.state.icon(4, 'Q', 4.61))
                self.assertTrue(r.state.ready(4, 'Q', 4.61))
        r = automatic()
        for t in (.1, .2):
            sample(r, t, 3)
        self.assertEqual([sample(r, t, 3, q=lit) for t, lit in
                          ((.3, True), (.4, None), (.5, True), (.6, True))][-2:], ['idle', 'Q'])

    def test_e_edges_retire_prepress_hud_and_incomplete_countdowns(self):
        for rid, key, bars in (('1003', 'E', {}), ('1001', HOLD_E, {'ammo': 0, 'charge': 100})):
            for uncertain in (False, True):
                with self.subTest(rid=rid, uncertain=uncertain):
                    r = automatic(('1004', rid, '1013', '1505'))
                    r.state.ends[2, 'E'] = 4.
                    for at in (4.4, 4.5, 4.6, 4.7, 4.8):
                        command = sample(r, at, 2, e=True, bars=bars)
                        if command == key:
                            break
                    self.assertEqual(command, key)
                    r.sent(at, key, uncertain=uncertain)
                    for mapping in (r.state.icons, r.state.ends, r.state.pending):
                        self.assertNotIn((2, 'E'), mapping)
                    self.assertEqual(r._action(2, 'E', at+.05, 2).evidence, 0)
                    self.assertFalse(r.confirmed)
                    self.assertIn('E', r.tried)

    def test_unplanned_handoff_cannot_sell_the_same_lit_e_twice(self):
        for rid, key, bars in (('1003', 'trial_E', {}), ('1001', HOLD_E, {'ammo': 17, 'charge': 100})):
            team = ('1004', rid, '1013', '1505')
            with self.subTest(rid=rid), battle_as(rid, team=team, slot=2, ready='E', bars=bars) as row:
                s, d, _, a = row
                r = d.rotation
                r.state.ends[2, 'E'] = .4
                for i in range(5, 20):
                    if a:
                        s['slot'] = 1
                        s['lit'].clear()
                    advance(row, i/10)
                    if r.slot == 1:
                        break
                self.assertEqual(a, [key])
                self.assertEqual(r.slot, 1)
                self.assertEqual(r._entry_offer(2, s['clock']).evidence, 0)
                self.assertFalse(r._entry_choices({2}, s['clock'])[0])

    def test_elapsed_countdown_beats_probe_budget_until_the_next_inspection(self):
        r = automatic()
        for t in (.7, .8, .9, 1.):
            command = sample(r, t, 2, e=True)
        self.assertEqual(command, 'E')
        r.sent(1., 'E')
        with patch('combat_planner.read_seconds', side_effect=[3.9, None, 3.8, None]):
            for t in (1.1, 1.2):
                confirmed = r.state.observe(FRAME, 2, t)
                sample(r, t, 2)
        self.assertEqual(confirmed, {'E'})
        r.confirm(1.2, 2, 'E', 1.)
        self.assertEqual(r.state.ends[2, 'E'], 5.)
        # Confirm a real handoff. Only the primary and this actor are available.
        r.exhausted.update((3, 4))
        for t in (1.5, 1.8):
            k = sample(r, t, 2)
            if k == 'tap':
                r.sent(t, k)
        self.assertEqual(k, '1')
        sample(r, 1.9, 1)
        sample(r, 2., 1)
        self.assertGreater(r.inspect_after[2], 8.2)
        self.assertFalse(r.state.ready(2, 'E', 4.99))
        self.assertEqual(r._entry_choices({2}, 8.2), ({2}, 'ready'))
        # A fresh but inconclusive visit must consume that old forecast.
        slot, switches = 1, []
        for i in range(82, 245):
            now = i/10
            k = sample(r, now, slot, None, None) if slot == 2 else sample(r, now, slot)
            if k and k != 'idle':
                r.sent(now, k)
                if k.isdigit():
                    switches.append((now, k))
                    slot = int(k)
                    if len(switches) == 3:
                        break
            if len(switches) == 2 and r.slot == 1:
                self.assertEqual(r._action(2,'E',now,2).evidence, 0)
                if now < r.inspect_after[2]:
                    self.assertFalse(r._entry_choices({2}, now)[0])
        self.assertEqual([k for _, k in switches], ['2', '1', '2'])
        self.assertGreaterEqual(switches[2][0], switches[1][0]+14.)
        r.state.record_icons(2, now+.1, False, False)
        self.assertFalse(r.score(2, 'E', now+.1))


class EntryOpportunity(unittest.TestCase):
    def test_gravity_short_visit_counts_the_decision_frame_only_on_verified_departure(self):
        with live_hud(FEYS) as row:
            s, d, _, _ = row
            s['meters']['1509', 'lance'] = s['meters']['1509', 'heavy'] = None
            s['lit'].clear()
            for i in range(10):
                cmd = advance(row, round(.50+i*.19, 2))
                if cmd in SWAPS:
                    self.assertNotIn(2, d.rotation.quiet_visits)
                    s['slot'] = int(cmd[-1])
            self.assertEqual(d.rotation.slot, 4)
            self.assertEqual(d.rotation.quiet_visits.get(2), (1, 2.21))

    def test_blocked_lit_e_cannot_erase_prior_backoff_or_excuse_an_empty_visit(self):
        for rid, bars in (('1016', {}), ('1502', {'gauge': 0}),
                          ('1002', {'ammo': 0, 'charge': 0})):
            with self.subTest(rid=rid):
                r = automatic(('1004', rid, '1013', '1505'))
                r.quiet_visits[2] = (1, 1.)
                for i in range(22):
                    now = 15+i/10
                    k = sample(r, now, 2, e=True, bars=bars)
                    if k and k.isdigit():
                        break
                    if k == 'tap':
                        r.sent(now, k)
                self.assertTrue(k and k.isdigit())
                for delta in (.1, .2):
                    sample(r, now+delta, int(k))
                self.assertEqual(r.quiet_visits.get(2), (2, now+.2))
                self.assertAlmostEqual(r._quiet_until(2, now+.3), now+16.2)
                r.state.record_icons(2, now+.35, False, True)
                self.assertFalse(r._quiet_until(2, now+.35))

    def test_unreadable_cost_or_possible_charge_does_not_count_as_empty(self):
        for charge in (None, 100):
            r = automatic(('1004', '1002', '1013', '1505'))
            for t in (.1, .2, .3, .4, .5, .6):
                k = sample(r, t, 2, e=True, bars={'ammo': 0, 'charge': charge})
                if k == HOLD_E:
                    break
            self.assertIsNone(r.dark_window)

    def test_immediate_defense_preserves_a_first_action_without_moving_entry_time(self):
        with battle_as('1013', slot=3, ready='', team=FREE) as row:
            s, d, _, a = row
            for t in (.5, .55):
                advance(row, t)
            for t, move in ((.58, 'pending'), (.82, 'dodge')):
                s['clock'] = t
                d.interrupt(t, defense=move)
            self.assertAlmostEqual(d.rotation.resume, .94)
            self.assertIsNone(advance(row, 1.18))
            advance(row, 1.34)
            self.assertEqual(a, ['attack'])
            self.assertEqual(d.rotation.entered, .55)
            for t in (1.5, 1.65, 1.8, 1.95, 2.1, 2.25):
                if advance(row, t) in SWAPS:
                    break
            self.assertIn(a[-1], SWAPS)
            self.assertEqual(a.count('attack'), 1)

    def test_first_gravity_job_gets_a_fresh_meter_pair_after_defense(self):
        with live_hud(FEYS) as row:
            s, d, _, a = row
            s['lit'] = {}
            for t in (.5, .6, .7):
                advance(row, t)
            self.assertEqual(a, ['trial_2'])
            s['slot'] = 2
            advance(row, .8)
            advance(row, .9)
            s['clock'] = .95
            d.interrupt(.95, defense='dodge')
            s['meters']['1509', 'lance'] = None
            advance(row, 1.48)
            advance(row, 1.58)
            self.assertEqual(a, ['trial_2'])
            s['meters']['1509', 'lance'] = 0
            self.assertIsNone(advance(row, 1.66))
            self.assertEqual(advance(row, 1.75), HOLD_A)
            self.assertEqual(d.rotation.entered, .9)


class Handoffs(unittest.TestCase):
    def test_retry_leaves_time_to_recheck_assist_q_without_extending_the_route(self):
        team = ('1001', '1003', '1013', '1505')
        for second in (True, None, False):
            with self.subTest(second=second), battle_as('1013', slot=3, team=team, ready='Q') as row:
                s, d, _, a = row
                for t in (.5, .6, .7, .8, .9, 1., 1.1, 1.25, 1.4, 1.55, 1.8, 2.1, 2.25):
                    if advance(row, t) == 'trial_Q':
                        s['lit'].clear()
                self.assertEqual(a, ['trial_Q', 'trial_4', 'trial_4'])
                s['slot'] = 4
                advance(row, 2.4)
                advance(row, 2.5)
                s['lit']['Q'] = True
                self.assertIsNone(advance(row, 2.58))
                s['lit']['Q'] = second
                self.assertEqual(advance(row, 2.66), 'trial_Q' if second else None)
                self.assertEqual(d.rotation.tactics.relay.until, 9.)
                self.assertNotIn(4, d.rotation.tactics.effects)
                if not second:
                    self.assertEqual(advance(row, 3.04), 'trial_1')

    def test_post_hold_unreadable_q_needs_two_new_bright_frames(self):
        with battle_as('1013', team=('1013', '1001', '1003', '1009'), ready='Q') as row:
            s, d, _, a = row
            for i in range(10, 50):
                if HOLD_E in a:
                    s['lit']['Q'] = None if i == 46 else True
                cmd = advance(row, i/20)
                if cmd == 'trial_Q':
                    s['lit'].clear()
                    if s['slot'] == 2:
                        break
                elif cmd == 'trial_2':
                    s['slot'] = 2
                    s['lit'] = {'E': True, 'Q': True}
                    s['meters'] = {('1001', 'ammo'): 0, ('1001', 'charge'): 100}
                elif cmd == HOLD_E:
                    s['meters']['1001', 'charge'] = 0
                    s['lit']['E'] = False
                elif cmd in SWAPS:
                    break
            self.assertEqual(a, ['trial_Q', 'trial_2', HOLD_E, 'trial_Q'])
            self.assertEqual(s['clock'], 2.4)
            self.assertNotIn('E', d.rotation.confirmed)

    def test_personal_field_distinguishes_a_failed_reload_from_an_unknown_meter(self):
        for rid, after in (('1001', 50), ('1002', 50), ('1001', None), ('1002', None)):
            with self.subTest(rid=rid, after=after), battle_as(rid, bars={'ammo': 17, 'charge': 50}) as row:
                s, d, _, a = row
                q_tick = None
                for i in range(5, 61):
                    cmd = advance(row, i/10)
                    if cmd == 'trial_E':
                        s['lit']['E'] = False
                        s['meters'][rid, 'ammo'] = 0
                    elif cmd == 'trial_Q':
                        q_tick = i
                        s['lit']['Q'] = False
                        s['meters'][rid, 'charge'] = after
                    if q_tick is not None and i == q_tick+2:
                        self.assertIsNotNone(d.rotation.tactics.burst)
                        self.assertAlmostEqual(d.rotation.tactics.burst.until, q_tick/10+3.)
                    if cmd in SWAPS:
                        break
                self.assertEqual(a.count('trial_Q'), 1)
                self.assertEqual(a.count('trial_E'), 1)
                self.assertIn(a[-1], SWAPS)
                if after is None:
                    self.assertGreaterEqual(s['clock'], q_tick/10+3.)
                else:
                    self.assertLessEqual(s['clock'], q_tick/10+1.)
                self.assertIsNone(d.rotation.tactics.burst)

    def test_a_dark_primary_is_not_an_authorized_skill_relay_but_can_regain_the_field(self):
        team = ('1004', '1003', '1502', '1505')
        with battle_as('1004', team=team) as row:
            s, d, _, a = row
            for i in range(5, 69):
                cmd = advance(row, i/10)
                if cmd in ('trial_E', 'trial_Q'):
                    s['lit'][cmd[-1]] = False
                elif cmd in SWAPS:
                    s['slot'] = int(cmd[-1])
                    s['lit'] = {'Q': s['slot'] == 4}
                    if s['slot'] == 1:
                        break
            self.assertEqual([k for k in a if k != 'attack'],
                             ['trial_Q', 'trial_E', 'trial_2', 'trial_3', 'trial_4', 'trial_Q', 'trial_1'])
            self.assertLess(s['clock'], d.rotation.tactics.effects[4][1])
            self.assertIsNone(d.rotation.tactics.relay)

    def test_prime_full_magazine_can_skip_load_and_still_verify_four_rounds(self):
        for dt in (.033, .1, .19, .2):
            with self.subTest(step=dt), live_hud(FEYS) as row:
                s, d, _, a = row
                route = d.rotation.gravity
                def tick(state, driver, at):
                    before = len(a)
                    tick_at(state, driver, at)
                    if a[before:] == [HOLD_A] and driver.rotation.cycle.job == 'prime':
                        s['meters']['1509', 'lance'] = s['meters']['1509', 'heavy'] = 100
                with patch('tests.test_gravity_route.tick_at', side_effect=tick):
                    visits = drive(row, dt)
                self.assertEqual([seq for rid, seq in visits if rid == '1509'], ['L', 'EAAAAQ'])
                self.assertEqual([seq for rid, seq in visits if rid == '1013'], ['EQ'])
                self.assertEqual(route.rounds_verified, 4)
                self.assertTrue(route.complete)
