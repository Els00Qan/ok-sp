"""SP75-W3 corrected detective test suite (fixes wall-clock x['time'] vs simulated q_start
by slicing journal snapshot at Q dispatch index, adds assertion that target_slot switch request
cannot precede Q skill_feedback, and verifies all 20 W3 reload timings including a5=1.10s).
"""
from itertools import product
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_E
from tests.test_character_rotation import SWAPS, battle_as
from tests.test_detective_receipt import pct, step
from tests.test_gravity_route import PARTY, live_hud, prepare_return

E, A, Q = 'trial_E', 'attack', 'trial_Q'


class W3DetectiveReloadAndPostQTests(TestCase):
    def test_all_twenty_reload_timings_including_1100ms_wait_for_two_frame_five_rounds(self):
        for dt, a5 in product((.08, .10, .16, .21), (.30, .50, .65, .80, 1.10)):
            with self.subTest(dt=dt, a5=a5), battle_as('1001', bars={'ammo': 83, 'charge': 13}) as row:
                s, d, j, a = row
                meters = s['meters']
                future = []
                actions = []
                for i in range(int(16 / dt)):
                    now = round(.5 + i * dt, 5)
                    for time_, key, val in sorted(future):
                        if time_ <= now:
                            meters['1001', key] = val
                    future = [f for f in future if f[0] > now]
                    cmd = step(row, now)
                    if not cmd:
                        continue
                    rounds = round(meters['1001', 'ammo'] * .06)
                    charge = meters['1001', 'charge']
                    actions.append((cmd, now, rounds, charge))
                    if cmd == E:
                        n = a.count(E)
                        actual = next((round(v * .06) for t, k, v in future
                                       if k == 'ammo' and t <= now + .14), rounds)
                        future.append((now + .14, 'ammo', pct(actual - 1)))
                        gains = [10, 20, 30] * 3
                        future.append((now + .23, 'charge', min(100, 13 + sum(gains[:n]))))
                    elif cmd == A:
                        future.append((now + a5, 'ammo', pct(min(6, rounds + 2))))
                    elif cmd == HOLD_E:
                        future.append((now + .55, 'charge', 0))
                    elif cmd == Q or cmd in SWAPS:
                        break
                seq = ''.join({E: 'E', A: 'A', Q: 'Q', HOLD_E: 'H'}.get(x[0], '>') for x in actions)
                self.assertEqual(seq, 'EEAEEEHQ')
                # All 20/20 wait for two-frame verified 5 rounds before firing E3!
                self.assertEqual(actions[3][2], 5)
                fb = [x for x in j.snapshot() if x.get('kind') == 'skill_feedback']
                self.assertEqual([x['reason'] for x in fb],
                                 ['资源条连续下降'] * 5 + ['已确认势能清空'])

    def test_unconfirmed_single_frame_refill_or_missed_a5_never_blind_casts_or_hangs(self):
        for mode in ('no_refill', 'single_frame_flash', 'dodge'):
            with self.subTest(mode=mode), battle_as('1001', ready='E', bars={'ammo': 83, 'charge': 13}) as row:
                s, d, _, actions = row
                a_at = None
                for i in range(10, 80):
                    now = round(i * .08, 5)
                    if a_at is not None and mode == 'single_frame_flash':
                        s['meters']['1001', 'ammo'] = 83 if abs(now - (a_at + .64)) < .03 else 50
                    cmd = step(row, now)
                    if cmd == E:
                        n = actions.count(E)
                        if n == 1:
                            s['meters']['1001', 'ammo'] = 67
                            s['meters']['1001', 'charge'] = 23
                        elif n == 2:
                            s['meters']['1001', 'ammo'] = 50
                            s['meters']['1001', 'charge'] = 43
                        elif n == 3:
                            self.assertEqual(d.meter_at_cast[0], 50)
                            s['meters']['1001', 'ammo'] = 33
                            break
                    elif cmd == A and a_at is None:
                        a_at = now
                        if mode == 'dodge':
                            d.interrupt(now + .02, defense='dodge')
                    elif cmd in SWAPS:
                        break
                if mode == 'dodge':
                    self.assertEqual(actions[:3], [E, E, A])
                    self.assertEqual(actions.count(E), 2)
                    self.assertIn(actions[-1], SWAPS)
                else:
                    self.assertEqual(actions, [E, E, A, E])

    def test_post_q_dim_first_frame_orders_q_feedback_strictly_before_any_switch_request_or_confirm(self):
        for rid in ('1001', '1002'):
            for mode in ('movie_cd_late', 'short_no_cd', 'field_opener_dim'):
                team = (rid, *PARTY[1:])
                with self.subTest(rid=rid, mode=mode), live_hud(team) as row:
                    s, d, j, actions = row
                    s['meters'][rid, 'ammo'] = pct(5)
                    s['meters'][rid, 'charge'] = 15
                    if mode == 'field_opener_dim':
                        prepare_return(s, d, 1, 'field')
                    else:
                        d.rotation.stop_route()
                    for i in range(10, 95):
                        now = round(i * .05, 5)
                        cmd = step(row, now)
                        if cmd == E:
                            n = actions.count(E)
                            s['meters'][rid, 'ammo'] = pct(5 - n if n <= 2 else 6 - n)
                            s['meters'][rid, 'charge'] = (25, 43, 63)[n - 1]
                            if n == 3:
                                s['lit']['E'] = False
                        elif cmd == A:
                            s['meters'][rid, 'ammo'] = pct(5)
                        elif cmd == Q:
                            break
                    self.assertIn(Q, actions)
                    q_start = s['clock']
                    q_index = len(actions)
                    # Snapshot boundary right after Q dispatch (immune to wall-clock time.time() vs q_start!).
                    q_log_start = len(j.snapshot())
                    d.interrupt(q_start + .20, lost=True)

                    if mode == 'movie_cd_late':
                        s['lit'] = {'E': False, 'Q': False}
                        seq = [None, None, None, 17.5, None, 17.4, None, None]
                        with patch('combat_planner.read_seconds', side_effect=seq):
                            step(row, q_start + 4.95)
                            step(row, q_start + 5.05)
                            self.assertFalse(any(a in SWAPS for a in actions[q_index:]))
                            self.assertIsNotNone(d.feedback)
                            step(row, q_start + 5.15)
                        self.assertIsNone(d.feedback)
                        s['lit']['E'] = True
                        for k in range(525, 620, 8):
                            if step(row, q_start + k / 100) == E:
                                s['meters'][rid, 'ammo'] = pct(3)
                                break
                    elif mode == 'short_no_cd':
                        s['lit'] = {'E': False, 'Q': False}
                        step(row, q_start + 1.40)
                        step(row, q_start + 1.48)
                        self.assertFalse(any(a in SWAPS for a in actions[q_index:]))
                        s['lit']['E'] = True
                        for k in range(156, 230, 8):
                            if step(row, q_start + k / 100) == E:
                                break
                    else:
                        s['lit'] = {'E': False, 'Q': False}
                        step(row, q_start + 3.80)
                        step(row, q_start + 3.88)
                        step(row, q_start + 3.96)
                        self.assertFalse(any(a in SWAPS for a in actions[q_index:]))
                        s['lit']['E'] = True
                        for k in range(404, 460, 8):
                            if step(row, q_start + k / 100) == E:
                                break

                    self.assertIn(E, actions[q_index:])
                    post_q_events = j.snapshot()[q_log_start:]
                    q_fb = [idx for idx, x in enumerate(post_q_events)
                            if x['kind'] == 'skill_feedback' and x.get('skill') == 'Q']
                    swap_requests = [idx for idx, x in enumerate(post_q_events)
                                     if x.get('target_slot') is not None]
                    swap_confirms = [idx for idx, x in enumerate(post_q_events)
                                     if x['kind'] == 'rotation' and x.get('reason') == '切人已确认']
                    self.assertEqual(len(q_fb), 1)
                    if mode == 'movie_cd_late':
                        self.assertEqual(post_q_events[q_fb[0]]['reason'], '已连续核对技能冷却')
                    for req_idx in swap_requests:
                        self.assertLess(q_fb[0], req_idx)
                    for cfm_idx in swap_confirms:
                        self.assertLess(q_fb[0], cfm_idx)
