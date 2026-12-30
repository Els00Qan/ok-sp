"""Only an observed stopped challenge timer can extend F recovery."""
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from execution_prompt import ExecutionPause
from tests.test_character_rotation import battle_as
from tests.test_execute_prompt33 import blank
from tests.test_main_execution import own, step


def timer(tick=0):
    frame = blank()
    # Synthetic digits. The clock symbol is tested independently.
    digits = frame[111:126, 653:677]
    digits[:, tick % 4::4] = 255
    return frame


class ClockRecovery(TestCase):
    def setUp(self):
        for name, value in (('hotel.score', .9), ('rotation_driver.resolve_interaction_key', 'F')):
            p = patch(name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def pause(self):
        p = ExecutionPause(1, 1., 17)
        for i in range(6):
            result = p.observe(timer(), 1.1 + i*.1, 1)
        self.assertEqual(result, 'paused')
        return p

    def test_only_a_real_stationary_clock_extends_the_cut(self):
        frozen = timer()
        with patch('hotel.score', return_value=.30):
            self.assertIsNone(ExecutionPause.digits(frozen))
        for bad in (None, blank(), frozen[1:], frozen.astype(float)):
            self.assertIsNone(ExecutionPause.digits(bad))
        for static in (True, False):
            p = ExecutionPause(1, 1., None)
            for i in range(1, 14):
                result = p.observe(blank() if static else timer(i), 1+i*.1, 1)
                self.assertNotEqual(result, 'paused')
            self.assertEqual(result, '')
        p = ExecutionPause(1, 1., 17)
        p.observe(frozen, 1.2, 1)
        for _ in range(9):
            self.assertEqual(p.observe(frozen, 1.2, 1), 'checking')
        self.assertEqual(p.observe(frozen, 1.9, 1), 'checking')

    def test_one_late_tick_a_flash_and_a_gap_do_not_end_a_cut(self):
        p = self.pause()
        for t, digit in ((1.7, 1), (1.8, 1), (1.9, 2), (2., 1), (2.1, 1)):
            self.assertEqual(p.observe(timer(digit), t, 1), 'paused')
        self.assertEqual(p.observe(blank(), 2.2, None), 'paused')
        self.assertEqual(p.observe(timer(1), 2.3, 1), 'paused')
        self.assertEqual(p.observe(timer(2), 2.4, 1), 'paused')
        self.assertEqual(p.observe(timer(3), 2.5, 1), 'resumed')
        self.assertEqual(self.pause().observe(timer(), 1.7, 2), '')
        self.assertEqual(self.pause().observe(timer(), 4.81, 1), '')

    def execute(self, row, paid=False):
        r = own(row, ready='E')
        r.gravity = None
        if paid:
            r.tried.add('E')
            r.confirmed.add('E')
            r.delivered_at['E'] = .52
            r.cycle.count = r.tactics.shots = 3
        self.assertEqual(step(row, 1.), [])
        self.assertEqual(step(row, 1.07), ['F'])
        for i in range(1, 31):
            self.assertEqual(step(row, 1.07+i/10, frame=timer()), [])
        self.assertEqual(row[3], ['F'])
        self.assertEqual(step(row, 4.17, frame=timer(1)), [])
        self.assertEqual(step(row, 4.27, frame=timer(2)), [])
        return r

    def test_e_does_not_fire_during_f_even_if_the_glyph_stays_bright(self):
        with battle_as('1001', bars={'ammo': 17, 'charge': 33}) as row:
            self.execute(row)
            for t in (4.37, 4.47, 4.57):
                step(row, t, frame=timer())
                if len(row[3]) > 1:
                    break
            self.assertEqual(row[3], ['F', 'trial_E'])

    def test_paid_volley_can_start_again_only_on_new_ammo_after_f(self):
        for rid in ('1001', '1002'):
            with self.subTest(rid=rid), battle_as(rid, bars={'ammo': 17, 'charge': 93}) as row:
                r = self.execute(row, paid=True)
                s, d, _, actions = row
                for t, amt in ((4.37, 17), (4.47, 33), (4.57, 17), (4.67, 33)):
                    s['meters'][rid, 'ammo'] = amt
                    self.assertEqual(step(row, t, frame=timer()), [])
                for t in (4.77, 4.87, 4.97):
                    step(row, t, frame=timer())
                    if len(actions) > 1:
                        break
                self.assertEqual(actions, ['F', 'trial_E'])
                self.assertIsNone(d.execution_pause)
                self.assertIsNone(r.cycle.execution_refill)
                self.assertEqual(r.cycle.count, 1)

    def test_no_rearm_on_unpaid_failed_or_interrupted_e(self):
        for case in ('dim', 'failed', 'uncertain', 'charge', 'other', 'unpaid',
                     'expired', 'manual', 'guard', 'same', 'missing'):
            with self.subTest(case=case), battle_as('1001', bars=dict(ammo=17, charge=93)) as row:
                s, d, _, _ = row
                r = own(row, ready='E')
                r.tried = {'E'}
                r.delivered_at['E'] = .55
                r.confirmed = {'E'}
                r.cycle.count = r.tactics.shots = 3
                r.cycle.execution_refill = (3., None if case == 'missing' else 17)
                r.cycle.stable = {'ammo': 17 if case == 'same' else 50}
                if case == 'failed':
                    r.failed_skills['E'] = 1
                if case == 'uncertain':
                    r.state.uncertain.add((1, 'E'))
                if case == 'dim':
                    r.tactics.shots = 0
                if case == 'charge':
                    r.cycle.charge_attempted = True
                if case == 'other':
                    r.cycle.actor = 2
                if case == 'unpaid':
                    r.confirmed.clear()
                if case in ('manual', 'guard'):
                    d.interrupt(3.05, defense='guard' if case == 'guard' else '')
                r._rearm(4.6 if case == 'expired' else 3.4, 1)
                self.assertIn('E', r.tried)

    def test_guard_and_handoff_cancel_the_timer_review(self):
        for reason in ('guard', 'dodge', 'manual', 'reset'):
            with self.subTest(reason=reason), battle_as('1001') as row:
                own(row)
                step(row, 1.)
                self.assertEqual(step(row, 1.07), ['F'])
                for i in range(1, 9):
                    step(row, 1.07+i/10, frame=timer())
                d = row[1]
                self.assertTrue(d.execution_pause.frozen)
                if reason == 'reset':
                    d.reset()
                elif reason == 'manual':
                    d.interrupt(2.)
                else:
                    step(row, 2., frame=timer(), move=reason)
                self.assertIsNone(d.execution_pause)
                self.assertEqual(row[3], ['F'])

    def test_two_confirmed_rounds_can_offer_f_only_after_a5_has_recovered(self):
        with battle_as('1001', bars=dict(ammo=17, charge=93)) as row:
            r = own(row, ready='E')
            r.gravity = None
            r.tried.add('E')
            r.confirmed.add('E')
            r.delivered_at['E'] = .56
            r.cycle.count = r.tactics.shots = 2
            r.tactics.follow_until = 2.18
            r.cycle.reload_at = .90
            r.cycle.reload_from = 33
            r.cycle.recover_until = 1.18
            for t in (1., 1.08, 1.14, 1.20):
                self.assertEqual(step(row, t), [])
            self.assertTrue(r.volley_open(1.27))
            self.assertEqual(step(row, 1.27), ['F'])
            self.assertEqual(row[3], ['F'])

    def test_unfinished_actions_never_yield_to_a_speculative_f(self):
        with battle_as('1001', bars=dict(ammo=17, charge=93)) as row:
            r = own(row)
            c = r.cycle
            c.bars = c.stable = dict(ammo=17, charge=93)
            r.tried.add('E')
            r.confirmed.add('E')
            r.delivered_at['E'] = .56
            c.count = r.tactics.shots = 2
            c.reload_at = .90
            c.recover_until = 1.18
            self.assertTrue(r.execution_between_shots(1.32, 1))
            for target, field, value in (
                    (c, 'count', 1), (c, 'reload_at', .35), (c, 'reload_at', None),
                    (c, 'cancelled', True), (c, 'charge_attempted', True),
                    (c, 'recover_until', 2.), (c, 'job', 'volley'), (c, 'stable', {}),
                    (c, 'bars', {'charge': 100}), (c, 'bars', {'charge': None}),
                    (r, 'dispatched', (1, 'E', .56)), (r, 'confirmed', set())):
                with self.subTest(field=field), patch.object(target, field, value):
                    self.assertFalse(r.execution_between_shots(1.32, 1))
            self.assertFalse(r.execution_between_shots(1.32, 3))
            self.assertFalse(r.execution_between_shots(2.2, 1))
