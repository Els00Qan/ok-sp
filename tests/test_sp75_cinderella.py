"""SP75-C3 tests: Cinderella 24-permutation loop, Quench full-heat + lit-sword HOLD_A,
post-slash execution F protection, Curati 1502 E/Q gating, and Cynthia II 1505 bounce reachability.

Fails on HC-v3 before C3 (0 HOLD_A during Quench even with sustained gauge=100 & sword=True,
and late-Quench heavy attack lacks post-release F settlement protection); passes after C3.
"""
from itertools import permutations
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_A
from rotation_trial import CINDERELLA
from tests.test_character_rotation import KEYS, SWAPS, battle_as
from tests.test_detective_receipt import step as tick
from tests.test_gravity_route import live_hud
from tests.test_main_execution import own, step as exec_step


class CinderellaQuenchAndSynergyTests(TestCase):
    def setUp(self):
        key = patch('rotation_driver.resolve_interaction_key', return_value='F')
        key.start()
        self.addCleanup(key.stop)

    def test_quench_lit_sword_triggers_bounded_heavy_attack_and_allows_refill_cycle(self):
        for slot in range(1, 5):
            team = list(r for r in CINDERELLA if r != '1501')
            team.insert(slot - 1, '1501')
            team = tuple(team)
            with self.subTest(slot=slot, team=team), \
                    battle_as('1501', slot=slot, team=team, bars={'gauge': 85}, ready='EQ') as row:
                s, d, _, actions = row
                # Mark support setup visited so carry 1501 enters her Q Quench return visit rather than opening_setup short E.
                d.rotation.visited.add(slot % 4 + 1)
                state = {'gauge': 85, 'sword': False}
                with patch('rotation_driver.gauge',
                           side_effect=lambda _, who: (state['gauge'], state['sword']) if who == '1501' else None):
                    # Cast Q to enter 12s Quench.
                    for i in range(5, 18):
                        if tick(row, i * .1) == 'trial_Q':
                            s['lit']['Q'] = False
                            break
                    self.assertIn('trial_Q', actions)
                    q_time = s['clock']

                    # Sustained full gauge + lit sword (reproducing fire-sword.json): fires HOLD_A once, no loop!
                    state.update(gauge=100, sword=True)
                    for i in range(1, 32):
                        tick(row, round(q_time + .4 + i * .1, 4))
                    self.assertEqual(actions.count(HOLD_A), 1)
                    self.assertEqual(actions.count('trial_Q'), 1)
                    self.assertFalse(any(a in SWAPS for a in actions))

                    # After heat drains and refills a second time inside Quench, a second HOLD_A is allowed.
                    state.update(gauge=35, sword=False)
                    for i in range(32, 36):
                        tick(row, round(q_time + .4 + i * .1, 4))
                    state.update(gauge=100, sword=True)
                    for i in range(36, 50):
                        tick(row, round(q_time + .4 + i * .1, 4))
                    self.assertEqual(actions.count(HOLD_A), 2)

    def test_ordinary_gauge_unlit_sword_and_single_frame_glare_never_trigger_quench_hold(self):
        for case in ('outside_quench', 'unlit_sword', 'single_frame_flash'):
            with self.subTest(case=case), \
                    battle_as('1501', slot=1, team=CINDERELLA, bars={'gauge': 100},
                              ready='E' if case == 'outside_quench' else 'EQ') as row:
                s, d, _, actions = row
                state = {'gauge': 100, 'sword': case != 'unlit_sword'}
                with patch('rotation_driver.gauge',
                           side_effect=lambda _, who: (state['gauge'], state['sword']) if who == '1501' else None):
                    if case != 'outside_quench':
                        d.rotation.visited.add(2)
                        state['sword'] = False
                        for i in range(5, 16):
                            if tick(row, i * .1) == 'trial_Q':
                                s['lit']['Q'] = False
                                break
                        self.assertIn('trial_Q', actions)
                        q_time = s['clock']
                        if case == 'single_frame_flash':
                            state.update(gauge=100, sword=True)
                            tick(row, round(q_time + .60, 4))
                            state.update(gauge=60, sword=False)
                        for i in range(7, 25):
                            tick(row, round(q_time + i * .1, 4))
                    else:
                        # Outside Quench, even (100, True) must NOT assume Quench 120 heat or press HOLD_A.
                        for i in range(5, 22):
                            tick(row, i * .1)
                    self.assertNotIn(HOLD_A, actions)

    def test_execution_f_never_interrupts_late_quench_heavy_attack_before_settlement(self):
        with battle_as('1501', slot=1, team=CINDERELLA, bars={'gauge': 85}, ready='Q') as row:
            s, d, _, actions = row
            r = own(row, ready='Q')
            r.visited.add(2)
            state = {'gauge': 85, 'sword': False}
            with patch('rotation_driver.gauge',
                       side_effect=lambda _, who: (state['gauge'], state['sword']) if who == '1501' else None):
                # Cast Q and confirm its two-frame darkening to enter 12s Quench.
                for t in (1.0, 1.08, 1.16, 1.24, 1.32):
                    if tick(row, t) == 'trial_Q':
                        s['lit']['Q'] = False
                    if r.in_burst(1, t):
                        break
                self.assertTrue(r.in_burst(1, s['clock']))
                q_cast = r.delivered_at['Q']
                # Step continuously through Quench so HUD never hits a >0.35s pause gap, then light full heat + sword at +11.55s.
                t_cur = round(s['clock'] + .20, 4)
                while t_cur < q_cast + 11.45:
                    tick(row, t_cur)
                    t_cur = round(t_cur + .25, 4)
                state.update(gauge=100, sword=True)
                tick(row, round(q_cast + 11.55, 4))
                tick(row, round(q_cast + 11.65, 4))
                self.assertIn(HOLD_A, actions)
                settle_end = r.cycle.quench_settle_until
                self.assertGreater(settle_end, q_cast + 12.6)

                # Quench 12s has now expired (q_cast + 12.10..12.70), while red F prompt is live:
                # F MUST wait until both HOLD_A release and quench_settle_until have completed!
                t = round(q_cast + 12.10, 4)
                while t < settle_end - .02:
                    exec_step(row, t)
                    self.assertNotIn('F', actions)
                    t = round(t + .10, 4)

                # Once heavy slash settlement finishes, two fresh prompt frames press F on main carry 1501.
                exec_step(row, round(settle_end + .05, 4))
                exec_step(row, round(settle_end + .14, 4))
                self.assertIn('F', actions)

    def test_curati_shield_gating_and_cynthia_post_quench_three_bounce_Across_24_permutations(self):
        # 1. Curati 1502: gauge > 0 -> E then Q; gauge == 0 or None -> skips invalid E, casts Q directly.
        for val, expected in ((80, ['trial_E', 'trial_Q']), (0, ['trial_Q']), (None, ['trial_Q'])):
            with self.subTest(curati_gauge=val), \
                    battle_as('1502', slot=4, team=CINDERELLA,
                              bars={'gauge': val} if val is not None else {}, ready='EQ') as row:
                s, _, _, actions = row
                for i in range(5, 28):
                    cmd = tick(row, i * .1)
                    if cmd in ('trial_E', 'trial_Q'):
                        s['lit'][cmd[-1]] = False
                    if cmd in SWAPS:
                        break
                self.assertEqual([a for a in actions if a not in SWAPS], expected)

        # 2. All 24 permutations: 4-role loop reaches 1501 empowered HOLD_A in Quench AND 1505 3-jump bounce after Quench.
        for team in permutations(CINDERELLA):
            with self.subTest(team=team), live_hud(team, slot=team.index('1501') + 1) as row:
                s, d, _, actions = row
                m = s['meters']
                m.update({('1501', 'gauge'): 85, ('1011', 'rpm'): 80,
                          ('1502', 'gauge'): 80, ('1505', 'fluff'): 50, ('1505', 'sugar'): 50})
                s['gold'] = None
                last = {}
                pending = []
                bounce = 0
                role_seq = []

                def plan(now_t, delay, k, v):
                    pending.append((now_t + delay, k, v))

                with patch('rotation_driver.bounce_prompt',
                           side_effect=lambda _, full=False: s['gold' if full else 'dial']):
                    for i in range(int(36 / .1)):
                        now = round(.52 + .1 * i, 5)
                        for t_due, k, v in pending:
                            if now >= t_due:
                                if isinstance(k, tuple):
                                    m[k] = v
                                else:
                                    s[k] = v
                        pending = [x for x in pending if x[0] > now]
                        rid = team[s['slot'] - 1]
                        s['lit'] = {
                            'Q': (rid, 'Q') not in last,
                            'E': now - last.get((rid, 'E'), -99) >= 6.5,
                        }
                        if rid == '1505':
                            s['lit']['E'] = m[rid, 'fluff'] > 0 and bounce < 3
                        lit = rid == '1501' and (rid, 'Q') in last and 1.6 <= now - last['1501', 'Q'] < 5.5
                        m['1501', 'gauge'] = 100 if lit else 50
                        with patch('rotation_driver.gauge',
                                   side_effect=lambda _, w: (m[w, 'gauge'], lit and w == '1501')
                                   if (w, 'gauge') in m else None):
                            cmd = tick(row, now)
                        if not cmd:
                            continue
                        if cmd in SWAPS:
                            plan(now, .16, 'slot', int(cmd[-1]))
                            continue
                        k = KEYS.get(cmd, cmd)
                        if not role_seq or role_seq[-1][0] != rid:
                            role_seq.append([rid, ''])
                        role_seq[-1][1] += k
                        if k in ('Q', 'E'):
                            last[rid, k] = now
                        if rid == '1505':
                            if k == 'Q':
                                plan(now, .2, (rid, 'sugar'), 100)
                            elif k == 'E':
                                bounce += 1
                                if bounce == 1:
                                    plan(now, 1.10, 'dial', False)
                                    plan(now, 1.53, 'dial', True)
                                elif bounce == 2:
                                    plan(now, .12, 'dial', None)
                                    plan(now, .38, (rid, 'fluff'), 100)
                                    plan(now, 1.10, 'gold', True)
                                elif bounce == 3:
                                    plan(now, .18, 'gold', None)
                                    plan(now, .52, (rid, 'fluff'), 0)
                        if bounce == 3 and m['1505', 'fluff'] == 0 and now - last['1505', 'E'] >= .8:
                            break
                cinderella_visits = [seq for who, seq in role_seq if who == '1501' and 'Q' in seq]
                self.assertEqual(len(cinderella_visits), 1)
                self.assertIn('L', cinderella_visits[0])
                self.assertEqual(bounce, 3)
                self.assertEqual(m['1505', 'fluff'], 0)
