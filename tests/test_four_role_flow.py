"""Exercise the delayed four-character route from the first portrait to the last Q.

The simulated HUD reacts only to commands received by the fake input sink.
No route index, receipt, skill cooldown or actor state is preloaded.
"""
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_A, HOLD_E
from tests.test_character_rotation import SWAPS
from tests.test_gravity_route import PARTY, live_hud
from tests.test_rotation_feedback import tick_at


class FullGravityRoute(TestCase):
    def drive(self, team, dt, *, lose_sight=False):
        with live_hud(team) as (s, d, journal, actions), \
                patch('rotation_driver.joint_delivery', return_value=0) as seal:
            hero = next(r for r in team if r in ('1001', '1002'))
            meters = s['meters']
            meters[hero, 'ammo'] = 83
            s['sight'] = False
            route = d.rotation.gravity
            spent = set()
            visits = []
            pending = []

            def after(seconds, target, key, value):
                pending.append((now+seconds, target, key, value))

            for frame in range(round(44/dt)):
                now = round(.5+frame*dt, 6)
                for stamp, target, key, value in pending:
                    if stamp <= now+.00001:
                        target[key] = value
                pending = [item for item in pending if item[0] > now+.00001]
                seal.return_value = s.get('joint', 0)
                rid = team[s['slot']-1]
                if rid == '1509':
                    s['lit']['E'] = bool(meters[rid, 'lance']) or s['sight']
                before = len(actions)
                tick_at(s, d, now)
                if d.rotation.gravity is not route:
                    break
                if len(actions) == before:
                    continue
                cmd = actions[-1]
                if cmd in SWAPS:
                    s['slot'] = int(cmd[-1])
                    s['lit'] = {'E': True, 'Q': s['slot'] not in spent}
                    s.update(delivery=False, sight=False, joint=0, dial=None)
                    pending.clear()
                    continue
                job = d.rotation.cycle.job
                if not visits or visits[-1][0] != job:
                    visits.append([job, ''])
                visits[-1][1] += {'trial_E': 'E', 'trial_Q': 'Q', 'attack': 'A',
                                  HOLD_E: 'H', HOLD_A: 'L'}[cmd]
                n = visits[-1][1].count('E')
                if cmd == 'trial_Q':
                    spent.add(s['slot'])
                    s['lit']['Q'] = False
                if rid == '1509':
                    if cmd == HOLD_A and job == 'load':
                        meters[rid, 'lance'] = 100
                    elif cmd == 'trial_E':
                        after(.35, s, 'sight', True)
                        after(.35, meters, (rid, 'heavy'), 100)
                    elif cmd == 'attack':
                        self.assertTrue(s['sight'])
                        shot = visits[-1][1].count('A')
                        self.assertLessEqual(shot, 4)
                        meters[rid, 'lance'] = (67, 33, 0, 0)[shot-1]
                        if shot == 4:
                            s['sight'] = False
                            after(1.25, meters, (rid, 'heavy'), 0)
                        elif shot == 3 and lose_sight:
                            s['sight'] = False
                elif rid == '1013':
                    if cmd == 'trial_E':
                        s['lit']['E'] = False
                        if job == 'delivery':
                            after(.55, s, 'delivery', True)
                            after(.55, s['lit'], 'E', True)
                    elif cmd == HOLD_E:
                        s['delivery'] = s['lit']['E'] = False
                        after(1.45, s, 'joint', 100)
                    elif cmd == HOLD_A:
                        self.assertEqual(s['joint'], 100)
                        s['joint'] = 0
                elif rid == '1505' and cmd == 'trial_E':
                    s['dial'] = None
                    if n < 3:
                        after(.48, s, 'dial', False)
                        after(.64, s, 'dial', True)
                    else:
                        s['lit']['E'] = False
                elif rid == hero:
                    if cmd == 'trial_E':
                        self.assertLessEqual(n, 3)
                        first = sum(v[0] == 'volley' for v in visits) == 1
                        meters[rid, 'ammo'] = ((67, 50, 33) if first else (17, 0, 33))[n-1]
                        if not first and n == 3:
                            meters[rid, 'charge'] = 100
                            s['lit']['E'] = False
                            after(.90, s['lit'], 'E', True)
                    elif cmd == 'attack':
                        after(.35, meters, (rid, 'ammo'), 50)
                    elif cmd == HOLD_E:
                        meters[rid, 'charge'] = 0
                        s['lit']['E'] = False
                    elif cmd == 'trial_Q':
                        s['lit']['E'] = False
            return route, [tuple(v) for v in visits], journal.snapshot()

    def test_entire_team_with_delayed_hud_and_reordered_slots(self):
        expected = [('prime', 'L'), ('letter', 'E'), ('gather', 'QL'), ('load', 'L'),
                    ('bounce', 'EEE'), ('volley', 'EEE'), ('fire', 'EAAAAQ'),
                    ('volley', 'EEAEH'), ('delivery', 'EHLQ'), ('field', 'Q')]
        for team in (PARTY, ('1505', '1013', '1509', '1002')):
            for dt in (.033, .05, .1, .15, .2):
                with self.subTest(team=team, dt=dt):
                    route, visits, journal = self.drive(team, dt)
                    self.assertEqual(visits, expected)
                    self.assertEqual(route.rounds_verified, 4)
                    self.assertEqual({s for s, key in route.acknowledged if key == 'Q'}, {1, 2, 3, 4})
                    self.assertTrue(route.complete)
                    paid = [e for e in journal if e['kind'] == 'skill_feedback'
                            and e['reason'] == '资源条连续下降']
                    self.assertEqual([(x['before'], x['after']) for x in paid],
                                     [(83, 67), (67, 50), (50, 33), (33, 17), (17, 0), (50, 33)])

    def test_loss_of_sight_after_third_attack_does_not_complete_the_route(self):
        route, visits, _ = self.drive(PARTY, .05, lose_sight=True)
        self.assertIn(('fire', 'EAAA'), visits)
        self.assertEqual(route.rounds_verified, 3)
        self.assertFalse(route.complete)
