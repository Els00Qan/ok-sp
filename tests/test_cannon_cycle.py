"""The camera, live ammo and physical release are independent observations."""
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from character_rotation import HOLD_A, HOLD_E
from resource_marks import cannon_sight
from rotation_trial import same_holder
from tests.test_character_rotation import battle_as, SWAPS
from tests.test_gravity_route import PARTY
from tests.test_rotation_feedback import tick_at
from tests import test_rotation_trial as portraits


class CannonSight(TestCase):
    def test_pair_and_blue_projectile_required(self):
        im = np.zeros((720, 1280, 3), np.uint8)
        for bad in (None, im[1:], im.astype(float), im):
            self.assertFalse(cannon_sight(bad))
        im[301, 770:902] = 243, 218, 192
        im[324, 770:902] = 243, 218, 192
        self.assertFalse(cannon_sight(im))
        im[303:321, 816:871] = 250, 190, 122
        self.assertTrue(cannon_sight(im))
        self.assertFalse(cannon_sight(np.roll(im, 310, axis=1)))
        self.assertFalse(cannon_sight(im[:, :, ::-1]))
        im[324] = 0
        self.assertFalse(cannon_sight(im))
        im[313, 770:902] = 243, 218, 192
        self.assertFalse(cannon_sight(im))

    def test_charge_evidence_only_maintains_a_matching_live_hold(self):
        im = portraits.RotationTests.bright_ground(1)
        rim = np.arange(100)
        rims = [(rim, rim+124) for _ in PARTY]
        rims[0] = (rim, rim+143)  # .19 margin over the other three portraits
        with patch('rotation_trial._portrait_rims', return_value=rims), \
                patch('rotation_trial.read_team', return_value=PARTY) as team, \
                patch('rotation_trial.skill_signal', return_value=True), \
                patch('rotation_trial.magazine_rounds', return_value=4) as pips, \
                patch('rotation_trial.slot_meter', return_value=100) as meter:
            self.assertFalse(same_holder(im, 1, PARTY))
            self.assertTrue(same_holder(im, 1, PARTY, charging=True))
            self.assertFalse(same_holder(im, 2, PARTY, charging=True))
            pips.return_value = None
            self.assertFalse(same_holder(im, 1, PARTY, charging=True))
            pips.return_value = 4
            meter.return_value = 91
            self.assertFalse(same_holder(im, 1, PARTY, charging=True))
            meter.return_value = 100
            team.return_value = PARTY[::-1]
            self.assertFalse(same_holder(im, 1, PARTY, charging=True))


FULL = {'lance':100, 'heavy':100}


def open_gun(s, dr, actions):
    s['sight'] = False
    for i in range(10, 23):
        tick_at(s, dr, i/20)
        if actions:
            break
    assert actions == ['trial_E'], actions
    return s['clock']


def pay(s, steel, heavy=100):
    s['meters']['1509','lance'] = steel
    s['meters']['1509','heavy'] = heavy


class ShotSequence(TestCase):
    def test_auto_takes_over_an_already_open_sight_without_replaying_e(self):
        for team in (None, PARTY):
            with self.subTest(team=team), battle_as(
                    '1509', slot=2, team=team, bars=FULL) as (s, d, _, actions):
                s['sight'] = True
                shots = []
                for i in range(10, 130):
                    t = i/20
                    if shots and t-shots[-1] >= .16:
                        n = len(shots)
                        pay(s, (100, 67, 33, 0, 0)[n], 100 if n < 4 else 0)
                        if n == 4:
                            s['sight'] = False
                    before = len(actions)
                    tick_at(s, d, t)
                    if len(actions) == before:
                        continue
                    if actions[-1] != 'attack':
                        break
                    self.assertLess(len(shots), 4)
                    shots.append(t)
                self.assertEqual(actions, ['attack']*4 + ['trial_Q'])
                self.assertEqual(d.rotation.cycle.rounds_verified, 4)
                self.assertNotIn('E', d.rotation.delivered_at)
                self.assertNotIn('E', d.rotation.confirmed)

    @patch('rotation_driver.reactor_full', return_value=False)
    def test_a_real_sight_pair_supersedes_a_failed_switch_request(self, _reactor):
        with battle_as('1509', slot=2, team=PARTY, bars=FULL) as (s, d, _, actions):
            s['sight'] = False
            for i in range(10, 31):
                tick_at(s, d, i/20)
                if actions:
                    break
            self.assertEqual(actions, ['trial_3'])
            # A pending switch is not an observed change of holder.
            s['sight'] = True
            for n in range(i+1, i+24):
                tick_at(s, d, n/20)
                if len(actions) > 1:
                    break
            self.assertEqual(actions, ['trial_3', 'attack'])
            self.assertEqual(d.rotation.slot, 2)
            self.assertEqual(d.rotation.switches, 0)
            self.assertIsNone(d.rotation.target)
            self.assertIsNone(d.rotation.gravity)
            self.assertEqual(d.rotation.cycle.rounds_verified, 0)
            self.assertNotIn(2, d.rotation.empty_at)

    @patch('rotation_driver.reactor_full', return_value=False)
    def test_scoped_takeover_needs_a_fresh_pair_and_both_ammo_readings(self, _reactor):
        for case in ('missing', 'flash', 'empty', 'unstable', 'duplicate'):
            with self.subTest(case=case), battle_as(
                    '1509', slot=2, team=PARTY, bars=FULL) as (s, d, _, actions):
                for i in range(10, 24):
                    s['sight'] = case != 'flash' or i == 12
                    if case == 'missing':
                        pay(s, 100, None)
                    elif case == 'empty':
                        pay(s, 0, 0)
                    elif case == 'unstable':
                        pay(s, 67 if i%2 else 100)
                    tick_at(s, d, min(i, 11)/20 if case == 'duplicate' else i/20)
                self.assertNotIn('attack', actions)
                self.assertNotIn('trial_E', actions)
                self.assertFalse(d.rotation.cycle.fire_started)

    def test_slow_sight_and_recoil_keep_all_four_rounds_before_burst(self):
        for delay in (.46, 1.63, 2.12):
            for defense in ('', 'guard', 'dodge'):
                with self.subTest(delay=delay, defense=defense), battle_as(
                        '1509', bars=FULL) as (s, d, journal, actions):
                    start = open_gun(s, d, actions)
                    shots = []
                    interrupted = False
                    for i in range(1, 151):
                        age = i/20
                        stamp = round(start+age, 4)
                        # An isolated false positive while the sword is visible.
                        s['sight'] = age >= delay or age == .30
                        if shots:
                            since = stamp-shots[-1]
                            n = len(shots)
                            if since > .14:
                                # Muzzle glare hides one additional steel round
                                # briefly. The heavy projectile is still loaded.
                                count = max(0, 3-n-int(since < .52))
                                pay(s, (0,33,67,100)[count], 100 if n < 4 else 0)
                                if n == 4:
                                    s['sight'] = False
                            if n == 2 and defense and since > .30 and not interrupted:
                                s['clock'] = stamp
                                d.interrupt(stamp, defense=defense)
                                interrupted = True
                                self.assertFalse(d.rotation.cycle.stable)
                                continue
                        prev = len(actions)
                        tick_at(s, d, stamp)
                        if len(actions) == prev:
                            continue
                        if actions[-1] == 'attack':
                            self.assertTrue(s['sight'])
                            self.assertGreaterEqual(age, delay+.04)
                            shots.append(stamp)
                            # Pressing does not pay a round.
                            self.assertEqual(d.rotation.cycle.remaining, 5-len(shots))
                        else:
                            self.assertEqual(len(shots), 4)
                            self.assertGreaterEqual(stamp-shots[-1], .64)
                            break
                    self.assertEqual(interrupted, bool(defense))
                    self.assertEqual(actions, ['trial_E']+['attack']*4+['trial_Q'])
                    self.assertTrue(all(.83 <= b-a <= 1.12 for a,b in zip(shots, shots[1:])))
                    receipts = [x['reason'] for x in journal.snapshot() if x['kind']=='skill_feedback']
                    self.assertIn('已确认枪炮瞄准', receipts)

    def test_partial_magazine_is_reconciled_at_scope_entry(self):
        with battle_as('1509', bars={'lance':67, 'heavy':100}) as (s,d,_,a):
            start = open_gun(s,d,a)
            for tick in range(1, 70):
                if tick == 11:
                    pay(s, 33)
                    s['sight'] = True
                tick_at(s,d,start+tick/20)
                if a[-1]=='attack':
                    pay(s, 0, 100 if a.count('attack')==1 else 0)
                if a[-1]=='trial_Q' or a[-1] in SWAPS:
                    break
            self.assertEqual(a, ['trial_E','attack','attack','trial_Q'])

    def test_no_sight_or_no_resource_pair_does_not_spend_a_tap(self):
        for missing in ('sight','lance','heavy','single','alternating'):
            with self.subTest(missing=missing), battle_as('1509',bars=FULL) as (s,d,j,a):
                start = open_gun(s,d,a)
                for tick in range(1, 201):
                    s['sight'] = missing!='sight'
                    if missing=='single':
                        s['sight'] = tick == 18
                    elif missing=='alternating':
                        s['sight'] = tick%2 == 0
                    elif missing in ('lance','heavy'):
                        s['meters']['1509',missing] = None
                    tick_at(s,d,start+tick/20)
                    if len(a)>1:
                        break
                self.assertEqual(a,['trial_E','trial_Q'])
                self.assertNotIn('已确认枪炮瞄准', [x.get('reason') for x in j.snapshot()])

    def test_unchanged_magazine_has_one_bounded_retry(self):
        with battle_as('1509', bars=FULL) as (s,d,_,a):
            start = open_gun(s,d,a)
            stamps = []
            for i in range(1,141):
                s['sight'] = i >= 11
                prev = len(a)
                tick_at(s,d,start+i/20)
                if len(a)>prev and a[-1]=='attack':
                    stamps.append(s['clock'])
                if a[-1]=='trial_Q' or a[-1] in SWAPS:
                    break
            self.assertEqual(a,['trial_E','attack','attack','trial_Q'])
            self.assertGreaterEqual(stamps[1]-stamps[0],1.23)
            self.assertEqual(d.rotation.cycle.fire_until,0)

    def test_pause_or_manual_handoff_cannot_replay_a_shot(self):
        for problem in ('pause','handoff','stale','guard'):
            with self.subTest(problem=problem), battle_as('1509',bars=FULL) as (s,d,_,a):
                t = open_gun(s,d,a)
                s['sight'] = True
                for i in range(1,12):
                    tick_at(s,d,t+i/20)
                self.assertEqual(a,['trial_E','attack'])
                pay(s,67)
                if problem=='handoff':
                    s['slot']=2
                    s['lit'].clear()
                elif problem=='pause':
                    d.interrupt(t+.56)
                    self.assertFalse(d.rotation.cycle.fire_until)
                elif problem=='guard':
                    d.interrupt(t+.56,defense='guard')
                    s['sight']=False
                else:
                    # Same timestamp repeated after a large sampling gap.
                    for _ in range(3):
                        tick_at(s,d,t+1.2)
                    self.assertEqual(a,['trial_E','attack'])
                    continue
                for i in range(12,26):
                    tick_at(s,d,t+i/20)
                    if d.rotation.slot!=1 or a[-1] in SWAPS or 'trial_Q' in a:
                        break
                self.assertEqual(a.count('attack'),1)


class ChargedRecovery(TestCase):
    """Clock of a delivered edge, not only the planner's intended duration."""
    def begin(self, rid, s, dr, actions):
        def dispatch(_h, _key, _seen, opts, *_args):
            opts['attempt'].pressed_at = s['clock']
            return True
        s['dispatch_impl'] = dispatch

        def release(*_args):
            edge = dr.auto_edge
            if edge and edge.released_at is None:
                edge.released_at = s['clock']
            return True

        hook = patch.object(dr.holds,'release',side_effect=release)
        hook.start()
        self.addCleanup(hook.stop)
        for i in range(10, 35):
            tick_at(s,dr,i/20)
            if actions:
                break
        self.assertEqual(actions,[HOLD_A if rid=='1509' else HOLD_E])
        return s['clock']

    def test_scheduled_release_is_not_a_broken_charge(self):
        for ms in (190, 520, 536):
            with self.subTest(ms=ms), battle_as('1001',bars={'charge':100,'ammo':50},
                                               ready='E') as (s,d,j,a):
                start=self.begin('1001',s,d,a)
                d.auto_edge.released_at=start+ms/1000
                tick_at(s,d,start+min(ms/1000+.01,.505))
                release = next(e for e in j.snapshot() if e['kind']=='rotation_release')
                self.assertEqual(release['held_ms'], ms)
                self.assertEqual(release['reason'], '长按到时' if ms>=520 else '中断长按')
                self.assertEqual(a,[HOLD_E])
                self.assertFalse(d.rotation.cycle.held)
                if ms>=520:
                    self.assertGreater(d.rotation.cycle.release_until,start+1.)

    def test_brief_lost_hud_requires_same_role_and_two_new_live_samples(self):
        for rid in ('1001','1002','1013','1509'):
            for case in ('retry','spent','owner','guard','manual','late','held','unknown'):
                loading = rid=='1509'
                bars = {'charge':100,'ammo':67,'lance':0,'heavy':0}
                with self.subTest(rid=rid, case=case), battle_as(
                        rid,bars=bars,ready='E') as (s,d,_,a), \
                        patch('rotation_driver.delivery_ready',return_value=True) as wings, \
                        patch('rotation_driver.joint_delivery',return_value=0):
                    start = self.begin(rid,s,d,a)
                    hold = HOLD_A if loading else HOLD_E
                    if case=='held':
                        # A completed release is never replayed.
                        d.auto_edge.released_at=start+d.rotation.cycle.hold_span
                        stamp=d.auto_edge.released_at+.01
                    else:
                        stamp=start+.05
                    s['clock']=stamp
                    d.interrupt(stamp,lost=True)
                    self.assertFalse(d.rotation.cycle.held)
                    if case=='owner':
                        s['slot']=2
                        s['lit'].clear()
                    if case=='spent':
                        s['meters'][rid,'lance']=33
                        s['meters'][rid,'charge']=20
                        wings.return_value=False
                    if case=='unknown':
                        s['meters'][rid,'lance']=None
                        s['meters'][rid,'charge']=None
                        wings.return_value=False
                    if case in ('manual','guard'):
                        d.interrupt(stamp+.02,defense='guard' if case=='guard' else '')
                    if case=='late':
                        stamp+=1.
                    s['lit']['E']=not loading and case!='owner'
                    for i in range(1, 28):
                        tick_at(s,d,stamp+i/20)
                        if i<4:
                            self.assertEqual(a.count(hold),1)
                        if a[-1] in SWAPS or d.rotation.slot!=1 or a.count(hold)>1:
                            break
                    self.assertEqual(a.count(hold), 2 if case=='retry' else 1)
                    if case=='retry':
                        stamp=s['clock']+.06
                        s['clock']=stamp
                        d.interrupt(stamp,lost=True)
                        for i in range(1, 27):
                            tick_at(s,d,stamp+i/20)
                            if a[-1] in SWAPS:
                                break
                        self.assertEqual(a.count(hold),2)


class VisibleFeedback(TestCase):
    def test_unlit_icon_is_not_required_for_a_measured_gravity_spend(self):
        for rid in ('1001','1002'):
            with self.subTest(rid=rid), battle_as(rid,bars={'charge':100,'ammo':67},
                                                 ready='E') as (s,d,j,a):
                for i in range(10,34):
                    tick_at(s,d,i/20)
                    if a and not d.rotation.cycle.held:
                        break
                self.assertEqual(a,[HOLD_E])
                s['meters'][rid,'charge']=0
                for k in (1,2):
                    tick_at(s,d,(i+k)/20)
                feedback=[x for x in j.snapshot() if x['kind']=='skill_feedback']
                self.assertEqual(len(feedback),1)
                self.assertEqual(feedback[0]['reason'],'已确认势能清空')
                self.assertEqual((feedback[0]['before'],feedback[0]['after']),(100,0))
                self.assertEqual(a.count(HOLD_E),1)

    def test_both_susan_transitions_require_new_evidence(self):
        with battle_as('1013',ready='E') as (s,d,j,a), \
                patch('rotation_driver.delivery_ready',return_value=False) as wings, \
                patch('rotation_driver.joint_delivery',return_value=0) as joint:
            for i in range(10,61):
                tick_at(s,d,i/20)
                if a==['trial_E']:
                    wings.return_value=True
                if HOLD_E in a and not d.rotation.cycle.held:
                    wings.return_value=False
                    joint.return_value=100
                if HOLD_A in a:
                    break
            self.assertEqual(a,['trial_E',HOLD_E,HOLD_A])
            feedback=[x['reason'] for x in j.snapshot() if x['kind']=='skill_feedback']
            self.assertEqual(feedback,['多线送递已亮起','联合送递已亮起'])

    def test_cannon_review_keeps_attempts_and_remaining_ammo_separate(self):
        import i18n
        from combat_review import describe_record
        self.addCleanup(i18n.set_language,i18n.get_language())
        i18n.set_language('en_US')
        with battle_as('1509',bars=FULL) as (s,d,j,a):
            t=open_gun(s,d,a)
            s['sight']=True
            for i in range(1,13):
                tick_at(s,d,t+i/20)
            e=next(x for x in j.snapshot() if x.get('reason')=='汀思黎，枪炮开火' and x.get('sent'))
            self.assertEqual((e['volley_taps'],e['rounds_pending']),(1,4))
            detail=describe_record(e)
            for expected in ('可见瞄准框','钢弹 3','重弹 1','射击按键 1'):
                self.assertIn(expected,detail)
                self.assertNotRegex(i18n.combat_text(expected),'[一-龥]')


class ExecutionBetweenActions(TestCase):
    def test_execution_can_observe_the_end_of_recovery_without_cutting_it_short(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from tests.test_execute_prompt33 import prompt_frame
        for mode in ('normal','missing','guard','disabled','loading','volley','handoff',
                     'strike','unknown','focus','repeat','hold','inactive','pending'):
            with self.subTest(mode=mode), battle_as('1505',slot=4,team=('1003','1509','1013','1505'),
                    ready='E') as (s,d,_,a), patch('rotation_driver.resolve_interaction_key',
                    return_value=None if mode=='unknown' else 'F'):
                r=d.rotation
                r.gravity=None
                r.candidate=r.slot=4
                r.count=3
                r.entered=.53
                r.cycle.reset_visit(4)
                c=r.cycle
                r.tried.add('Q')
                c.charge_attempted=True
                r.next_cast=c.swap_after=2.
                if mode=='loading':c.load_retry_until=3.
                if mode=='volley':c.fire_until=3.
                if mode=='strike':c.remaining=2
                if mode=='handoff':
                    r.target=1
                    r.retry_at=4.
                if mode=='repeat':
                    c.renew=True
                    c.count=0
                    c.restart_until=3.
                if mode=='hold':
                    c.held=HOLD_A
                    c.held_until=3.
                if mode=='missing':s['slot']=None
                if mode=='focus':r.resume=3.
                guard=SimpleNamespace(in_combat=mode!='inactive',pending=mode=='pending',
                                      prompt='',details={})
                cfg=dict(auto_combat=True,guard=True,dodge=True,
                         team_rotation=d.plan,auto_execute=mode!='disabled')
                for n,stamp in enumerate((1.83,1.91,2.01)):
                    image=prompt_frame()
                    s['clock']=stamp
                    d.control(image,stamp,None,Mock(),s['dispatch'],0,cfg,lambda:True,
                              image.shape,guard,'guard' if mode=='guard' and n==2 else '')
                    if n<2:self.assertNotIn('F',a)
                self.assertEqual(a.count('F'),int(mode=='normal'))
                if mode=='normal':
                    self.assertGreaterEqual(c.swap_after,4.1)
                    self.assertIsNone(r.target)
