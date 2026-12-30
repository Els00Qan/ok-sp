"""Swiftflash's charged arrow. Simulated clock, HUD readings and input edges only."""
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_A, HOLD_E
from tests.test_character_rotation import SWAPS, battle_as
from tests.test_combat_commitment import arm
from tests.test_gravity_route import live_hud, prepare_return
from tests.test_main_execution import step
from tests.test_rotation_feedback import tick_at


class DeliveryReceipt(TestCase):
    def test_late_arrow_protects_against_ready_e_until_a_fresh_unlit_pair(self):
        with battle_as('1013', slot=3, ready='E') as row, \
                patch('rotation_driver.joint_delivery', return_value=100) as seal:
            s, d, journal, actions = row
            start = arm(row)
            c = d.rotation.cycle
            # The second visit still showed the lit crest at +1.469 s.
            for dt in (.22, .44, .645, .687, .793, .968, 1.132, 1.314, 1.393, 1.469, 1.516):
                tick_at(s, d, start+dt)
            self.assertEqual(actions, [HOLD_A])
            self.assertFalse(c.held)
            self.assertFalse(c.letter_spent)
            self.assertEqual([r['held_ms'] for r in journal.snapshot()
                              if r['kind'] == 'rotation_release'], [687])
            for dt, reading in ((1.56, 0), (1.64, None), (1.72, 0), (1.80, 100), (1.88, 0)):
                seal.return_value = reading
                tick_at(s, d, start+dt)
                self.assertFalse(c.letter_spent)
                self.assertEqual(actions, [HOLD_A])
            tick_at(s, d, start+1.96)
            self.assertTrue(c.letter_spent)
            tick_at(s, d, start+2.04)
            self.assertEqual(actions, [HOLD_A, 'trial_E'])
            self.assertEqual([(e['before'], e['after']) for e in journal.snapshot()
                              if e.get('letter_spent') is True], [(100, 0)])

    def test_wings_into_arrow_survives_brief_hud_losses_without_rearming(self):
        with live_hud() as row, patch('rotation_driver.joint_delivery', return_value=0) as seal:
            s, d, journal, actions = row
            prepare_return(s, d, 3, 'delivery')
            first = arm(row)
            self.assertEqual(actions, ['trial_E'])
            s['delivery'] = True
            for i in range(1, 35):
                tick_at(s, d, first+i*.05)
                if actions[-1] == HOLD_E:
                    s['delivery'] = s['lit']['E'] = False
                    seal.return_value = 100
                if actions[-1] == HOLD_A:
                    break
            start = s['clock']
            self.assertEqual(actions, ['trial_E', HOLD_E, HOLD_A])
            self.assertEqual([e['reason'] for e in journal.snapshot() if e['kind'] == 'skill_feedback'],
                             ['多线送递已亮起', '联合送递已亮起'])
            for dt in (.20, .40, .60, .688, .718):
                tick_at(s, d, start+dt)
            c = d.rotation.cycle
            deadline = c.release_until
            # Three brief HUD gaps while drawing the bow on the first visit.
            for gap, good in (((.767, .807, .849, .891, .924), (.977,)),
                              ((1.022, 1.064), (1.108, 1.146, 1.188)),
                              ((1.231, 1.274), (1.315, 1.358, 1.402, 1.452, 1.505, 1.56))):
                for dt in gap:
                    s['clock'] = start+dt
                    d.interrupt(s['clock'], lost=True)
                    self.assertEqual(c.stable, {})
                for dt in good:
                    tick_at(s, d, start+dt)
            self.assertEqual(actions, ['trial_E', HOLD_E, HOLD_A])
            self.assertEqual(c.release_until, deadline)
            seal.return_value = 0
            tick_at(s, d, start+1.65)
            d.interrupt(start+1.68, lost=True)
            tick_at(s, d, start+1.74)
            self.assertFalse(c.letter_spent)
            for dt in (1.80, 1.86, 1.92):
                tick_at(s, d, start+dt)
            self.assertTrue(c.letter_spent)
            self.assertEqual(actions, ['trial_E', HOLD_E, HOLD_A, 'trial_Q'])

    def test_timeout_yields_without_replay_or_late_credit(self):
        for reading in (None, 100):
            with self.subTest(reading=reading), battle_as('1013', ready='') as row, \
                    patch('rotation_driver.joint_delivery', return_value=100) as seal:
                s, d, journal, actions = row
                start = arm(row)
                seal.return_value = reading
                for i in range(1, 61):
                    tick_at(s, d, start+i*.05)
                    if actions[-1] in SWAPS:
                        break
                self.assertIn(actions[-1], SWAPS)
                self.assertGreater(i*.05, 1.56)
                self.assertEqual(actions[:-1], [HOLD_A])
                self.assertEqual([e.get('after') for e in journal.snapshot()
                                  if e.get('letter_spent') is False], [reading])
                seal.return_value = 0
                for dt in (.05, .10):
                    tick_at(s, d, start+i*.05+dt)
                self.assertFalse(d.rotation.cycle.letter_spent)

    def test_defense_and_manual_cancel_receipt_even_after_an_intervening_gap(self):
        for mode in ('guard', 'dodge', 'pending', 'manual'):
            with self.subTest(mode=mode), battle_as('1013', ready='Q') as row, \
                    patch('rotation_driver.joint_delivery', return_value=100) as seal:
                s, d, _, actions = row
                start = arm(row)
                for dt in (.22, .44, .69, .78):
                    tick_at(s, d, start+dt)
                d.interrupt(start+.80, lost=True)
                with patch('rotation_driver.down', return_value=mode == 'manual'):
                    step(row, start+.86, move=mode if mode in ('guard', 'dodge') else '',
                         pending=mode == 'pending')
                self.assertFalse(d.rotation.cycle.release_until)
                self.assertEqual(actions, [HOLD_A])
                seal.return_value = 0
                for dt in (1., 1.10, 1.23, 1.30, 1.40):
                    tick_at(s, d, start+dt)
                self.assertFalse(d.rotation.cycle.letter_spent)
                self.assertEqual(actions.count(HOLD_A), 1)

    def test_a_rejected_hold_does_not_own_a_later_empty_seal(self):
        with battle_as('1013', ready='') as row, \
                patch('rotation_driver.joint_delivery', return_value=100) as seal:
            s, d, _, actions = row
            s['dispatch_impl'] = lambda *_: False
            for i in range(10, 27):
                tick_at(s, d, i/20)
                if actions:
                    break
            self.assertEqual(actions, [HOLD_A])
            seal.return_value = 0
            for dt in (.2, .3, .4):
                tick_at(s, d, i/20+dt)
            self.assertFalse(d.rotation.cycle.letter_spent)

    def test_a_truncated_press_or_lost_owner_cannot_claim_an_empty_crest(self):
        for mode in ('watchdog', 'owner', 'long_gap'):
            with self.subTest(mode=mode), battle_as('1013', ready='Q') as row, \
                    patch('rotation_driver.joint_delivery', return_value=100) as seal:
                s, d, journal, actions = row
                start = arm(row)
                if mode == 'watchdog':
                    # The next image arrives after the timer, but up was early.
                    d.auto_edge.released_at = start+.30
                    tick_at(s, d, start+.71)
                elif mode == 'owner':
                    s['slot'] = 2
                    tick_at(s, d, start+.30)
                    s['slot'] = 1
                else:
                    tick_at(s, d, start+.71)
                    d.interrupt(start+1.40, lost=True)
                self.assertFalse(d.rotation.cycle.held)
                seal.return_value = 0
                for dt in (1.50, 1.60, 1.70):
                    tick_at(s, d, start+dt)
                self.assertFalse(d.rotation.cycle.letter_spent)
                self.assertFalse(any(e.get('letter_spent') for e in journal.snapshot()))
                self.assertEqual(actions.count(HOLD_A), 1)
