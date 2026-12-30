"""Offline runtime regressions for adaptive rotation resources and feedback.

All screens, clocks and inputs are simulated. No capture, desktop or game
process is touched.
"""
from contextlib import ExitStack, contextmanager
import unittest
from unittest.mock import Mock, patch

import numpy as np

from combat_planner import AdaptiveRotation, SkillState
from replay import Journal
from rotation_driver import Director
from rotation_trial import CINDERELLA, DETECTIVE, LONGWIND
from team_workshop import automatic_rotation, preset


FRAME = np.zeros((720, 1280, 3), np.uint8)


def adaptive(team):
    return dict(preset(team), adaptive=True)


@contextmanager
def harness(team, plan, *, slot=1, lit=None, meters=None):
    journal = Journal()
    director = Director(plan, journal, Mock())
    state = {
        'team': team, 'slot': slot, 'lit': dict(lit or {}),
        'meters': dict(meters or {}), 'clock': 0.0,
        'dispatch_impl': None,
    }
    actions = []

    def read_team(_img):
        return state['team']

    def active_slot(_img):
        return state['slot']

    def lit_skill(_img, _rid, key, use_ring=False):
        value = state['lit'].get(key, False)
        return value(_rid) if callable(value) else bool(value)

    def slot_meter(_img, rid, name):
        return state['meters'].get((rid, name))

    def dispatch(h, action, seen, opts, valid, shape):
        actions.append(action)
        impl = state['dispatch_impl']
        return True if impl is None else impl(h, action, seen, opts, valid, shape)

    state['dispatch'] = dispatch
    with ExitStack() as stack:
        stack.enter_context(patch('rotation_driver.read_team', side_effect=read_team))
        stack.enter_context(patch('rotation_driver.active_slot', side_effect=active_slot))
        stack.enter_context(patch('rotation_driver.lit_skill', side_effect=lit_skill))
        stack.enter_context(patch('rotation_driver.slot_meter', side_effect=slot_meter))
        stack.enter_context(patch('rotation_driver.gauge', return_value=None))
        stack.enter_context(patch('rotation_driver.down', return_value=False))
        stack.enter_context(patch('rotation_driver.time.monotonic',
                                  side_effect=lambda: state['clock']))
        stack.enter_context(patch('combat_planner.read_seconds', return_value=None))
        yield state, director, journal, actions


def confirm(state, director):
    assert not director.match(FRAME, 0.0)
    assert director.match(FRAME, 0.25)


def decide_at(state, director, now):
    state['clock'] = now
    return director.decide(FRAME, now, None)


def tick_at(state, director, now):
    state['clock'] = now
    return director.tick(FRAME, now, None, Mock(), state['dispatch'], 0, {},
                         lambda: True, FRAME.shape)


class FreeRotationTests(unittest.TestCase):
    lineup = ('1001', '1509', '1013', '1505')

    def start(self, state, director):
        for stamp in (0., .21):
            self.assertFalse(director.match(FRAME, stamp))
        self.assertTrue(director.match(FRAME, .42))
        self.assertIsInstance(director.rotation, AdaptiveRotation)
        self.assertEqual(director.plan['team'], 'free')

    def test_unlisted_party_uses_the_current_skills_no_script_or_long_press(self):
        with harness(self.lineup, automatic_rotation(), lit={'E':True, 'Q':True},
                     meters={('1001','ammo'):83}) as (state, d, journal, actions):
            with patch('rotation_driver.exhausted_slot',return_value=False):
                skill_tick = None
                for i in range(38):
                    self.assertTrue(tick_at(state,d,i*.1))
                    if skill_tick is None and actions and actions[-1]=='trial_E':
                        skill_tick = i
                    if actions and actions[-1]=='trial_2':
                        break
                # The unchanged HUD never confirms E. Observe its full feedback
                # window, then promptly give way without reissuing the skill.
                self.assertIsNotNone(skill_tick)
                self.assertIn(i-skill_tick, (15,16,17))
            self.assertEqual(d.roster, self.lineup)
            self.assertEqual(d.plan['roles'], dict.fromkeys(self.lineup,'EQ'))
            self.assertNotIn('axis', d.plan)
            # No speculative normal attack ahead of the actual opener.
            self.assertEqual(actions, ['trial_Q','trial_E','trial_2'])
            self.assertFalse(any('灰姑娘' in c.args[0] for c in d.emit.call_args_list))
            self.assertTrue(any(t.get('roster')==list(self.lineup) for t in journal.snapshot()))

    def test_team_evidence_must_be_distinct_and_consecutive(self):
        with harness(self.lineup,automatic_rotation()) as (state,d,_,actions):
            self.assertFalse(d.match(FRAME, .1))
            self.assertFalse(d.match(FRAME, .1, fresh=True))
            self.assertFalse(d.match(FRAME, .32))
            state['team']=None
            self.assertFalse(d.match(FRAME, .55))
            state['team']=self.lineup
            self.assertFalse(d.match(FRAME, .85))
            self.assertFalse(d.match(FRAME, 2.85))
            self.assertFalse(d.match(FRAME, 3.1))
            self.assertTrue(d.match(FRAME, 3.35))
            self.assertFalse(actions)

    def test_one_unstable_portrait_after_q_is_not_a_confirmed_switch(self):
        with harness(self.lineup,automatic_rotation()) as (state,d,journal,_):
            self.start(state,d)
            d.rotation.slot=d.rotation.candidate=4
            d.feedback=(4,'Q',.5,0)
            d.q_animation=True
            state['slot']=1
            decide_at(state,d,2.9)
            self.assertIsNotNone(d.feedback)
            state['slot']=4
            decide_at(state,d,3.)
            decide_at(state,d,3.08)
            rows=[e for e in journal.snapshot() if e['kind']=='skill_feedback']
            self.assertEqual([(e['slot'],e['skill'],e['reason']) for e in rows],
                             [(4,'Q','图标已连续两帧变暗')])

    def test_stable_new_slot_closes_feedback_without_reusing_its_resource(self):
        with harness(self.lineup,automatic_rotation()) as (state,d,journal,_):
            self.start(state,d)
            d.rotation.slot=d.rotation.candidate=1
            d.feedback=(1,'E',.5,0)
            d.meter_at_cast=(100,False)
            state['slot']=2
            decide_at(state,d,.65)
            decide_at(state,d,.74)
            self.assertIsNone(d.feedback)
            row=next(e for e in journal.snapshot() if e['kind']=='skill_feedback')
            self.assertEqual((row['skill'],row['reason'],row['after']),('E','切人，停止复核',None))

    def test_unknown_duplicate_or_two_detectives_only_pulse_and_do_not_spam(self):
        for roster in (None, self.lineup[:3], ('1001',)*4, ('bad', *self.lineup[1:]),
                       ('1002','1001',*self.lineup[2:])):
            with self.subTest(team=roster),harness(roster,automatic_rotation(),lit={'E':True,'Q':True}) as (state,d,journal,actions):
                for i in range(50):self.assertTrue(tick_at(state,d,.1*i))
                self.assertIsNone(d.rotation)
                self.assertEqual(set(actions), {'attack'})
                self.assertLessEqual(len(actions),18)
                self.assertLessEqual(d.emit.call_count,1)
                self.assertLessEqual(sum(t['kind']=='rotation' for t in journal.snapshot()),1)

    def test_missing_hero_does_not_authorize_cached_generic_skill_or_switch(self):
        for lit in ({'Q':True},{}):
            with self.subTest(lit=lit),harness(self.lineup,automatic_rotation(),lit=lit) as (state,d,_,actions):
                self.start(state,d)
                for t in (.5,.6,.7):tick_at(state,d,t)
                state['team']=None
                for t in (.8,1.,3.1,3.4):tick_at(state,d,t)
                # With no action in hand the initial fallback is delayed.
                # An already verified actor can still finish its build taps.
                self.assertEqual(actions, [] if lit else ['attack','attack'])
                self.assertIsNone(d.verified)

    def test_new_free_roster_does_not_inherit_cooldowns_or_resource_evidence(self):
        with harness(self.lineup,automatic_rotation()) as (state,d,_,_):
            self.start(state,d)
            old=d.rotation
            d.skills.ends[1,'Q']=100.
            state['team']=('1509','1013','1002','1505')
            for now in (1.,1.25,1.5):d.match(FRAME,now,fresh=True)
            self.assertIsNotNone(d.rotation)
            self.assertIsNot(d.rotation,old)
            self.assertEqual(d.skills.roster,state['team'])
            self.assertFalse(d.skills.ends)
            self.assertIsNone(d.bars)

    def test_preset_and_manual_selection_stay_separate(self):
        for team in (DETECTIVE,LONGWIND,CINDERELLA):
            with harness(team,automatic_rotation()) as (state,d,_,_):
                confirm(state,d)
                self.assertNotEqual(d.plan['team'],'free')
        with harness(self.lineup,preset('detective')) as (_,d,_,_):
            self.assertFalse(any(d.match(FRAME,t,fresh=True) for t in (0.,.3,.6,1.)))
            self.assertIsNone(d.rotation)

    def test_missed_switch_rotates_once_then_waits_for_real_handoff(self):
        with harness(self.lineup,automatic_rotation()) as (state,d,_,actions):
            with patch('rotation_driver.exhausted_slot',return_value=False):
                for i in range(400):tick_at(state,d,i*.10)
                self.assertEqual([k for k in actions if k!='attack'],
                                 ['trial_2']*3+['trial_3']*3+['trial_4']*3)
                self.assertEqual(d.rotation.missed_switches,{2,3,4})
                state['slot']=2
                for i in range(6):tick_at(state,d,41+i*.10)
                self.assertEqual(d.rotation.slot,2)
                self.assertFalse(d.rotation.missed_switches)
                self.assertFalse(d.rotation.quiet_visits)

    def test_free_team_revisits_a_dark_slot_less_often_but_not_forever(self):
        with harness(self.lineup,automatic_rotation()) as (state,d,_,actions):
            self.start(state,d)
            r=d.rotation
            for i in range(27):
                key=r.observe(1.+i*.1,2,False,False)
                if key and key.isdigit():break
            self.assertEqual(key,'3')
            self.assertFalse(r.quiet_visits)
            # The actor now hands off earlier. Anchor backoff to the actual
            # arrival, without an artificial two-second gap in observation.
            self.assertLess(i,16)
            arrived=1.+i*.1+.2
            r.observe(arrived-.1,3,False,False)
            r.observe(arrived,3,False,False)
            self.assertEqual(r.quiet_visits[2],(1,arrived))
            self.assertEqual(r.best_action(2,arrived+7.99),0)
            self.assertGreater(r.best_action(2,arrived+8.01),0)
            r.quiet_visits[2]=(2,14.)
            self.assertEqual(r.best_action(2,29.),0)
            self.assertGreater(r.best_action(2,30.),0)
            r.quiet_visits[2]=(3,34.)
            self.assertEqual(r.best_action(2,53.),0)
            self.assertGreater(r.best_action(2,54.),0)
            r.state.ends[2,'Q']=40.
            self.assertGreater(r.best_action(2,40.1),0)
            r.observe(40.4,2,False,True)
            r.observe(40.5,2,False,True)
            self.assertNotIn(2,r.quiet_visits)
            self.assertEqual(actions,[])

    def test_dark_probe_does_not_change_presets_or_count_an_interrupted_visit(self):
        for team,plan in ((self.lineup,automatic_rotation()), (CINDERELLA,adaptive('cinderella'))):
            with self.subTest(team=team),harness(team,plan) as (state,d,_,actions):
                if team==self.lineup:self.start(state,d)
                else:confirm(state,d)
                r=d.rotation
                for i in range(15):r.observe(1.+i*.1,2,False,False)
                if team==self.lineup:r.interrupt(2.5)
                r.observe(3.,3,False,False)
                r.observe(3.1,3,False,False)
                self.assertEqual(r.slot,3)
                self.assertFalse(r.quiet_visits)

    def test_filler_respects_manual_keys_focus_and_defense(self):
        from types import SimpleNamespace
        with harness(None,automatic_rotation()) as (state,d,_,actions):
            with patch('rotation_driver.down',return_value=True):
                self.assertTrue(tick_at(state,d,.1))
            attack=Mock()
            state['clock']=.2
            self.assertTrue(d.tick(FRAME,.2,None,attack,state['dispatch'],0,{},lambda:False,None))
            state['clock']=.3
            self.assertFalse(d.control(FRAME,.3,None,attack,state['dispatch'],0,{'guard':True},
                                       lambda:True,None,SimpleNamespace(pending=False),'guard'))
            self.assertTrue(tick_at(state,d,.4))
            self.assertFalse(actions)
            self.assertTrue(tick_at(state,d,.65))
            self.assertEqual(actions,['attack'])


class DetectivePresetTests(unittest.TestCase):
    def test_both_presets_accept_haiji_and_use_the_actual_portrait(self):
        for key, template in (('detective', DETECTIVE), ('longwind', LONGWIND)):
            roster = ('1002', *template[1:])
            for ammo in (None, 0, 50):
                with self.subTest(key=key, ammo=ammo), harness(
                        roster, automatic_rotation(), lit={'E': True},
                        meters={('1002', 'ammo'): ammo, ('1002', 'charge'): 45}) as (state, d, _, _):
                    confirm(state, d)
                    self.assertEqual(d.plan['team'], key)
                    self.assertEqual(d.roster, roster)
                    self.assertEqual(d.skills.roster, roster)
                    keys = [decide_at(state, d, t) for t in (.3, .4, .5, .6, .7)]
                    self.assertEqual(d.bars, {'ammo': ammo, 'charge': 45})
                    self.assertEqual('E' in keys, bool(ammo))

    def test_fixed_rotation_keeps_support_visits_and_both_meters(self):
        for key, template in (('detective', DETECTIVE), ('longwind', LONGWIND)):
            roster = ('1002', *template[1:])
            with self.subTest(key=key), harness(
                    roster, preset(key), meters={('1002', 'ammo'): 67,
                                                 ('1002', 'charge'): 89}) as (state, d, _, _):
                confirm(state, d)
                decide_at(state, d, .3)
                self.assertEqual(d.rotation.resources, (4, 89, False))
                self.assertEqual(set(d.rotation.sequence),
                                 {1, 2} if key == 'detective' else {1, 2, 3, 4})

    def test_haiji_uses_preset_skills_buffs_and_local_steps_without_overwriting_it(self):
        plan = preset('detective')
        plan['roles']['1001'] = 'Q'
        plan['buffs'] = {'1001': 12, '1509': 5}
        plan['axis'] = dict(version=1, steps=[
            dict(role='1001', action='Q', duration_ms=800),
            dict(role='1509', action='E', duration_ms=500)])
        roster = ('1002', *DETECTIVE[1:])
        with harness(roster, plan) as (state, d, _, _):
            confirm(state, d)
            self.assertEqual(d.rotation.steps, (('1002', 'Q', 800), ('1509', 'E', 500)))
            self.assertEqual(d.rotation.skills[1], 'Q')
            self.assertEqual(d.skills.duration, {1: 12, 2: 5, 3: 0, 4: 0})
            self.assertEqual(d.plan, plan)
            state['team'] = DETECTIVE
            self.assertFalse(d.match(FRAME, 3.0))
            self.assertTrue(d.match(FRAME, 3.25))
            self.assertEqual(d.rotation.steps[0], ('1001', 'Q', 800))
            self.assertEqual(d.skills.duration[1], 12)

    def test_two_detectives_wrong_positions_or_unconfirmed_swap_cannot_start(self):
        with harness(DETECTIVE, automatic_rotation()) as (state, d, _, actions):
            self.assertFalse(d.match(FRAME, 0))
            state['team'] = ('1002', *DETECTIVE[1:])
            self.assertFalse(d.match(FRAME, .25))
            self.assertIsNone(d.rotation)
            for roster in (('1002', '1001', *DETECTIVE[2:]),
                           ('1001', '1002', *LONGWIND[2:]),
                           ('1509', '1002', *LONGWIND[2:]),
                           ('1002', '1509', '1011', '1014')):
                state['team'] = roster
                for t in (1., 2.):
                    self.assertFalse(d.match(FRAME, t, fresh=True))
                self.assertIsNone(d.rotation)
            self.assertFalse(actions)


class ResourceFeedbackTests(unittest.TestCase):
    def test_calibrated_roles_reach_strategy_and_journal(self):
        cases = (
            ('detective', DETECTIVE, 1, '1001', 50,
             {('1001', 'ammo'): 50, ('1001', 'charge'): 25}),
            ('longwind', LONGWIND, 2, '1509', 67,
             {('1509', 'lance'): 67}),
        )
        for team, roster, slot, rid, value, meters in cases:
            with self.subTest(team=team):
                with harness(roster, adaptive(team), slot=slot,
                             lit={'E': False, 'Q': False}, meters=meters) as (state, d, journal, _):
                    confirm(state, d)
                    for now in (.3, .4, .5, .6):
                        decide_at(state, d, now)
                    rows = [r for r in journal.snapshot()
                            if r.get('kind') == 'rotation' and r.get('slot') == slot]
                    row = next((r for r in rows if 'resource' in r), None)
                    self.assertIsNotNone(row, rows)
                    self.assertEqual(row['resource'], value)
                    bar = 'ammo' if rid == '1001' else 'lance'
                    self.assertEqual(row.get(bar), value)
                    if rid == '1001':
                        self.assertEqual(row.get('charge'), 25)
                    from combat_review import describe_record
                    self.assertIn(f'资源 {value}%', describe_record(row))

    def test_wuning_short_e_requires_a_known_bullet_and_q_is_independent(self):
        for ammo in (None, 0):
            with self.subTest(ammo=ammo):
                with harness(DETECTIVE, adaptive('detective'), slot=1,
                             lit={'E': True, 'Q': False},
                             meters={('1001', 'ammo'): ammo,
                                     ('1001', 'charge'): 50}) as (state, d, _, _):
                    confirm(state, d)
                    keys = [decide_at(state, d, t) for t in (.3, .4, .5, .6, .7, .8)]
                    self.assertNotIn('E', keys)
        with harness(DETECTIVE, adaptive('detective'), slot=1,
                     lit={'E': True, 'Q': False},
                     meters={('1001', 'ammo'): 34, ('1001', 'charge'): 50}) as (state, d, _, _):
            confirm(state, d)
            keys = [decide_at(state, d, t) for t in (.3, .4, .5, .6, .7)]
            self.assertIn('E', keys)
        with harness(DETECTIVE, adaptive('detective'), slot=1,
                     lit={'E': False, 'Q': True},
                     meters={('1001', 'ammo'): None, ('1001', 'charge'): None}) as (state, d, _, _):
            confirm(state, d)
            keys = [decide_at(state, d, t) for t in (.3, .4, .5, .6, .7)]
            self.assertIn('Q', keys)

    def test_tingsley_e_requires_a_known_loaded_cartridge(self):
        for lance in (None, 0):
            with self.subTest(lance=lance):
                with harness(LONGWIND, adaptive('longwind'), slot=2,
                             lit={'E': True, 'Q': False},
                             meters={('1509', 'lance'): lance}) as (state, d, _, _):
                    confirm(state, d)
                    keys = [decide_at(state, d, t) for t in (.3, .4, .5, .6, .7, .8)]
                    self.assertNotIn('E', keys)
        with harness(LONGWIND, adaptive('longwind'), slot=2,
                     lit={'E': True, 'Q': False},
                     meters={('1509', 'lance'): 33}) as (state, d, _, _):
            confirm(state, d)
            keys = [decide_at(state, d, t) for t in (.3, .4, .5, .6, .7)]
            self.assertIn('E', keys)

    def test_stored_heavy_round_alone_allows_e(self):
        with harness(LONGWIND, adaptive('longwind'), slot=2, lit={'E': True},
                     meters={('1509', 'lance'): 0, ('1509', 'heavy'): 100}) as (state, d, _, _):
            confirm(state, d)
            keys = [decide_at(state, d, t) for t in (.3, .4, .5, .6, .7)]
            self.assertIn('E', keys)

    def test_normal_fire_gate_in_percent_and_burst_override(self):
        r = AdaptiveRotation(SkillState(CINDERELLA, {})).configure(CINDERELLA, preset('cinderella'))
        r.slot = 1
        for value, ready in [(None, False), (25, False), (31, False), (32, True), (100, True)]:
            r.observe_resource(4., 1, {'gauge': value})
            self.assertEqual(r._resource_ok(1, 'E', 4.), ready, value)
            self.assertTrue(r._resource_ok(1, 'Q', 4.))
        self.assertFalse(r._resource_ok(1, 'E', 4.1))
        r.burst_start = 4.
        r.observe_resource(5., 1, {'gauge': 0})
        self.assertTrue(r._resource_ok(1, 'E', 5.))
        r.observe_resource(17., 1, {'gauge': 0})
        self.assertFalse(r._resource_ok(1, 'E', 17.))

    def test_interruption_invalidates_meter_and_split_dim_pair(self):
        with harness(DETECTIVE, adaptive('detective')) as (state, d, _, _):
            confirm(state, d)
            d.rotation.slot = 1
            d.rotation.observe_resource(.5, 1, {'ammo': 100})
            d.uncertain.add((1, 'Q'))
            d.uncertain_dim.add((1, 'Q'))
            d.interrupt(.6, lost=True)
            self.assertFalse(d.rotation._resource_ok(1, 'E', .6))
            self.assertTrue(d.rotation._resource_ok(2, 'E', .6))  # inspect on arrival
            self.assertEqual(d.uncertain, {(1, 'Q')})
            self.assertEqual(d.uncertain_dim, set())

    def test_passive_chain_speed_loss_is_not_cast_feedback(self):
        with harness(DETECTIVE, adaptive('detective'), slot=3) as (state, d, journal, _):
            confirm(state, d)
            d.feedback = (3, 'E', 1., 0)
            d.meter_at_cast = (100, False)
            d.meter = (70, False)
            for now in (1.1, 1.2):
                d.skill_feedback(now, 3, True, False)
            self.assertIsNotNone(d.feedback)
            self.assertFalse(any(row.get('kind')=='skill_feedback' for row in journal.snapshot()))

    def test_switching_main_control_does_not_reuse_old_bar(self):
        with harness(DETECTIVE, adaptive('detective'), slot=1,
                     lit={'E': True, 'Q': False},
                     meters={('1001', 'ammo'): 100, ('1001', 'charge'): 100}) as (state, d, _, _):
            confirm(state, d)
            first = [decide_at(state, d, t) for t in (.3, .4, .5, .6)]
            self.assertIn('E', first)
            state['slot'] = 2
            state['meters'] = {('1509', 'lance'): None}
            second = [decide_at(state, d, t) for t in (.7, .8, .9, 1.0, 1.1)]
            self.assertNotIn('E', second)
            self.assertEqual(d.bars, {'lance': None, 'heavy': None})
            self.assertEqual(d.rotation.resource_slot, 2)

    def test_wuning_e_feedback_confirms_with_ammo_drop(self):
        with harness(DETECTIVE, adaptive('detective'), slot=1,
                     meters={('1001', 'ammo'): 100, ('1001', 'charge'): 50}) as (state, d, journal, _):
            d.roster = DETECTIVE
            d.read_meter(FRAME, 1, 1.0)
            self.assertIsNone(d.meter)
            d.read_meter(FRAME, 1, 1.1)
            self.assertEqual(d.meter, (100, False))
            d.meter_at_cast = d.meter
            d.feedback = (1, 'E', 1.1, 0)
            state['meters'][('1001', 'ammo')] = 83
            for now in (1.2, 1.3):
                d.read_meter(FRAME, 1, now)
                d.skill_feedback(now, 1, True, False)
                self.assertIsNotNone(d.feedback)
            d.read_meter(FRAME, 1, 1.4)
            d.skill_feedback(1.4, 1, True, False)
            self.assertIsNone(d.feedback)
            row = journal.snapshot()[-1]
            self.assertEqual(row['kind'], 'skill_feedback')
            self.assertEqual(row['reason'], '资源条连续下降')
            self.assertEqual((row['before'], row['after']), (100, 83))


class StaleStateTests(unittest.TestCase):
    def test_late_switch_does_not_keep_earlier_meter_during_fallback(self):
        with harness(DETECTIVE, adaptive('detective'), slot=1,
                     meters={('1001','ammo'): 100}) as (state,d,_,_):
            confirm(state, d)
            for now in (.3,.4):
                decide_at(state,d,now)
            self.assertEqual(d.bars['ammo'],100)
            d.rotation.fallback = True
            d.rotation.target = 2
            state['slot'] = 2
            for now in (.6,.7):
                self.assertIsNone(decide_at(state,d,now))
                self.assertIsNone(d.bars)
                self.assertIsNone(d.meter)
                self.assertIsNone(d.rotation.resource_bars)
            self.assertFalse(d.rotation.fallback)

    def test_cached_team_cannot_cast_through_a_hidden_or_wrong_portrait(self):
        for portrait in (None, '1509', '1001'):
            with self.subTest(portrait=portrait), harness(
                    DETECTIVE, adaptive('detective'), slot=1, lit={'E': True},
                    meters={('1001','ammo'): 100}) as (state,d,_,actions):
                confirm(state,d)
                for now in (.3,.4,.5):
                    tick_at(state,d,now)
                state['team'] = None
                with patch('rotation_driver.read_portrait',return_value=portrait):
                    tick_at(state,d,.6)
                if portrait=='1001':
                    self.assertEqual(actions,['trial_E'])
                    continue
                self.assertEqual(actions,[])
                self.assertIsNone(d.bars)
                state['team'] = DETECTIVE
                for now in (.7,.8):
                    tick_at(state,d,now)
                self.assertEqual(actions,['trial_E'])

    def test_q_spent_is_released_when_hud_cooldown_elapsed(self):
        state = SkillState(DETECTIVE, {})
        r = AdaptiveRotation(state).configure(DETECTIVE, preset('detective'))
        r.slot = r.candidate = 2
        r.entered = 0.0
        r.count = 2
        r.sent(0.0, 'Q')
        state.ends[(2, 'Q')] = 5.0
        r.tried.clear()          # returned after an off-field visit
        self.assertNotEqual(r.observe(2.0, 2, False, True), 'Q')
        self.assertNotEqual(r.observe(2.1, 2, False, True), 'Q')
        self.assertEqual(r.observe(5.2, 2, False, True), 'idle')
        self.assertEqual(r.observe(5.3, 2, False, True), 'Q')
        state.pending[2, 'Q'] = (5.2, 5.4)
        r.sent(5.3, 'Q')
        self.assertNotIn((2, 'Q'), state.ends)
        self.assertNotIn((2, 'Q'), state.pending)
        self.assertEqual(r.score(2, 'Q', 8.0), 0)

    def test_reconfiguring_roster_clears_old_slots_and_cooldowns(self):
        state = SkillState(DETECTIVE, {'1001': 2})
        r = AdaptiveRotation(state).configure(DETECTIVE, preset('detective'))
        self.assertEqual(state.duration[1], 2)
        state.ends[(1, 'E')] = 99.0
        state.icons[(1, 'E')] = (0.0, False)
        state.buffs[1] = 99.0
        state.pending[(1, 'Q')] = (0.0, 99.0)
        r.slot = r.candidate = 1
        r.observe(0.0, 1, True, True)
        r.configure(LONGWIND, preset('longwind'))
        self.assertIsNone(r.slot)
        self.assertIsNone(r.target)
        self.assertEqual(r.spent, set())
        self.assertEqual(state.roster, LONGWIND)
        self.assertEqual(state.ends, {})
        self.assertEqual(state.icons, {})
        self.assertEqual(state.buffs, {})
        self.assertEqual(state.pending, {})
        self.assertEqual(state.duration[1], 0)

    def test_director_roster_switch_creates_fresh_skill_state(self):
        auto = automatic_rotation()
        auto['selected'] = auto['plans']['detective']
        with harness(DETECTIVE, auto) as (state, d, _, _):
            confirm(state, d)
            old_rotation = d.rotation
            d.skills.ends[(1, 'E')] = 99.0
            d.skills.icons[(1, 'Q')] = (0.0, True)
            state['team'] = LONGWIND
            self.assertFalse(d.match(FRAME, 3.0))
            self.assertTrue(d.match(FRAME, 3.25))
            self.assertIsNot(d.rotation, old_rotation)
            self.assertIsInstance(d.rotation, AdaptiveRotation)
            self.assertEqual(d.skills.ends, {})
            self.assertEqual(d.skills.icons, {})
            self.assertEqual(d.plan['team'], 'longwind')


class UnconfirmedInputTests(unittest.TestCase):
    def test_partial_q_is_blocked_across_visit_until_two_dark_frames(self):
        with harness(DETECTIVE, adaptive('detective'), slot=1,
                     lit={'E': False, 'Q': True},
                     meters={('1001', 'ammo'): 50, ('1001', 'charge'): 50}) as (state, d, _, actions):
            confirm(state, d)
            tick_at(state, d, .3)
            tick_at(state, d, .4)
            tick_at(state, d, .5)

            def partial(h, action, seen, opts, valid, shape):
                opts['attempt'].pressed = True
                return False

            state['dispatch_impl'] = partial
            tick_at(state, d, .6)
            self.assertEqual(actions, ['trial_Q'])
            state['dispatch_impl'] = None
            # A visit change clears tried/spent, but the unconfirmed key is
            # still not replayed while the icon stays lit.
            d.rotation.tried.clear()
            d.rotation.spent.clear()
            for now in (1.5, 1.6):
                tick_at(state, d, now)
            self.assertEqual(actions, ['trial_Q'])
            state['lit'] = {'E': False, 'Q': False}
            for now in (1.7, 1.8):
                tick_at(state, d, now)
            state['lit'] = {'E': False, 'Q': True}
            for now in (2.0, 2.1):
                tick_at(state, d, now)
            self.assertEqual(actions, ['trial_Q', 'trial_Q'])

    def test_exception_after_press_does_not_replay_adaptive_skill(self):
        with harness(DETECTIVE, adaptive('detective'), slot=1,
                     lit={'E': False, 'Q': False},
                     meters={('1001', 'ammo'): 50, ('1001', 'charge'): 50}) as (state, d, _, actions):
            confirm(state, d)
            tick_at(state, d, .3)
            tick_at(state, d, .4)
            state['lit'] = {'E': True, 'Q': False}
            tick_at(state, d, .5)

            def raises(h, action, seen, opts, valid, shape):
                opts['attempt'].pressed = True
                raise RuntimeError('focus changed during key-up')

            state['dispatch_impl'] = raises
            with self.assertRaisesRegex(RuntimeError, 'focus changed'):
                tick_at(state, d, .6)
            self.assertEqual(actions, ['trial_E'])
            state['dispatch_impl'] = None
            for now in (.7, .8, 1.6):
                tick_at(state, d, now)
            d.rotation.tried.clear()
            tick_at(state, d, 1.7)
            self.assertEqual(actions, ['trial_E'])


if __name__ == '__main__':
    unittest.main()
