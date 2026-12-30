"""SP75-C4 tests: 210ms slow-frame Q first-dark-frame -> guard/dodge -> late Q receipt continuation
for Cordelia (1011) and Cynthia II (1505) across all 24 Cinderella permutations, preserving 100ms
behavior and enforcing strict negative controls.

Fails on HC-v3 (100ms passes 24/24, 210ms fails 0/24 because c.cancelled=True blocks late Q receipt);
passes 24/24 on both 100ms and 210ms plus all negative controls after C4.
"""
from itertools import permutations
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_A
from rotation_trial import CINDERELLA
from tests.test_character_rotation import KEYS, SWAPS, battle_as
from tests.test_detective_receipt import step as tick
from tests.test_gravity_route import live_hud


def run_team_with_post_q_guard(team, dt, lag, guard_id, guard_delay=.4):
    with live_hud(team, slot=team.index('1501') + 1) as row:
        s, d, _, _ = row
        m = s['meters']
        m.update({('1501', 'gauge'): 85, ('1011', 'rpm'): 80,
                  ('1502', 'gauge'): 80, ('1505', 'fluff'): 50, ('1505', 'sugar'): 50})
        s['gold'] = None
        last = {}
        guard_done = False
        pending = []
        bounce = 0
        visits = []

        def plan(now_t, delay, k, v):
            pending.append((now_t + delay, k, v))

        with patch('rotation_driver.bounce_prompt',
                   side_effect=lambda _, full=False: s['gold' if full else 'dial']):
            for i in range(int(39 / dt)):
                now = round(.52 + dt * i, 5)
                for t_due, k, v in pending:
                    if now >= t_due:
                        if isinstance(k, tuple):
                            m[k] = v
                        else:
                            s[k] = v
                pending = [x for x in pending if x[0] > now]
                rid = team[s['slot'] - 1]
                s['lit'] = {
                    'Q': (rid, 'Q') not in last or (rid == '1501' and now - last[rid, 'Q'] >= 1.1),
                    'E': now - last.get((rid, 'E'), -99) >= 6.5,
                }
                if rid == '1505':
                    s['lit']['E'] = m[rid, 'fluff'] > 0 and bounce < 3
                if (not guard_done and rid == guard_id
                        and guard_delay <= now - last.get((rid, 'Q'), 999) < 1.5):
                    s['clock'] = now
                    d.interrupt(now, defense='guard', warning_id=13)
                    guard_done = True
                    if not visits or visits[-1][0] != rid:
                        visits.append([rid, ''])
                    visits[-1][1] += '!'
                    continue
                cmd = tick(row, now)
                if not cmd:
                    continue
                if cmd in SWAPS:
                    plan(now, lag, 'slot', int(cmd[-1]))
                    continue
                k = KEYS.get(cmd, cmd)
                if not visits or visits[-1][0] != rid:
                    visits.append([rid, ''])
                visits[-1][1] += k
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
                if rid == '1501' and (rid, 'Q') in last and now - last['1501', 'Q'] >= 13.3:
                    break
        return guard_done, visits


class LateQReceiptAfterDefenseTests(TestCase):
    def test_all_24_permutations_recover_1011_and_1505_at_both_100ms_and_210ms(self):
        for dt, lag in ((.10, .16), (.21, .27)):
            for guard_id, expected_sub in (('1011', 'AL'), ('1505', 'L')):
                for team in permutations(CINDERELLA):
                    with self.subTest(dt=dt, guard_id=guard_id, team=team):
                        seen, visits = run_team_with_post_q_guard(team, dt, lag, guard_id)
                        self.assertTrue(seen)
                        guarded_visits = [seq for who, seq in visits if who == guard_id and '!' in seq]
                        self.assertEqual(len(guarded_visits), 1, visits)
                        seq = guarded_visits[0]
                        self.assertEqual(seq.count('Q'), 1, seq)
                        self.assertIn(expected_sub, seq.split('!', 1)[1], seq)

    def test_already_pressed_1011_tap_is_not_replayed_after_guard(self):
        with battle_as('1011', slot=2, team=CINDERELLA, bars={'rpm': 80}, ready='Q') as row:
            s, d, _, actions = row
            for i in range(5, 16):
                if tick(row, i * .10) == 'trial_Q':
                    s['lit']['Q'] = False
                    break
            q_at = s['clock']
            # Confirm Q at +0.20s, then wait past Q's 0.42s cast recovery to fire the single post-Q tap A BEFORE guard!
            tick(row, round(q_at + .10, 4))
            tick(row, round(q_at + .20, 4))
            self.assertIsNone(tick(row, round(q_at + .30, 4)))
            self.assertEqual(tick(row, round(q_at + .45, 4)), 'attack')
            d.interrupt(round(q_at + .50, 4), defense='guard', warning_id=7)
            for i in range(1, 12):
                cmd = tick(row, round(q_at + .50 + i * .10, 4))
                if cmd in SWAPS:
                    break
            # Must execute HOLD_A once after guard, without re-sending the pre-guard 'attack' or 'trial_Q'!
            self.assertEqual(actions.count('trial_Q'), 1)
            self.assertEqual(actions.count('attack'), 1)
            self.assertEqual(actions.count(HOLD_A), 1)

    def test_manual_second_interrupt_expired_ceiling_unconfirmed_q_and_low_bars_never_recover(self):
        for rid, bar_key, full_val, low_val in (('1011', 'rpm', 80, 20), ('1505', 'sugar', 100, 50)):
            for neg in ('manual', 'double_guard', 'hud_gap_after_guard',
                        'expired_deadline', 'still_lit_q', 'low_resource', 'single_frame_resource'):
                slot = CINDERELLA.index(rid) + 1
                with self.subTest(rid=rid, neg=neg), \
                        battle_as(rid, slot=slot, team=CINDERELLA,
                                  bars={bar_key: full_val}, ready='Q') as row:
                    s, d, _, actions = row
                    for i in range(3, 12):
                        if tick(row, round(.52 + i * .21, 5)) == 'trial_Q':
                            break
                    q_at = s['clock']
                    s['lit']['Q'] = (neg == 'still_lit_q')
                    # First post-Q frame at +0.21s (only 1 dark frame so Q is still unconfirmed).
                    tick(row, round(q_at + .21, 5))
                    self.assertNotIn('Q', d.rotation.confirmed)

                    # Interruption at +0.42s.
                    t_int = round(q_at + .42, 5)
                    s['clock'] = t_int
                    if neg == 'manual':
                        d.interrupt(t_int)
                    else:
                        d.interrupt(t_int, defense='guard', warning_id=13)

                    if neg == 'double_guard':
                        s['clock'] = round(q_at + .55, 5)
                        d.interrupt(s['clock'], defense='dodge', warning_id=14)
                    elif neg == 'hud_gap_after_guard':
                        s['clock'] = round(q_at + .55, 5)
                        d.interrupt(s['clock'], lost=True)
                    elif neg == 'low_resource':
                        s['meters'][rid, bar_key] = low_val

                    start_resume = round(q_at + (2.05 if neg == 'expired_deadline' else .63), 5)
                    for step_idx in range(6):
                        t_now = round(start_resume + step_idx * .21, 5)
                        if neg == 'single_frame_resource':
                            s['meters'][rid, bar_key] = full_val if step_idx % 2 == 0 else low_val
                        cmd = tick(row, t_now)
                        if cmd in SWAPS:
                            break
                    self.assertEqual(actions.count('trial_Q'), 1)
                    self.assertNotIn(HOLD_A, actions)
