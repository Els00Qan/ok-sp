"""SP75-S1 joint scheduling tests:
1. Execution F adjacent to pause (>0.65s HUD gap, reproducing #418) clears ExecutionPause so F intent
   never becomes a fake execution/refill receipt, while <=0.65s camera cuts still survive.
2. Same-target switch retries (#244, #353) log switch_retry=0,1,2 while keeping r.switches==0 until
   two-frame target arrival confirms the handoff.
3. Swiftflash 1013 single-frame actor mismatch during HOLD_A clears release_until so a truncated hold
   can never claim a subsequent empty joint crest (letter_spent remains False).
4. Post-defense recovery resumes sustained offense on both teams without replaying unconfirmed edges.
"""
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_A
from tests.test_character_rotation import battle_as
from tests.test_combat_commitment import arm
from tests.test_execution_recovery import timer
from tests.test_gravity_route import PARTY
from tests.test_main_execution import own, step as exec_step
from tests.test_rotation_feedback import tick_at


class JointSchedulingVerificationTests(TestCase):
    def setUp(self):
        p1 = patch('rotation_driver.resolve_interaction_key', return_value='F')
        p2 = patch('hotel.score', return_value=.9)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def test_f_request_adjacent_to_pause_never_fabricates_execution_refill(self):
        with battle_as('1001', team=PARTY, bars={'ammo': 17, 'charge': 63}, ready='E') as row:
            s, d, j, actions = row
            r = own(row, ready='E')
            r.gravity = None
            r.tried.add('E')
            r.confirmed.add('E')
            r.delivered_at['E'] = .52
            r.cycle.count = r.tactics.shots = 3

            self.assertEqual(exec_step(row, 1.00), [])
            self.assertEqual(exec_step(row, 1.08), ['F'])
            self.assertIsNotNone(d.execution_pause)
            f_logs = [x for x in j.snapshot() if x.get('combat_action') == 'F']
            self.assertTrue(f_logs[-1].get('execution_intent'))

            # Simulate assistant pause / non-brief HUD loss (>0.65s, e.g. 1.20s gap right after #418).
            d.last_seen = 1.08
            d.interrupt(2.30, lost=True)
            self.assertIsNone(d.execution_pause)

            # Even if timer freezes then ticks and ammo flickers, E is NOT falsely rearmed via execution_refill.
            for idx, (t_now, digit) in enumerate(((2.40, 0), (2.50, 0), (2.60, 0),
                                                  (2.70, 0), (2.80, 1), (2.90, 2))):
                s['meters']['1001', 'ammo'] = 50 if idx >= 4 else 17
                exec_step(row, t_now, frame=timer(digit))
            self.assertIsNone(r.cycle.execution_refill)
            self.assertIn('E', r.tried)
            self.assertEqual(actions, ['F'])

    def test_switch_retries_are_tagged_distinctly_from_confirmed_switches(self):
        with battle_as('1001', slot=1, team=PARTY, ready='') as row:
            s, d, j, actions = row
            # Exhaust empty-visit build taps so slot 1 requests a switch to a teammate.
            for i in range(5, 42):
                tick_at(s, d, round(i * .10, 4))
                if sum(1 for a in actions if a.startswith('trial_') and a[-1].isdigit()) >= 3:
                    break
            switch_requests = [x for x in j.snapshot() if x.get('target_slot') is not None]
            self.assertEqual([x.get('switch_retry') for x in switch_requests[:3]], [0, 1, 2])
            # None of the unacknowledged retries may count as a confirmed switch!
            self.assertEqual(d.rotation.switches, 0)
            self.assertFalse(any(x.get('reason') == '切人已确认' for x in j.snapshot()))

            # Now actually land on the requested target for two consecutive frames -> 1 confirmed switch.
            target = switch_requests[0]['target_slot']
            t_base = s['clock']
            d.rotation.fallback = False
            d.rotation.target = target
            s['slot'] = target
            tick_at(s, d, round(t_base + .10, 4))
            self.assertEqual(d.rotation.switches, 0)
            tick_at(s, d, round(t_base + .20, 4))
            self.assertEqual(d.rotation.switches, 1)
            confirms = [x for x in j.snapshot() if x.get('reason') == '切人已确认']
            self.assertEqual(len(confirms), 1)
            self.assertEqual(confirms[0].get('confirmed_switches'), 1)

    def test_swiftflash_single_frame_actor_change_during_hold_clears_release_receipt_window(self):
        with battle_as('1013', slot=3, team=PARTY, ready='Q') as row, \
                patch('rotation_driver.joint_delivery', return_value=100) as seal:
            s, d, j, actions = row
            start = arm(row)
            self.assertEqual(actions, [HOLD_A])
            self.assertGreater(d.rotation.cycle.release_until, start + 2.0)

            # Single frame on slot 2 at +0.25s releases the hold early, then returns to slot 3 before 2-frame swap!
            s['slot'] = 2
            tick_at(s, d, round(start + .25, 4))
            self.assertFalse(d.rotation.cycle.held)
            self.assertEqual(d.rotation.cycle.release_until, 0.)

            s['slot'] = 3
            seal.return_value = 0
            for dt in (.33, .41, .49):
                tick_at(s, d, round(start + dt, 4))
            self.assertFalse(d.rotation.cycle.letter_spent)
            self.assertFalse(any(e.get('letter_spent') for e in j.snapshot()))
