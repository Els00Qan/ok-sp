"""End-to-end automatic rotation checks. Fake frames, clock and command sink."""
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from character_rotation import HOLD_A, HOLD_E, SEQUENCES
from combat_planner import AdaptiveRotation, SkillState
from silver_match import ROLES
from team_workshop import TEAMS, automatic_rotation, free_rotation
from tests.test_rotation_feedback import FRAME, harness, tick_at
from tests.test_tactics_runtime import feedback, frames


BARS = {
    '1001': {'ammo': 100, 'charge': 15}, '1002': {'ammo': 100, 'charge': 15},
    '1006': {'experience': 100, 'instinct': 0}, '1011': {'rpm': 80},
    '1501': {'gauge': 80}, '1502': {'gauge': 60},
    '1505': {'fluff': 25, 'sugar': 50}, '1509': {'lance': 33, 'heavy': 0},
}


def party(rid, slot):
    ids = [r for r in ('1003', '1009', '1014', '1007') if r != rid][:3]
    ids.insert(slot-1, rid)
    return tuple(ids)


@contextmanager
def battle_as(rid, *, slot=1, bars=None, ready='EQ', team=None):
    values = BARS.get(rid, {}) if bars is None else bars
    meters = {(rid, k): v for k, v in values.items()}
    with harness(team or party(rid,slot), automatic_rotation(), slot=slot,
                 lit={key:True for key in ready}, meters=meters) as row:
        s, director, _, _ = row
        def bar(_, actor):
            value = s['meters'].get((actor, 'gauge'))
            return (value, False) if value is not None else None
        with patch('rotation_driver.gauge', side_effect=bar), \
                patch('rotation_driver.track_visible', return_value=True), \
                patch('rotation_driver.cannon_sight', side_effect=lambda _:s.get(
                    'sight', bool(getattr(getattr(director.rotation, 'cycle', None), 'fire_started', 0.)))), \
                patch('rotation_driver.exhausted_slot', return_value=False), \
                patch('rotation_driver.lit_skill', side_effect=lambda _,rid,k,**kw:s['lit'].get(k, False)):
            for stamp in (0.,.21,.42):
                s['clock'] = stamp
                director.match(None, stamp)
            yield row


# Independent expectations, deliberately not derived from the production table.
# The simulated opponent never flashes. Each skill dims after being delivered.
# A is a short tap, L a held attack. We stop at the first switch request.
OPENERS = {
    '1001': 'EQ', '1002': 'EQ', '1003': 'QEA', '1004': 'QEAAA',
    '1005': 'EAQ', '1006': 'EAQ', '1007': 'QE', '1008': 'EAQ',
    '1009': 'EAQ', '1010': 'Q', '1011': 'QALEAA', '1013': 'EAQ',
    '1014': 'EAAAQ', '1016': 'QA', '1501': 'QAAAA', '1502': 'EQ',
    '1503': 'EAAAQ', '1504': 'ELQ', '1505': 'QL', '1507': 'EQ',
    '1509': 'EAQ',
}
KEYS = {'attack': 'A', HOLD_A: 'L', HOLD_E: 'H', 'trial_E': 'E', 'trial_Q': 'Q'}
SWAPS = {'trial_'+str(slot) for slot in range(1, 5)}


def visit(row, *, end=60, respond=True):
    s, dr, _, actions = row
    sequence = ''
    for tick in range(5, end+1):
        before = len(actions)
        tick_at(s, dr, tick/10)
        if len(actions) == before:
            continue
        command = actions[-1]
        if command in SWAPS:
            break
        sequence += KEYS[command]
        if respond and command == 'attack' and dr.rotation.cycle.fire_started:
            # This visit starts with one steel round. Simulate its receipt.
            s['meters']['1509','lance'] = 0
        if respond and command in ('trial_Q', 'trial_E'):
            s['lit'][command[-1]] = False
            if command == 'trial_Q' and dr.rotation.cycle.rid == '1505':
                s['meters']['1505','sugar'] = 100
    return sequence


class CharacterVisits(unittest.TestCase):
    def test_all_catalogued_roles_in_all_positions(self):
        self.assertEqual(set(OPENERS), set(ROLES))
        self.assertEqual(set(OPENERS), set(SEQUENCES))
        self.assertEqual(len(ROLES), 21)
        for rid, expected in OPENERS.items():
            for slot in range(1, 5):
                with self.subTest(actor=rid, slot=slot), battle_as(rid, slot=slot) as row:
                    s, dr, journal, actions = row
                    result = visit(row)
                    self.assertEqual(dr.rotation.cycle.rid, rid)
                    self.assertTrue(result.startswith(expected), (expected, result))
                    self.assertLessEqual(result.count('Q'), 1)
                    self.assertLessEqual(result.count('E'), 1)
                    self.assertTrue(all(item['slot'] == slot for item in feedback(journal)))
                    if rid != '1501':
                        self.assertIn(actions[-1], SWAPS)
                        self.assertNotEqual(int(actions[-1][-1]), slot)
                        self.assertEqual(dr.rotation.switches, 0)
                    else:
                        self.assertFalse(set(actions) & SWAPS)

    def test_empty_visit_has_no_phantom_tap_before_the_first_actor(self):
        for rid in ROLES:
            with self.subTest(actor=rid), battle_as(rid, ready='') as row:
                result = visit(row)
                self.assertEqual(result, 'A'*SEQUENCES[rid].build)
                self.assertIn(row[3][-1], SWAPS)
                self.assertLess(row[0]['clock']-row[1].rotation.entered, 1.45)

    def test_existing_presets_and_custom_plans_keep_their_distinct_scope(self):
        for name, (_, roster) in TEAMS.items():
            with self.subTest(name=name), battle_as(roster[0], team=roster) as row:
                self.assertEqual(row[1].plan['team'], name)
                self.assertIsNotNone(row[1].rotation.cycle)
            with harness(roster, automatic_rotation()['plans'][name]) as (s, dr, _, _):
                dr.match(FRAME, 0)
                dr.match(FRAME, .25)
                self.assertFalse(dr.automatic)
                self.assertIsNone(dr.rotation.cycle)

    def test_calibrated_short_e_never_spends_a_missing_or_empty_cost(self):
        for rid in ('1001', '1002', '1006', '1501', '1502', '1509'):
            for level in (None, 0):
                bars = {k: level for k in BARS[rid]}
                with self.subTest(rid=rid, level=level), battle_as(rid, bars=bars, ready='E') as row:
                    result = visit(row)
                    self.assertNotIn('E', result)
                    self.assertNotIn('H', result)
                    self.assertEqual('L' in result, rid == '1509' and level == 0)

    def test_detectives_allow_at_most_three_measured_shots_then_gravity(self):
        for rid in ('1001', '1002'):
            with self.subTest(actor=rid), battle_as(rid, ready='E') as (s, dr, j, a):
                for tick in range(5, 41):
                    n = len(a)
                    tick_at(s, dr, tick/10)
                    if len(a) != n and a[-1] == 'trial_E':
                        spent = a.count('trial_E')
                        s['meters'][rid,'ammo'] = round((6-spent)*100/6)
                        if spent == 3:
                            s['meters'][rid,'charge'] = 100
                    if a and a[-1] in SWAPS:
                        break
                self.assertEqual([key for key in a if key not in SWAPS and key != 'attack'],
                                 ['trial_E']*3+[HOLD_E])
                self.assertEqual(sum(f['reason'] == '资源条连续下降' for f in feedback(j)), 3)

    def test_detectives_spend_only_one_reload_tap_and_resample_before_switching(self):
        for rid in ('1001','1002'):
            for refill, charge in ((0,60),(17,60),(0,100),(0,None)):
                with self.subTest(actor=rid,ammo=refill,meter=charge), battle_as(
                        rid,bars={'ammo':17,'charge':60},ready='E') as (s,d,_,a):
                    for i in range(10,33):
                        n=len(a)
                        tick_at(s,d,i*.05)
                        if len(a)==n:
                            continue
                        if a[-1]=='trial_E':
                            if a.count('trial_E')==2:
                                break
                            s['meters'][rid,'ammo']=0
                            s['meters'][rid,'charge']=charge
                        elif a[-1]=='attack':
                            s['meters'][rid,'ammo']=refill
                        elif a[-1] in SWAPS or a[-1]==HOLD_E:
                            break
                    if charge==100:
                        self.assertEqual(a,['trial_E',HOLD_E])
                    elif refill:
                        self.assertEqual(a,['trial_E','attack','trial_E'])
                    elif charge is None:
                        self.assertFalse(set(a) & SWAPS)
                        self.assertEqual(a.count('trial_E'),1)
                    else:
                        self.assertEqual(a[:2],['trial_E','attack'])
                        self.assertEqual(len(a),3)
                        self.assertIn(a[2],SWAPS)

    def test_only_verified_full_reactor_breaks_ties_without_overriding_a_lit_skill(self):
        party=('1003','1008','1503','1501')
        r=AdaptiveRotation(SkillState(party,{}),automatic=True)
        r.configure(party,free_rotation(party))
        r.observe(0.,1,False,False)
        r.observe(.1,1,False,False)
        def choice(t,full):
            r.observe_resource(t,1,{},reactor=full)
            return max((2,3),key=lambda i:r.priority(i,t,1))
        self.assertEqual(choice(.15,True),2)
        self.assertEqual(choice(.21,True),3)
        r.state.record_icons(2,.24,False,True)
        self.assertEqual(choice(.25,True),2)
        r.state.icons.clear()
        self.assertEqual(choice(.29,None),2)
        self.assertEqual(choice(.32,True),2)
        self.assertEqual(choice(.80,True),2)

    def test_support_handoff_ends_on_finished_hold_or_confirmed_dark_pair(self):
        for rid in ('1001','1002'):
            for charge, icon in ((10,False),(100,True),(10,None)):
                team=('1013',rid,'1003','1009')
                with self.subTest(actor=rid,icon=icon), battle_as(
                        '1013',team=team,ready='Q') as (s,dr,_,a):
                    for tick in range(10,52):
                        before=len(a)
                        tick_at(s,dr,tick*.05)
                        if len(a)==before:
                            continue
                        if a[-1]=='trial_Q':
                            s['lit'].clear()
                        elif a[-1]==HOLD_E:
                            s['meters'][rid,'charge']=0  # successful gravity release
                        elif a[-1] in SWAPS:
                            if dr.rotation.slot!=1:
                                break
                            self.assertEqual(a[-1],'trial_2')
                            s['slot']=2
                            s['lit']={'E':icon,'Q':False}
                            s['meters']={(rid,'ammo'):0,(rid,'charge'):charge}
                    self.assertEqual(a[:2],['trial_Q','trial_2'])
                    if icon is None:
                        self.assertFalse(set(a[2:]) & SWAPS)
                        self.assertIsNotNone(dr.rotation.tactics.burst)
                    else:
                        self.assertEqual(a[2:-1],[HOLD_E] if charge==100 else ['attack']*2)
                        self.assertIn(a[-1],SWAPS-{'trial_2'})
                        self.assertLessEqual(s['clock']-dr.rotation.entered,.95)

    def test_empty_handoff_rechecks_cost_even_if_e_glyph_stays_lit(self):
        for rid, empty, unknown in (('1509',{'lance':0,'heavy':0},'heavy'),
                                    ('1002',{'ammo':0,'charge':10},'charge'),
                                    ('1006',{'experience':0,'instinct':0},'instinct')):
            for mode in ('empty','unclear','refilled'):
                team=('1502',rid,'1003','1016')
                with self.subTest(actor=rid,mode=mode), battle_as(
                        '1502',team=team,ready='Q') as (s,d,_,a):
                    for i in range(10,90 if rid=='1509' else 64):
                        before=len(a)
                        tick_at(s,d,i/20)
                        if len(a)==before:
                            continue
                        if a[-1]=='trial_Q':
                            s['lit'].clear()
                        elif a[-1] in SWAPS:
                            if d.rotation.slot!=1:
                                break
                            self.assertEqual(a[-1],'trial_2')
                            s['slot']=2
                            s['lit']={'E':True,'Q':False}
                            s['meters']={(rid,k):v for k,v in empty.items()}
                        elif a[-1]==(HOLD_A if rid=='1509' else 'attack'):
                            if mode=='unclear':
                                s['meters'][rid,unknown]=None
                            elif mode=='refilled':
                                s['meters'][rid,next(iter(empty))]=100
                        elif a[-1]=='trial_E':
                            break
                    self.assertEqual(a[:2],['trial_Q','trial_2'])
                    if mode=='empty':
                        self.assertIn(a[-1],SWAPS-{'trial_2'})
                        self.assertNotIn('trial_E',a)
                        age=s['clock']-d.rotation.entered
                        if rid=='1509':
                            self.assertEqual(a[2:-1],[HOLD_A])
                            self.assertGreaterEqual(age,2.15)
                            self.assertLessEqual(age,2.55)
                        else:
                            self.assertLessEqual(age,1.55)
                    elif mode=='unclear':
                        self.assertFalse(set(a[2:]) & SWAPS)
                        self.assertNotIn('trial_E',a)
                        self.assertIsNotNone(d.rotation.tactics.burst)
                    else:
                        self.assertEqual(a[-1],'trial_E')

    def test_detective_waits_for_delayed_round_drop_before_accepting_a_dim_receipt(self):
        with battle_as('1002', ready='E') as (s, d, j, a):
            frames(s, d, 5, 8)
            s['lit']['E'] = False
            tick_at(s, d, .85)
            tick_at(s, d, .90)
            self.assertFalse(feedback(j))
            s['meters']['1002','ammo'] = 83
            for t in (.95, 1., 1.05):
                tick_at(s, d, t)
            s['lit']['E'] = True
            frames(s, d, 11, 14)
            self.assertEqual(feedback(j)[0]['reason'], '资源条连续下降')
            self.assertEqual(a.count('trial_E'), 2)

    def test_stuck_lit_does_not_retrigger_or_claim_a_hit(self):
        for rid in ('1001','1002','1005','1008','1010','1503','1504'):
            with self.subTest(rid=rid), battle_as(rid, ready='E') as row:
                result = visit(row, respond=False)
                self.assertEqual(result.count('E'), 1)
                self.assertNotIn('L', result)
                self.assertFalse(any(x['reason'] in ('资源条连续下降','图标已连续两帧变暗')
                                     for x in feedback(row[2])))

    def test_new_segments_only_follow_a_real_receipt_and_two_new_lit_frames(self):
        for rid, limit in (('1005',2), ('1008',2), ('1010',3), ('1503',3)):
            with self.subTest(rid=rid), battle_as(rid, ready='E') as (s, d, j, a):
                last = None
                for tick in range(5, 77):
                    if last is not None:
                        s['lit']['E'] = tick-last >= 3
                    n = len(a)
                    tick_at(s, d, tick/10)
                    if len(a) > n and a[-1] == 'trial_E':
                        if last:
                            self.assertGreaterEqual(tick-last, 4)
                        last = tick
                    if a and a[-1] in SWAPS:
                        break
                self.assertEqual(a.count('trial_E'), limit)
                self.assertEqual(len(feedback(j)), limit)

    def test_rex_after_q_rechecks_e_but_does_not_fill_the_whole_dark_window(self):
        for state in ('dark','lit','missing'):
            with self.subTest(state=state), battle_as('1503') as (s,d,j,a):
                ult=None
                for n in range(500,3500,50):
                    if ult is not None:
                        if state=='lit' and n-ult>=650:
                            s['lit']['E']=True
                        if state=='missing' and n-ult>=400:
                            s['lit']['E']=None
                    before=len(a)
                    tick_at(s,d,n/1000)
                    if before==len(a):
                        continue
                    if a[-1] in ('trial_Q','trial_E'):
                        s['lit'][a[-1][-1]]=False
                    if a[-1]=='trial_Q':
                        ult=n
                    if a[-1] in SWAPS or a.count('trial_E')==2:
                        break
                self.assertEqual(a[:5],['trial_E','attack','attack','attack','trial_Q'])
                if state=='lit':
                    self.assertEqual(a[-1],'trial_E')
                    self.assertGreaterEqual(n-ult,700)
                elif state=='dark':
                    self.assertIn(a[-1],SWAPS)
                    self.assertLessEqual(n-ult,900)
                    self.assertLessEqual(a[5:].count('attack'),2)
                else:
                    self.assertFalse(set(a) & SWAPS)
                    self.assertEqual(a.count('trial_E'),1)

    def test_empty_ting_loads_then_uses_only_observed_new_ammo(self):
        with battle_as('1509', bars={'lance': 0, 'heavy': 0}) as (s, d, j, a):
            frames(s, d, 5, 15)
            self.assertEqual(a, [HOLD_A])
            s['meters']['1509','heavy'] = 100
            for i in range(16,25):
                tick_at(s, d, i/10)
                if a[-1] == 'trial_E':
                    break
            self.assertEqual(a, [HOLD_A, 'trial_E'])
            s['lit']['E'] = False
            for tick in range(i+1, 46):
                tick_at(s, d, tick/10)
                if a[-1] == 'attack':
                    s['meters']['1509','heavy'] = 0
                if a[-1] == 'trial_Q':
                    break
            self.assertEqual(a[1:], ['trial_E', 'attack', 'trial_Q'])
            self.assertEqual(a.count(HOLD_A), 1)

    def test_ashley_outside_preset_waits_before_e_and_never_repeats_q(self):
        with battle_as('1501', slot=4) as (s, d, j, a):
            frames(s, d, 5, 8)
            s['lit']['Q'] = False
            frames(s, d, 9, 12)
            s['lit']['Q'] = True
            frames(s, d, 13, 56)
            self.assertTrue(d.rotation.in_burst(4, 5.6))
            self.assertNotIn('trial_E', a)
            frames(s, d, 57, 126)
            self.assertEqual(a.count('trial_E'), 1)
            self.assertEqual(a.count('trial_Q'), 1)
            self.assertFalse(set(a) & SWAPS)
            self.assertFalse(d.rotation.in_burst(4, 12.9))

    def test_moge_early_automatic_handoff_reserves_slot_but_is_not_a_q_receipt(self):
        with battle_as('1507', ready='Q') as (s, d, j, a):
            frames(s, d, 5, 8)
            self.assertEqual(a, ['trial_Q'])
            s['slot'] = 3
            s['lit'] = {}
            frames(s, d, 9, 13)
            self.assertEqual(d.rotation.slot, 3)
            self.assertEqual(d.rotation.switches, 0)
            self.assertEqual(d.rotation.score(1, 'E', 15.7), 0)
            self.assertGreater(d.rotation.score(1, 'E', 15.9), 0)
            self.assertEqual(feedback(j)[0]['reason'], '切人，停止复核')


class ChargeAndDefend(unittest.TestCase):
    def test_full_charge_only_after_a_matching_fresh_pair_and_clear_e_icon(self):
        for rid, name in (('1001','charge'), ('1002','charge'), ('1006','instinct')):
            with self.subTest(rid=rid), battle_as(rid, bars={name:100}, ready='E') as (s,d,j,a):
                frames(s, d, 5, 7)
                s['meters'][rid,name] = None
                tick_at(s, d, .8)
                s['meters'][rid,name] = 100
                tick_at(s, d, .9)
                self.assertNotIn(HOLD_E, a)
                frames(s, d, 10, 14)
                self.assertEqual(a.count(HOLD_E), 1)
                self.assertEqual(d.rotation.cycle.held, HOLD_E)
                self.assertFalse(a[a.index(HOLD_E)+1:])
                frames(s, d, 15, 22)
                self.assertNotIn('trial_E', a)
                self.assertEqual(a.count(HOLD_E), 1)

    def test_guko_needs_dark_then_sustained_bright_not_constant_or_noise(self):
        for icons, count in (('11111111',0),('00111111',1),('00?11111',0),
                             ('?0111111',0),('0010?111',0)):
            with self.subTest(icons=icons), battle_as('1016', ready='') as (s,d,j,a):
                frames(s, d, 5, 6)
                for i, visible in enumerate(icons):
                    s['lit']['E'] = {'0':False, '1':True, '?':None}[visible]
                    tick_at(s, d, .7+i*.075)
                self.assertNotIn('trial_E', a)
                self.assertEqual(a.count(HOLD_E), count)

    def test_false_charge_is_not_armed_by_a_different_bar_or_an_uncertain_actor(self):
        for rid, bars in (('1011',{'rpm':33}), ('1505',{'sugar':75, 'fluff':0})):
            with self.subTest(rid=rid), battle_as(rid, bars=bars, ready='Q') as (s,d,j,a):
                frames(s, d, 5, 8)
                s['lit']['Q'] = False
                frames(s, d, 9, 25)
                self.assertNotIn(HOLD_A, a)
        with battle_as('1002', bars={'charge':100}) as (s,d,j,a):
            frames(s, d, 5, 8)
            s['team'] = ('1001', *s['team'][1:])
            tick_at(s, d, .9)
            self.assertNotIn(HOLD_E, a)
            self.assertIsNone(d.rotation)

    def test_defense_clears_charge_and_does_not_repeat_on_a_late_receipt(self):
        for edge in ('guard', 'dodge'):
            with self.subTest(edge=edge), battle_as('1504',ready='E') as (s,d,j,a):
                frames(s, d, 5, 8)
                self.assertEqual(a, ['trial_E'])
                d.interrupt(.81, defense=edge)
                s['lit']['E'] = False
                frames(s, d, 9, 16)
                self.assertNotIn(HOLD_A, a)
                self.assertEqual(a.count('trial_E'), 1)
            with self.subTest(during=edge), battle_as('1001', bars={'charge':100}, ready='E') as (s,d,j,a):
                frames(s, d, 5, 10)
                self.assertEqual(a.count(HOLD_E), 1)
                trace = []
                with patch.object(d.holds, 'release', side_effect=lambda *args:trace.append('up') or True):
                    ctl = Mock(pending=False, details={})
                    self.assertFalse(d.control(FRAME, 1.05, None, Mock(), s['dispatch'], 0,
                                               {edge:True}, lambda:True, FRAME.shape, ctl, edge))
                    self.assertTrue(trace)
                    self.assertFalse(d.rotation.cycle.held)
                frames(s, d, 11, 22)
                self.assertEqual(a.count(HOLD_E), 1)

    def test_a_rejected_hold_never_loops_or_becomes_a_short_cast(self):
        for pressed in (True,False):
            with self.subTest(pressed=pressed), battle_as('1006',bars={'instinct':100},
                                                         ready='E') as (s, d, j, a):
                def reject(_, key, seen, opts, *args):
                    if key == HOLD_E:
                        opts['attempt'].pressed = pressed
                        return False
                    return True
                s['dispatch_impl'] = reject
                frames(s, d, 5, 25)
                self.assertEqual(a.count(HOLD_E), 1)
                self.assertNotIn('trial_E', a)
                self.assertFalse(d.rotation.cycle.held)
                self.assertFalse(any(row['delivered'] for row in feedback(j)))

    def test_q_movie_can_resume_but_cannot_spend_stale_sugar(self):
        for level in (0,100):
            with self.subTest(level=level), battle_as('1505',ready='Q') as (s,d,j,a):
                frames(s,d,5,8)
                d.interrupt(.9, lost=True)
                s['lit']['Q'] = False
                s['meters']['1505','sugar'] = level
                frames(s,d,24,32)
                self.assertEqual(a.count(HOLD_A), int(level == 100))
                self.assertEqual(a.count('trial_Q'), 1)

    def test_switch_retry_requires_two_fresh_matching_frames_after_a_gap(self):
        with battle_as('1014', ready='') as (s,d,j,a):
            frames(s,d,5,15)
            self.assertIn(a[-1], SWAPS)
            request = a[-1]
            tick_at(s,d,2.55)
            self.assertEqual(a.count(request), 1)
            tick_at(s,d,2.63)
            self.assertEqual(a.count(request), 2)
            self.assertEqual(d.rotation.switches, 0)
            s['slot'] = int(request[-1])
            frames(s,d,27,28)
            self.assertEqual(d.rotation.switches, 1)
            self.assertEqual(a[-1], request)

    def test_dark_allies_do_not_cause_an_infinite_round_robin(self):
        r = AdaptiveRotation(SkillState(party('1004', 1), {}), automatic=True)
        r.configure(r.state.roster, free_rotation(r.state.roster))
        slot = 1
        for i in range(100):
            now = i/10
            r.state.record_icons(slot, now, False, False)
            r.observe_resource(now, slot, {})
            key = r.observe(now, slot, False, False)
            if key and key.isdigit():
                self.assertNotEqual(int(key), slot)
                slot = int(key)
            elif key == 'tap':
                r.sent(now, key)
        self.assertLessEqual(r.switches, 4)
        self.assertGreaterEqual(r.switches, 3)


class ReviewAndLanguage(unittest.TestCase):
    def test_typed_held_skill_is_one_cast_in_memory_and_in_export(self):
        from combat_review import character_summary
        from replay import load_jsonl, to_jsonl
        with battle_as('1002', bars={'charge':100}, ready='E') as (s, d, j, actions):
            frames(s,d,5,17)
            self.assertEqual(actions.count(HOLD_E), 1)
            live = j.snapshot()
            exported = load_jsonl(to_jsonl(live))
            for events in (live,exported):
                summary = character_summary(events)
                row = next(x for x in summary if x['slot']==1)
                self.assertEqual((row['e_inputs'], row['hold_e_inputs']), (1,1))

    def test_named_and_free_party_follow_ups_count_taps_once(self):
        from combat_review import review_timeline
        from replay import load_jsonl, to_jsonl
        for team in ('free',*TEAMS):
            rows = [
                dict(reason='切人已确认'),
                dict(key='tap',sent=True,combat_action='tap'),
                dict(key='attack',sent=True,combat_action='attack',held_skill=True),
                dict(key='tap',sent=False,combat_action='tap'),
                dict(kind='rotation_tap',sent=True),
                dict(key='holdE',sent=True,skill='holdE',held_skill=True),
                dict(slot=4,reason='切人已确认'),
            ]
            rows = [dict(dict(kind='rotation',team=team,automatic=True,slot=3,
                              time=2.+i*.2,seq=4+i), **r) for i,r in enumerate(rows)]
            for events in (rows,load_jsonl(to_jsonl(rows))):
                segment = review_timeline(events)[0]['_visit']
                self.assertEqual((segment.taps,segment.e,segment.q), (2,1,0))
            if team!='free':
                for r in rows:
                    r.pop('automatic')
                self.assertNotIn('_visit',review_timeline(rows)[0])

    def test_english_review_covers_every_opener_and_dynamic_switch_explanation(self):
        import i18n
        self.addCleanup(i18n.set_language, i18n.get_language())
        i18n.set_language('en_US')
        reasons = {'已确认 4 号位力竭，其余队友继续循环', '梭闪先铺垫，保留雾宁绝技',
                   '雷可司，技能再次就绪，衔接第 2 段', '汀思黎，第三段蓄力，重新核对钢弹',
                   '海基，势能已满，蓄力释放', '古科，飞萤技能由暗转亮，蓄力释放'}
        for rid in OPENERS:
            with battle_as(rid) as row:
                visit(row)
                reasons.update(x['reason'] for x in row[2].snapshot() if x['kind']=='rotation')
        for message in sorted(reasons):
            with self.subTest(message=message):
                self.assertNotRegex(i18n.combat_text(message), '[一-龥]')
