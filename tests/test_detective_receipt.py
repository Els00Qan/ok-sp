"""Detective receipts through Director.tick, with a fake HUD, clock and input sink."""
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_E
from tests.test_character_rotation import SWAPS, battle_as
from tests.test_rotation_feedback import tick_at

E, A, Q = 'trial_E', 'attack', 'trial_Q'


def step(row, now):
    s, d, _, actions = row
    n = len(actions)
    tick_at(s, d, round(now, 5))
    return actions[-1] if len(actions) > n else None


def pct(rounds):
    return round(100*rounds/6)


class DetectiveReceipts(TestCase):
    def test_refill_between_the_two_arrival_portraits_never_arms_an_early_shot(self):
        for requested in (True, False):
            for rid in ('1001', '1002'):
                with self.subTest(requested=requested, rid=rid), battle_as(rid, ready='E') as row:
                    s, d, _, actions = row
                    r = d.rotation
                    r.slot = r.candidate = 2
                    r.target = 1 if requested else None
                    r.cycle.reset_visit(2)
                    s['meters'][rid, 'ammo'] = 83
                    step(row, .50)
                    s['meters'][rid, 'ammo'] = 100
                    for i in range(6, 19):
                        step(row, i/10)
                    self.assertEqual(actions, [])
                    for i in range(19, 24):
                        if step(row, i/10):
                            break
                    self.assertEqual(actions, [E])
                    self.assertEqual(d.meter_at_cast, (100, False))
                    self.assertEqual(r.switches, int(requested))

    def test_arrival_refill_cannot_leak_a_tap_q_or_charged_e_through_a_dim_icon(self):
        for rid in ('1001', '1002'):
            for expect, charge, ready in ((E, 0, 'E'), (E, 70, 'EQ'), (HOLD_E, 100, 'EQ')):
                with self.subTest(rid=rid, charge=charge), battle_as(
                        rid, ready=ready, bars={'ammo': 83, 'charge': charge}) as row:
                    s, d, _, actions = row
                    r = d.rotation
                    r.slot = r.candidate = 2
                    r.target = 1
                    r.cycle.reset_visit(2)
                    step(row, .50)
                    s['meters'][rid, 'ammo'] = 100
                    for i in range(6, 19):
                        s['lit']['E'] = i < 7 or i >= 14
                        step(row, i/10)
                    self.assertEqual(actions, [])
                    for i in range(19, 25):
                        if step(row, i/10):
                            break
                    self.assertEqual(actions, [expect])

    def test_confirmed_field_arrival_on_the_route_boundary_keeps_its_q_opener(self):
        from tests.test_gravity_route import live_hud, prepare_return
        with live_hud() as row:
            s, d, _, actions = row
            prepare_return(s, d, 1, 'field')
            r = d.rotation
            route = r.gravity
            route.expires = .60
            for t in (.5, .7, .9, 1.1):
                if step(row, t):
                    break
            self.assertEqual(actions, [Q])
            self.assertEqual(route.expires, .60)
            self.assertFalse(route.complete)
            s['lit']['Q'] = False
            for t in (1.22, 1.34, 1.50, 1.65, 1.80):
                step(row, t)
            self.assertTrue(route.finisher_confirmed)
            self.assertFalse(route.complete)  # no paid cannon receipts
            self.assertEqual(actions.count(Q), 1)

    def test_expired_field_never_grants_a_late_or_unconfirmed_q(self):
        from tests.test_gravity_route import live_hud, prepare_return
        for mode in ('late', 'guard', 'dark', 'manual'):
            with self.subTest(mode=mode), live_hud() as row:
                s, d, _, actions = row
                prepare_return(s, d, 1, 'field')
                r = d.rotation
                r.gravity.expires = .60
                step(row, .50)
                step(row, .70)
                if mode == 'manual':
                    d.interrupt(.71)
                if mode == 'guard':
                    d.interrupt(.71, defense='guard')
                if mode == 'dark':
                    s['lit']['Q'] = False
                start = 1.95 if mode == 'late' else .9
                for i in range(9):
                    if step(row, start+i*.1):
                        break
                self.assertNotIn(Q, actions)
                self.assertIsNone(r.gravity)

    def test_only_a_fresh_confirmed_gravity_handoff_can_prefer_the_field(self):
        for rid in ('1001', '1002'):
            for mode in ('fresh', 'no_receipt', 'guard', 'wrong_switch', 'late', 'q_dark', 'charged'):
                team = (rid, '1509', '1013', '1505')
                with self.subTest(rid=rid, mode=mode), battle_as('1013', slot=3, team=team) as row:
                    s, d, _, actions = row
                    r = d.rotation
                    r.stop_route()
                    r.slot = r.candidate = 3
                    r.cycle.reset_visit(3)
                    r.tried.add('Q')
                    r.dispatched = (3, 'Q', .50)
                    r.delivered_at['Q'] = .50
                    if mode != 'no_receipt':
                        r.confirm(.70, 3, 'Q', .50)
                    if mode == 'guard':
                        d.interrupt(.76, defense='guard')
                    s['meters'][rid, 'ammo'] = 100
                    s['meters'][rid, 'charge'] = 100 if mode == 'charged' else 0
                    s['lit']['Q'] = mode != 'q_dark'
                    r.target = 1 if mode != 'wrong_switch' else None
                    r.retry_at = 8.
                    s['slot'] = 1
                    start = 5. if mode == 'late' else 1.
                    for i in range(12):
                        if step(row, start+i*.10):
                            break
                    expect = {'fresh': Q, 'charged': HOLD_E}.get(mode, E)
                    self.assertEqual(actions, [expect])
                    self.assertIsNone(r.gravity)

    def test_late_or_interrupted_portraits_do_not_invent_an_arrival_refill(self):
        for gap in ('stale', 'lost', 'other', 'manual'):
            with self.subTest(gap=gap), battle_as('1001', ready='E') as row:
                s, d, _, actions = row
                r = d.rotation
                r.slot = r.candidate = 2
                r.target = 1
                r.cycle.reset_visit(2)
                s['meters']['1001', 'ammo'] = 67
                step(row, .5)
                if gap in ('lost', 'other'):
                    s['slot'] = None if gap == 'lost' else 2
                    step(row, .55)
                if gap == 'manual':
                    d.interrupt(.55)
                s['slot'] = 1
                s['meters']['1001', 'ammo'] = 100
                start = 1. if gap in ('stale', 'manual') else .65
                for i in range(6):
                    if step(row, start+i*.1):
                        break
                self.assertEqual(actions, [E])
                self.assertEqual(r.cycle.arrival_reload, 0.)

    def test_rising_ammo_on_arrival_requires_a_new_cost_pair(self):
        # An incoming attack can add several rounds after the first portrait.
        for rid in ('1001', '1002'):
            with self.subTest(rid=rid), battle_as(rid, ready='E') as row:
                s, d, _, actions = row
                r = d.rotation
                r.slot = r.candidate = 2
                r.target = 1
                r.cycle.reset_visit(2)
                for i, cost in enumerate((50, 67, 83, 100, 100, 100)):
                    s['meters'][rid, 'ammo'] = cost
                    step(row, .5+i*.08)
                self.assertFalse(actions)
                for i in range(12, 37):
                    if step(row, i/10):
                        break
                self.assertEqual(actions, [E])
                self.assertEqual(d.meter_at_cast, (100, False))
                self.assertGreaterEqual(s['clock'], 2.04)

    def test_arrival_delay_belongs_only_to_a_visible_refill_and_is_bounded(self):
        # Seconds from confirmation, then the live incoming magazine.
        for readings, earliest, latest in (
                (((0, 100),), .05, .20),
                (((0, 83), (.10, 100)), 1.40, 1.60),
                (((0, 67), (.10, 83), (.30, 100)), 1.50, 1.70),
                (((0, 17), (.10, 33), (.65, 50), (1.10, 67)), 1.50, 1.70)):
            with self.subTest(readings=readings), battle_as('1001', ready='E') as row:
                s, d, _, actions = row
                r = d.rotation
                r.slot = r.candidate = 2
                r.target = 1
                r.cycle.reset_visit(2)
                step(row, .50)
                for i in range(21):
                    s['meters']['1001', 'ammo'] = max(v for t, v in readings if t <= i/10)
                    if step(row, .55+i/10):
                        break
                self.assertEqual(actions, [E])
                self.assertGreaterEqual(i/10, earliest)
                self.assertLessEqual(i/10, latest)

    def test_paid_standing_combo_reloads_before_third_spends_full_then_q(self):
        for rid, slot in (('1001', 1), ('1002', 4)):
            for dt in (.05, .10, .16):
                with self.subTest(rid=rid, dt=dt), battle_as(
                        rid, slot=slot, bars={'ammo': 100, 'charge': 0}) as row:
                    s, d, j, actions = row
                    meters = s['meters']
                    charge = bullets = None
                    for i in range(int(12/dt)):
                        now = round(.5+i*dt, 5)
                        if charge and now >= charge[0]:
                            meters[rid, 'charge'] = charge[1]
                            charge = None
                        if bullets and now >= bullets[0]:
                            meters[rid, 'ammo'] = pct(bullets[1])
                            bullets = None
                        cmd = step(row, now)
                        if cmd == E:
                            self.assertIsNone(bullets)
                            self.assertEqual(d.meter_at_cast[0], meters[rid, 'ammo'])
                            n = actions.count(E)
                            self.assertLessEqual(n, 6)
                            bullets = now+.08, round(meters[rid, 'ammo']*.06)-1
                            charge = now+.34, (13, 33, 63, 73, 93, 100)[n-1]
                        elif cmd == A:
                            bullets = now+.36, min(6, round(meters[rid, 'ammo']*.06)+2)
                        elif cmd == HOLD_E:
                            self.assertEqual(meters[rid, 'charge'], 100)
                            charge = now+.56, 0
                        elif cmd in SWAPS or cmd == Q:
                            break
                    self.assertEqual(actions, [E, E, A, E, E, E, A, E, HOLD_E, Q])
                    feedback = [x for x in j.snapshot() if x['kind'] == 'skill_feedback']
                    self.assertEqual([(x['before'], x['after']) for x in feedback],
                                     [(100, 83), (83, 67), (100, 83),
                                      (83, 67), (67, 50), (83, 67), (100, 0)])
                    self.assertEqual(feedback[-1]['reason'], '已确认势能清空')

    def test_one_more_paid_shot_at_93_percent_then_hold_no_fourth_segment(self):
        with battle_as('1001', ready='E', bars={'ammo': 67, 'charge': 33}) as row:
            s, d, j, actions = row
            for i in range(10, 150):
                if actions.count(E) == 3:
                    s['meters']['1001', 'charge'] = 92+i%2
                cmd = step(row, i/20)
                if cmd == E:
                    n = actions.count(E)
                    self.assertLessEqual(n, 4)
                    s['meters']['1001', 'ammo'] = (50, 33, 50, 33)[n-1]
                    s['meters']['1001', 'charge'] = (43, 63, 93, 100)[n-1]
                elif cmd == A:
                    s['meters']['1001', 'ammo'] = 67
                elif cmd == HOLD_E or cmd in SWAPS:
                    break
            self.assertEqual(actions, [E, E, A, E, E, HOLD_E])
            self.assertFalse(any('第 4 段' in x.get('reason', '') for x in j.snapshot()))

    def test_late_full_after_first_debit_does_not_consume_an_extra_round(self):
        with battle_as('1001', bars={'ammo': 83, 'charge': 92}) as row:
            s, _, _, actions = row
            full = None
            for i in range(10, 65):
                if i == full:
                    s['meters']['1001', 'charge'] = 100
                cmd = step(row, i/20)
                if cmd == E:
                    s['meters']['1001', 'ammo'] = 67
                    full = i+11
                if cmd in SWAPS or cmd in (HOLD_E, Q):
                    break
            self.assertEqual(actions, [E, HOLD_E])

    def test_uncertain_attack_cannot_be_replayed_or_credited_as_a_refill(self):
        with battle_as('1002', ready='E', bars={'ammo': 50, 'charge': 0}) as row:
            s, d, _, actions = row
            def send(_, action, seen, opts, valid, shape):
                opts['attempt'].pressed = True
                return action != A
            s['dispatch_impl'] = send
            for i in range(10, 90):
                cmd = step(row, i/20)
                if cmd == E:
                    s['meters']['1002', 'ammo'] = pct(3-actions.count(E))
                    s['meters']['1002', 'charge'] = actions.count(E)*10
                if cmd in SWAPS:
                    break
            self.assertEqual(actions[:-1], [E, E, A])
            self.assertIn(actions[-1], SWAPS)
            self.assertEqual(d.rotation.tactics.shots, 2)

    def test_no_extra_volley_on_static_or_missing_gravity(self):
        for level in (0, 33, None):
            with self.subTest(level=level), battle_as(
                    '1001', ready='E', bars={'ammo': 100, 'charge': level}) as row:
                s, d, _, actions = row
                for i in range(10, 160):
                    cmd = step(row, i/20)
                    if cmd == E:
                        s['meters']['1001', 'ammo'] = pct(6-actions.count(E))
                    elif cmd in SWAPS:
                        break
                self.assertEqual(actions.count(E), 3)
                self.assertNotIn(HOLD_E, actions)
                self.assertIn(actions[-1], SWAPS)

    def test_manual_control_and_defense_break_the_unfinished_bridge(self):
        for move in ('', 'guard', 'dodge'):
            with self.subTest(move=move), battle_as(
                    '1001', ready='E', bars={'ammo': 50, 'charge': 0}) as row:
                s, d, _, actions = row
                for i in range(10, 130):
                    cmd = step(row, i/20)
                    if cmd == E:
                        n = actions.count(E)
                        s['meters']['1001', 'ammo'] = pct(3-n)
                        s['meters']['1001', 'charge'] = n*10
                    if cmd == A:
                        d.interrupt(i/20+.01, defense=move)
                        s['meters']['1001', 'ammo'] = 50
                    if cmd in SWAPS:
                        break
                self.assertEqual(actions[:3], [E, E, A])
                self.assertEqual(actions.count(E), 2)
                self.assertNotIn(HOLD_E, actions)

    def test_q_movie_preserves_short_field_only_after_live_cooldown(self):
        with battle_as('1001', ready='Q', bars={'ammo': 83, 'charge': 63}) as row:
            s, d, j, actions = row
            for i in range(10, 30):
                if step(row, i/20) == Q:
                    break
            self.assertEqual(actions, [Q])
            start = s['clock']
            d.interrupt(start+.25, lost=True)
            self.assertFalse(d.rotation.tactics.burst)
            s['lit'] = {'Q': None, 'E': True}
            with patch('combat_planner.read_seconds', side_effect=[None,17.5,None,17.4]):
                step(row, start+5.00)
                self.assertFalse(d.rotation.tactics.burst)
                step(row, start+5.08)
            self.assertTrue(any(x.get('cd_seconds') == 17.4 for x in j.snapshot()))
            burst = d.rotation.tactics.burst
            self.assertIsNotNone(burst)
            self.assertGreater(burst.until, start+7.)
            self.assertLessEqual(burst.until, start+8.08)
            for i in range(52, 61):
                if step(row, start+i/10):
                    break
            self.assertEqual(actions, [Q, E])

    def test_confirmed_field_after_three_paid_shots_uses_remaining_ammo(self):
        # The recorded Q returned from its cut with three rounds and 63%.
        # The magazine did not have to refill to make those rounds usable.
        for rid in ('1001', '1002'):
            for mode in ('paid', 'dark', 'empty', 'uncertain', 'incomplete', 'no_clock', 'guard'):
                with self.subTest(rid=rid, mode=mode), battle_as(
                        rid, bars={'ammo': 100, 'charge': 0}) as row:
                    s, d, j, actions = row
                    r = d.rotation
                    for i in range(5, 100):
                        command = step(row, i/10)
                        if command == E:
                            n = actions.count(E)
                            s['meters'][rid, 'ammo'] = pct(6-n)
                            s['meters'][rid, 'charge'] = (10, 30, 63)[n-1]
                            if n == 3:
                                s['lit']['E'] = False
                        if command == Q or command in SWAPS:
                            break
                    self.assertEqual(actions, [E, E, A, E, Q])
                    self.assertEqual(r.tactics.shots, 3)
                    start = s['clock']
                    d.interrupt(start+.25, lost=True)
                    if mode == 'incomplete':
                        r.tactics.shots = 2
                    if mode == 'uncertain':
                        r.state.uncertain.add((1, 'E'))
                    if mode == 'guard':
                        d.interrupt(start+4.9, defense='guard')
                    if mode == 'empty':
                        s['meters'][rid, 'ammo'] = 0
                    s['lit'] = {'Q': False, 'E': mode != 'dark'}
                    readings = [None, 17.5, None, 17.4] if mode != 'no_clock' else [None]*4
                    with patch('combat_planner.read_seconds', side_effect=readings):
                        step(row, start+5.)
                        step(row, start+5.08)
                    for i in range(52, 72):
                        step(row, start+i/10)
                        if E in actions[5:] or actions[-1] in SWAPS:
                            break
                    self.assertEqual(actions.count(Q), 1)
                    if mode == 'paid':
                        self.assertEqual(actions[5:], [E])
                        self.assertEqual(d.meter_at_cast, (50, False))
                        self.assertEqual(r.tactics.shots, 0)
                    else:
                        self.assertNotIn(E, actions[5:])

    def test_paid_hold_then_cinematic_q_can_restart_without_reusing_a_press(self):
        with battle_as('1001', bars={'ammo': 83, 'charge': 100}) as row:
            s, d, j, actions = row
            for i in range(10, 70):
                cmd = step(row, i/20)
                if cmd == HOLD_E:
                    s['meters']['1001', 'charge'] = 0
                if cmd == Q:
                    break
            self.assertEqual(actions, [HOLD_E, Q])
            start = s['clock']
            d.interrupt(start+.25, lost=True)
            s['lit'] = {'Q': None, 'E': True}
            # The first HUD frame is much earlier than the receipt. Neither
            # the later confirmation nor a duplicate can extend the field.
            with patch('combat_planner.read_seconds', side_effect=[None,None,None,17.5,None,17.4]):
                step(row, start+4.20)
                step(row, start+4.38)
                step(row, start+4.48)
            burst = d.rotation.tactics.burst
            self.assertIsNotNone(burst)
            self.assertAlmostEqual(burst.until, start+7.20)
            self.assertEqual(d.rotation.delivered_at['Q'], start)
            d.rotation.confirm(start+4.5, 1, 'Q', start)
            self.assertIs(burst, d.rotation.tactics.burst)
            for i in range(46, 56):
                if step(row, start+i/10):
                    break
            self.assertEqual(actions, [HOLD_E, Q, E])
            self.assertEqual([x['reason'] for x in j.snapshot() if x['kind']=='skill_feedback'],
                             ['已确认势能清空', '已连续核对技能冷却'])
