"""Automatic rotation with delayed HUD updates. All inputs go to a fake sink."""
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_A, HOLD_E
from tests.test_character_rotation import SWAPS, battle_as
from tests.test_combat_commitment import arm
from tests.test_gravity_route import PARTY, advance, live_hud, prepare_return
from tests.test_rotation_feedback import tick_at

E, Q, A = 'trial_E', 'trial_Q', 'attack'


def send(row, stamp):
    state, director, _, actions = row
    before = len(actions)
    tick_at(state, director, stamp)
    return actions[-1] if len(actions) != before else None


class LoadingAfterGap(TestCase):
    def test_reset_inherits_no_review_or_authority_to_retry(self):
        with battle_as('1509', bars={'lance': 0, 'heavy': 0}, ready='E') as row:
            s, d, _, actions = row
            gap = arm(row)+.05
            s['slot'] = None
            send(row, gap)
            self.assertEqual(d.hold_gap_at, gap)
            d.reset()
            self.assertIsNone(getattr(d, 'hold_gap_at', None))
            self.assertIsNone(d.hold_review)
            self.assertEqual(actions, [HOLD_A])

    def test_defense_during_both_review_phases_may_request_one_new_empty_load(self):
        for phase in ('checking', 'confirmed'):
            for mode in ('dodge', 'pending', 'wrong', 'partial', 'unknown', 'aiming', 'manual',
                         'late', 'anonymous', 'guard'):
                with self.subTest(phase=phase, mode=mode), battle_as(
                        '1509', bars={'lance': 0, 'heavy': 0}, ready='E') as row:
                    s, d, _, actions = row
                    c = d.rotation.cycle
                    gap = arm(row)+.05
                    s['slot'] = None
                    send(row, gap)
                    self.assertIsNotNone(d.hold_review)
                    self.assertFalse(c.held)
                    s['slot'] = 1
                    stamp = gap+.07
                    if phase == 'confirmed':
                        for i in range(1, 9):
                            send(row, gap+i*.05)
                            if c.load_after_gap:
                                break
                        self.assertTrue(c.load_after_gap)
                        stamp = s['clock']+.02
                    if mode == 'late':
                        stamp = gap+1.10
                    if mode == 'manual':
                        d.interrupt(stamp-.01)
                    if mode in ('pending', 'wrong'):
                        d.interrupt(stamp, defense='pending', warning_id=7)
                        self.assertFalse(c.held)
                        stamp += .06
                    s['clock'] = stamp
                    warning = {'wrong': 8, 'anonymous': None}.get(mode, 7)
                    move = 'guard' if mode in ('guard', 'anonymous') else 'dodge'
                    d.interrupt(stamp, defense=move, warning_id=warning)
                    self.assertEqual(actions, [HOLD_A])
                    s['meters']['1509', 'lance'] = {'partial': 33, 'unknown': None}.get(mode, 0)
                    s['sight'] = mode == 'aiming'
                    for i in range(1, 26):
                        key = send(row, stamp+i*.05)
                        if key == HOLD_A or key in SWAPS:
                            break
                    permitted = mode in ('dodge', 'pending', 'guard')
                    self.assertEqual(actions.count(HOLD_A), 1+permitted)
                    if permitted:
                        self.assertGreaterEqual(s['clock']-stamp, .35)
                        self.assertTrue(c.load_retried)
                        s['clock'] += .03
                        d.interrupt(s['clock'], defense='guard', warning_id=9)
                        self.assertFalse(c.held)
                        start = s['clock']
                        for i in range(1, 25):
                            if send(row, start+i*.05) in SWAPS:
                                break
                        self.assertEqual(actions.count(HOLD_A), 2)


class CannonTimings(TestCase):
    def test_delayed_tip_and_receipt_use_four_real_rounds_or_leave_boundedly(self):
        for case in ('tip', 'closing', 'both', 'obscured', 'unpaid', 'jump', 'prepaid',
                     'glare', 'after_click', 'lost_after_three', 'unchanged', 'last_flash'):
            with self.subTest(case=case), live_hud() as row:
                s, d, _, actions = row
                prepare_return(s, d, 2, 'fire')
                s['sight'] = False
                s['meters']['1509', 'lance'] = {'prepaid': 33, 'unchanged': 67}.get(case, 100)
                s['meters']['1509', 'heavy'] = 0 if case in ('prepaid', 'tip', 'both', 'after_click') else 100
                start = last = None
                for i in range(10, 230):
                    if start and i-start >= 7 and not last:
                        s['sight'] = True
                        if case == 'prepaid':
                            s['meters']['1509', 'lance'] = 0
                        elif case != 'after_click':
                            s['meters']['1509', 'heavy'] = None if case == 'obscured' else 100
                    if last:
                        n = actions.count(A)
                        s['sight'] = n < 4
                        s['meters']['1509', 'lance'] = (100, 67, 33, 0, 0)[n]
                        if case == 'after_click' and i-last >= 3:
                            s['meters']['1509', 'heavy'] = 100
                        if case == 'unchanged':
                            s['meters']['1509', 'lance'] = 67
                        if case == 'lost_after_three' and n == 3:
                            s['sight'] = False
                        if case == 'jump':
                            s['meters']['1509', 'lance'] = s['meters']['1509', 'heavy'] = 0
                        if case == 'glare' and n == 3:
                            # Two perfectly legal false-empty readings in recoil.
                            s['meters']['1509', 'heavy'] = 0 if i-last < 16 else 100
                        if n == 4 and case == 'last_flash':
                            s['meters']['1509', 'heavy'] = 0 if i-last < 16 else 100
                            s['sight'] = i-last < 16
                        elif n == 4 and case != 'unpaid':
                            delay = 25 if case in ('closing', 'both') else 3
                            if i-last >= delay:
                                s['meters']['1509', 'heavy'] = 0
                    key = send(row, i/20)
                    if key == E:
                        start = i
                    elif key == A:
                        self.assertTrue(s['sight'])
                        self.assertLessEqual(actions.count(A), 4)
                        last = i
                    elif key == Q or key in SWAPS:
                        break
                c = d.rotation.cycle
                self.assertEqual(actions.count(E), 1)
                self.assertLess(i-start, 190)
                self.assertFalse(c.fire_until)
                if case in ('tip', 'closing', 'both', 'glare', 'after_click'):
                    self.assertEqual(actions, [E]+[A]*4+[Q])
                    self.assertEqual((c.rounds_verified, d.rotation.gravity.rounds_verified), (4, 4))
                elif case == 'prepaid':
                    self.assertEqual(actions, [E, Q])
                    self.assertEqual(c.rounds_verified, 0)
                    self.assertLess(i-start, 40)
                else:
                    self.assertEqual(actions.count(A), {'obscured': 0, 'jump': 1, 'unpaid': 4,
                                                         'unchanged': 2, 'lost_after_three': 3,
                                                         'last_flash': 4}[case])
                    self.assertEqual(c.rounds_verified, 3 if case in ('unpaid', 'lost_after_three', 'last_flash') else 0)
                    self.assertNotEqual(d.rotation.gravity.rounds_verified, 4)
                    if case in ('lost_after_three', 'last_flash'):
                        self.assertNotIn(Q, actions)

    def test_no_extension_or_new_credit_when_sight_is_missing_or_heavy_is_unknown(self):
        with battle_as('1509', bars={'lance': 100, 'heavy': 0}) as row:
            s, d, _, actions = row
            s['sight'] = False
            limit = None
            for i in range(10, 190):
                if E in actions:
                    s['sight'] = i % 2 == 1
                    s['meters']['1509', 'heavy'] = None
                key = send(row, i/20)
                if key == E:
                    limit = d.rotation.cycle.fire_until
                if key in SWAPS or key == Q:
                    break
            self.assertLess(i/20, limit)
            self.assertEqual(actions, [E, Q])
            self.assertEqual(d.rotation.cycle.rounds_verified, 0)


class SwiftflashTimings(TestCase):
    def test_wait_for_wings_and_late_seal_before_q_or_swap(self):
        for q in (False, True):
            for mode in ('late_wings', 'late_joint', 'both', 'no_wings', 'flash', 'guard'):
                with self.subTest(q=q, mode=mode), live_hud() as row, \
                        patch('rotation_driver.joint_delivery', return_value=0) as seal:
                    s, d, _, actions = row
                    prepare_return(s, d, 3, 'delivery')
                    s['lit']['Q'] = q
                    wings = joint = None
                    for i in range(10, 125):
                        if wings and i >= wings and mode != 'no_wings' and not joint:
                            s['delivery'] = True
                        if joint and i >= joint:
                            seal.return_value = 100 if mode != 'flash' or i == joint else 0
                        key = send(row, i/20)
                        if key == E:
                            wings = i+(11 if mode in ('late_wings', 'both') else 3)
                        elif key == HOLD_E:
                            s['delivery'] = s['lit']['E'] = False
                            joint = i+(29 if mode in ('late_joint', 'both', 'flash') else 19)
                            if mode == 'guard':
                                d.interrupt(i/20+.02, defense='guard')
                                self.assertFalse(d.rotation.cycle.held)
                                joint = 999
                        elif key == HOLD_A:
                            self.assertGreater(i, joint)
                            joint = 999
                            seal.return_value = 0
                        elif key == Q or key in SWAPS:
                            break
                    self.assertIn(actions[-1], {Q} if q else SWAPS)
                    expected = [E] if mode == 'no_wings' else [E, HOLD_E]
                    if mode in ('late_wings', 'late_joint', 'both'):
                        expected.append(HOLD_A)
                    self.assertEqual(actions[:-1], expected)
                    self.assertLess(i/20, 5.4)


class DetectiveTimings(TestCase):
    def test_two_empty_shots_one_reload_late_third_and_gravity(self):
        for rid in ('1001', '1002'):
            for mode in ('late_e', 'late_ammo', 'both', 'still_empty', 'still_dark', 'flicker'):
                with self.subTest(rid=rid, mode=mode), live_hud((rid, *PARTY[1:])) as row:
                    s, d, j, actions = row
                    prepare_return(s, d, 1, 'volley')
                    s['meters'][rid, 'ammo'] = 100 if mode in ('late_e', 'still_dark', 'flicker') else 33
                    refill = full = None
                    for i in range(10, 100):
                        if refill and i == refill and mode != 'still_empty':
                            s['meters'][rid, 'ammo'] = 50
                        if full:
                            s['lit']['E'] = mode != 'still_dark' and i >= full
                            if mode == 'flicker':
                                s['meters'][rid, 'charge'] = 100 if i % 2 else None
                        key = send(row, i/20)
                        if key == E:
                            n = actions.count(E)
                            self.assertLessEqual(n, 3)
                            self.assertIsNotNone(d.meter_at_cast)
                            s['meters'][rid, 'ammo'] = round((round(.06*s['meters'][rid, 'ammo'])-1)*100/6)
                            if n == 3:
                                s['meters'][rid, 'charge'] = 100
                                full = i+(4 if mode == 'late_ammo' else 18)
                        elif key == A:
                            refill = i+7
                        elif key == HOLD_E:
                            self.assertGreater(i, full)
                            s['meters'][rid, 'charge'] = 0
                        elif key in SWAPS:
                            break
                    self.assertIn(actions[-1], SWAPS)
                    expected = [E, E]
                    if mode in ('late_ammo', 'both', 'still_empty'):
                        expected.append(A)
                    if mode != 'still_empty':
                        expected.append(E)
                    if mode in ('late_e', 'late_ammo', 'both'):
                        expected.append(HOLD_E)
                    self.assertEqual(actions[:-1], expected)
                    paid = [x for x in j.snapshot() if x['kind'] == 'skill_feedback'
                            and x.get('reason') == '资源条连续下降']
                    self.assertEqual(len(paid), expected.count(E))

    def test_generic_a5_refill_on_cast_frame_needs_a_fresh_cost_pair(self):
        for rid in ('1001', '1002'):
            with self.subTest(rid=rid), battle_as(rid, bars={'ammo': 50, 'charge': 20}) as row:
                s, d, j, actions = row
                refill = None
                for i in range(10, 73):
                    if i == refill:
                        s['meters'][rid, 'ammo'] = 83
                    key = send(row, i/20)
                    if key == E:
                        n = actions.count(E)
                        self.assertIsNotNone(d.meter_at_cast)
                        s['meters'][rid, 'ammo'] = (33, 17, 67)[n-1]
                    elif key == A and not refill:
                        refill = i+5
                    elif key == Q or key in SWAPS:
                        break
                self.assertEqual(actions[:4], [E, E, A, E])
                self.assertEqual(actions.count(E), 3)
                self.assertEqual([(x['before'], x['after']) for x in j.snapshot()
                                  if x['kind'] == 'skill_feedback' and x['key'] == 'E'],
                                 [(50, 33), (33, 17), (83, 67)])


class JumpTimings(TestCase):
    def test_one_dial_cannot_authorize_twice_and_an_isolated_glint_is_not_a_dial_pair(self):
        with live_hud() as (s, d, _, actions):
            prepare_return(s, d, 4, 'bounce')
            advance(s, d, .5, .6, .7)
            s['dial'] = None
            advance(s, d, 1.0, 1.15)
            s['dial'] = True
            advance(s, d, 1.25)
            self.assertEqual(actions, [E])
            s['dial'] = False
            advance(s, d, 1.30, 1.35, 1.40)
            s['dial'] = True
            advance(s, d, 1.45)
            self.assertEqual(actions, [E, E])
            advance(s, d, 1.50, 1.55, 1.60, 1.77, 1.99)
            self.assertEqual(actions, [E, E])
