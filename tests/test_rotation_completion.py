"""Follow the visible result of a rotation before handing over the field.

Simulated images and command sinks only. Never infer damage from an input.
"""
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from character_rotation import HOLDS, HOLD_A, HOLD_E
from combat_resources import charge
from resource_marks import joint_delivery
from rotation_trial import same_holder
from tests.test_automatic_hud import magazine
from tests.test_character_rotation import battle_as, SWAPS
from tests.test_gravity_route import PARTY, advance, live_hud, prepare_return, _wings
from tests.test_rotation_feedback import tick_at
from tests import test_rotation_trial as portraits
from tests.test_tactics_runtime import frames


def seal():
    frame = np.zeros((720,1280,3), np.uint8)
    area = frame[627:647,626:653]
    area[15:18,12:15] = 230
    for col in (3,16):
        area[4:13,col:col+7] = 237,100,210
    return frame


class MeterChecks(TestCase):
    def test_seal_needs_both_sides_and_the_central_diamond(self):
        frame = seal()
        self.assertEqual(joint_delivery(frame), 100)
        for side in (3,16):
            img = frame.copy()
            img[631:640,626+side:633+side] = 0
            self.assertIsNone(joint_delivery(img))
        frame[631:640,626:653] = 0
        self.assertEqual(joint_delivery(frame), 0)
        for img in (None, _wings(), frame[1:], frame.astype(float), np.full_like(frame,255)):
            self.assertIsNone(joint_delivery(img))
        for row,col in ((10,13),(14,9),(14,16)):
            frame = seal()
            frame[627+row:630+row,626+col:628+col] = 232
            self.assertIsNone(joint_delivery(frame))

    def test_flash_over_gravity_needs_signed_rounds_purple_rail_and_full_fill(self):
        img = magazine()
        img[651:654,541:738] = (192,95,132)
        img[654:658,533:747] = 239
        for rid in ('1001','1002'):
            self.assertEqual(charge(img,rid),100)
            for y,x in ((639,533),(651,541),(654,683)):
                altered = img.copy()
                altered[y:y+4,x:x+92] = 189 if y != 654 else 121
                self.assertIsNone(charge(altered,rid))
        self.assertIsNone(charge(img,'1509'))

    def test_dim_rim_exception_is_limited_to_an_existing_loading_gesture(self):
        frame = portraits.RotationTests.bright_ground(2)
        rim = np.arange(100)
        rims = [(rim,rim) for _ in PARTY]
        rims[1] = (rim,rim+126)
        with patch('rotation_trial._portrait_rims',return_value=rims), \
                patch('rotation_trial.read_team',return_value=PARTY) as team, \
                patch('rotation_trial.skill_signal',return_value=True) as lit, \
                patch('rotation_trial.slot_meter',return_value=0) as meter:
            self.assertFalse(same_holder(frame,2,PARTY))
            self.assertTrue(same_holder(frame,2,PARTY,loading=True))
            for missing in ('lance','heavy'):
                meter.side_effect = lambda _,rid,key: None if key==missing else 0
                self.assertFalse(same_holder(frame,2,PARTY,loading=True))
            meter.side_effect = None
            lit.return_value = False
            self.assertFalse(same_holder(frame,2,PARTY,loading=True))
            lit.return_value = True
            team.return_value = PARTY[::-1]
            self.assertFalse(same_holder(frame,2,PARTY,loading=True))
            self.assertFalse(same_holder(frame,2,PARTY[::-1],loading=True))
            team.return_value = PARTY
            rims[0] = rims[1]
            self.assertFalse(same_holder(frame,2,PARTY,loading=True))


class Swiftflash(TestCase):
    def test_joint_delivery_even_at_entry_with_dark_skill_and_already_bright_q(self):
        for slot in range(1,5):
            with self.subTest(slot=slot), battle_as('1013',slot=slot,ready='Q') as (s,d,j,a), \
                    patch('rotation_driver.joint_delivery',return_value=100) as icon:
                frames(s,d,5,11)
                self.assertEqual(a,[HOLD_A])
                self.assertTrue(d.rotation.cycle.letter_attempted)
                self.assertFalse(d.rotation.cycle.charge_attempted)
                self.assertTrue(any(e.get('joint')==100 and e.get('hold_limit_ms')==680
                                    for e in j.snapshot()))
                frames(s,d,12,17)
                self.assertEqual(a,[HOLD_A])
                icon.return_value=0
                frames(s,d,18,24)
                self.assertEqual(a[:2],[HOLD_A,'trial_Q'])
                self.assertEqual(a.count(HOLD_A),1)

    def test_resolve_transformed_skill_then_wait_for_joint_instead_of_leaving(self):
        with live_hud() as (s,d,_,a), patch('rotation_driver.joint_delivery',return_value=0) as icon:
            prepare_return(s,d,3,'delivery')
            advance(s,d,.5,.6,.7)
            self.assertEqual(a,['trial_E'])
            s['delivery']=True
            frames(s,d,8,15)
            self.assertEqual(a,['trial_E',HOLD_E])
            s['delivery']=False
            s['lit']['E']=False
            frames(s,d,16,20)
            self.assertEqual(a,['trial_E',HOLD_E])
            icon.return_value=100
            tick_at(s,d,2.1)
            self.assertEqual(a,['trial_E',HOLD_E])
            tick_at(s,d,2.2)
            self.assertEqual(a,['trial_E',HOLD_E,HOLD_A])
            icon.return_value=0
            frames(s,d,23,34)
            self.assertEqual(a[:4],['trial_E',HOLD_E,HOLD_A,'trial_Q'])

    def test_unverified_seal_does_not_wait_forever_or_open_a_charge(self):
        for ready in ('','Q'):
            with self.subTest(ready=ready), battle_as('1013',ready=ready) as (s,d,_,a), \
                    patch('rotation_driver.joint_delivery',side_effect=lambda _:100 if round(s['clock']*10)%2 else None):
                for i in range(5,31):
                    tick_at(s,d,i/10)
                    if a and a[-1] in SWAPS:
                        break
                self.assertTrue(a)
                self.assertFalse(set(a).intersection(HOLDS))
                if ready:
                    self.assertEqual(a[0],'trial_Q')
                else:
                    self.assertIn(a[-1],SWAPS)

    def test_no_second_press_if_seal_never_clears_or_the_hold_was_interrupted(self):
        for mode in ('guard','dodge','failed','no_feedback'):
            with self.subTest(mode=mode), battle_as('1013',ready='') as (s,d,_,a), \
                    patch('rotation_driver.joint_delivery',return_value=100):
                if mode=='failed':
                    s['dispatch_impl']=lambda _,key,*args:key!=HOLD_A
                frames(s,d,5,9)
                self.assertEqual(a,[HOLD_A])
                if mode in ('guard','dodge'):
                    d.interrupt(.96,defense=mode)
                    self.assertFalse(d.rotation.cycle.held)
                for i in range(10,38):
                    tick_at(s,d,i/10)
                    if a[-1] in SWAPS:
                        break
                self.assertEqual(a.count(HOLD_A),1)
                self.assertIn(a[-1],SWAPS)


class Tinsley(TestCase):
    def test_one_continuous_load_until_live_heavy_round_then_fire_and_recheck(self):
        for starting in (0,33,67):
            with self.subTest(starting=starting), battle_as(
                    '1509',bars={'lance':starting,'heavy':0}) as (s,d,j,a):
                advance(s,d,.5,.6)
                d.rotation.cycle.switched_in=True
                frames(s,d,7,13)
                self.assertEqual(a,[HOLD_A])
                self.assertEqual(d.rotation.cycle.held,HOLD_A)
                self.assertTrue(any(e.get('hold_limit_ms')==4800 for e in j.snapshot()))
                # Only a single bright sample, then the first two stages.
                s['meters']['1509','heavy']=100
                tick_at(s,d,1.4)
                s['meters']['1509','heavy']=0
                # A two-round entry needs only the final stage. Simulate the
                # same per-stage cadence without freezing the gauge for 2 s.
                filled_at = {0:32,33:27,67:20}[starting]
                for tick in range(15,filled_at):
                    s['meters']['1509','lance']=max(starting,33 if tick<21 else 67)
                    tick_at(s,d,tick/10)
                self.assertEqual(d.rotation.cycle.held,HOLD_A)
                s['meters']['1509','lance']=s['meters']['1509','heavy']=100
                advance(s,d,filled_at/10,(filled_at+1)/10)
                self.assertFalse(d.rotation.cycle.held)
                self.assertEqual(a,[HOLD_A])
                for tick in range(filled_at+2,filled_at+53):
                    prev=len(a)
                    tick_at(s,d,tick/10)
                    if len(a)==prev:
                        continue
                    if a[-1]=='trial_E':
                        s['lit']['E']=False
                    if a[-1]=='attack':
                        left=a.count('attack')
                        self.assertLessEqual(left,4)
                        s['meters']['1509','lance']=(67,33,0,0)[left-1]
                        if left==4:
                            s['meters']['1509','heavy']=0
                    if a[-1]=='trial_Q' or a[-1] in SWAPS:
                        break
                self.assertEqual(a,[HOLD_A,'trial_E']+['attack']*4+['trial_Q'])

    def test_no_infinite_load_or_invented_shots_from_unknown_or_static_bars(self):
        for count,expected in ((0,'装填进度未变化'),(None,'弹仓读数中断')):
            with self.subTest(count=count), battle_as('1509',bars={'lance':0,'heavy':0},
                    ready='E') as (s,d,j,a):
                frames(s,d,5,9)
                self.assertEqual(a,[HOLD_A])
                s['meters']['1509','lance']=count
                for i in range(10,45):
                    tick_at(s,d,i/10)
                    if a[-1] in SWAPS:
                        break
                self.assertTrue(any(e.get('reason')=='汀思黎，'+expected for e in j.snapshot()))
                self.assertIn(a[-1],SWAPS)
                self.assertEqual(a[:-1],[HOLD_A])

    def test_empty_after_first_shot_stops_the_remaining_series(self):
        with battle_as('1509',bars={'lance':100,'heavy':100},ready='E') as (s,d,_,a):
            for tick in range(5,40):
                tick_at(s,d,tick/10)
                if a and a[-1]=='trial_E':
                    s['lit'].clear()
                if 'attack' in a:
                    s['meters']['1509','lance']=s['meters']['1509','heavy']=0
                if a and a[-1] in SWAPS:
                    break
            self.assertIn(a[-1],SWAPS)
            self.assertEqual(a[:-1],['trial_E','attack'])

    def test_hold_never_survives_missing_owner_watchdog_or_defense(self):
        for problem in ('wrong','absent','stale','lifted','dodge','guard'):
            with self.subTest(problem=problem), battle_as('1509',bars={'lance':0,'heavy':0},
                    ready='') as (s,d,_,a):
                frames(s,d,5,10)
                self.assertTrue(d.rotation.cycle.loading_hold)
                if problem in ('dodge','guard'):
                    d.interrupt(1.03,defense=problem)
                else:
                    if problem=='absent':
                        s['slot']=None
                    elif problem=='wrong':
                        s['slot']=2
                    elif problem=='lifted':
                        d.auto_edge.released_at=1.01
                    tick_at(s,d,1.48 if problem=='stale' else 1.03)
                self.assertFalse(d.rotation.cycle.held)
                self.assertFalse(d.rotation.cycle.loading_hold)
                self.assertEqual(a,[HOLD_A])

    def test_final_round_waits_for_heavy_tip_and_stops_on_a_fresh_pair(self):
        for heavy in (100,0,None):
            with self.subTest(heavy=heavy), battle_as('1509',bars={'lance':0,'heavy':0},
                    ready='E') as (s,d,j,a):
                frames(s,d,5,11)
                s['meters']['1509','lance']=100
                frames(s,d,12,16)
                self.assertTrue(d.rotation.cycle.loading_hold)
                s['meters']['1509','heavy']=heavy
                tick_at(s,d,1.7)
                self.assertTrue(d.rotation.cycle.loading_hold)
                tick_at(s,d,1.8)
                self.assertEqual(d.rotation.cycle.loading_hold, heavy!=100)
                frames(s,d,19,23)
                self.assertFalse(d.rotation.cycle.loading_hold)
                reason='重弹已装填' if heavy==100 else '钢弹已满'
                self.assertTrue(any(e.get('reason')=='汀思黎，'+reason for e in j.snapshot()))
                self.assertEqual(a.count(HOLD_A),1)

    def test_defensive_interruption_checks_new_rounds_before_one_fresh_load(self):
        for move in ('guard','dodge','pause','lost'):
            for after in (0,33,None):
                with self.subTest(move=move,after=after), battle_as(
                        '1509',bars={'lance':0,'heavy':0},ready='E') as (s,d,_,a):
                    def deliver(_h, key, _seen, opts, *_args):
                        if key == HOLD_A:
                            opts['attempt'].pressed_at = s['clock']
                        return True
                    s['dispatch_impl'] = deliver
                    frames(s,d,5,10)
                    self.assertTrue(d.rotation.cycle.loading_hold)
                    s['clock']=1.04
                    combat=move in ('guard','dodge')
                    d.interrupt(1.04,defense=move if combat else '',lost=move=='lost')
                    s['meters']['1509','lance']=after
                    frames(s,d,11,13)
                    self.assertEqual(a.count(HOLD_A),1)
                    frames(s,d,14,20)
                    if combat and after==0:
                        self.assertEqual(a,[HOLD_A,HOLD_A])
                        self.assertTrue(d.rotation.cycle.loading_hold)
                        d.interrupt(2.05,defense=move)
                        frames(s,d,21,29)
                        self.assertEqual(a.count(HOLD_A),2)
                    else:
                        self.assertEqual(a.count(HOLD_A),1)
                    if after==33 and combat:
                        self.assertEqual(a.count('trial_E'),1)

    def test_progress_extends_but_cannot_renew_the_maximum_deadline(self):
        with battle_as('1509',bars={'lance':0,'heavy':0},ready='E') as (s,d,_,a):
            frames(s,d,5,10)
            c=d.rotation.cycle
            stop=c.held_until
            self.assertAlmostEqual(stop-c.load_start,4.8)
            for i in range(11,56):
                if i==26:
                    s['meters']['1509','lance']=33
                if i==42:
                    s['meters']['1509','lance']=67
                tick_at(s,d,i/10)
            self.assertEqual(c.held_until,stop)
            self.assertEqual(a,[HOLD_A])
            tick_at(s,d,stop+.01)
            self.assertFalse(c.held)
            self.assertEqual(a,[HOLD_A])


class FinishBeforeHandover(TestCase):
    def test_both_detectives_hold_on_late_full_following_third_paid_shot(self):
        for rid in ('1001','1002'):
            with self.subTest(actor=rid), live_hud((rid,*PARTY[1:])) as (s,d,_,a):
                prepare_return(s,d,1,'volley')
                full=None
                for tick in range(10,100):
                    now=tick*.05
                    if full is not None:
                        s['meters'][rid,'charge']=100 if tick-full>=3 else None
                    before=len(a)
                    tick_at(s,d,now)
                    if len(a)==before:
                        continue
                    if a[-1]!='trial_E':
                        break
                    n=a.count('trial_E')
                    s['meters'][rid,'ammo']=(83,67,50)[n-1]
                    if n==3:
                        full=tick
                self.assertEqual(a,['trial_E']*3+[HOLD_E])
                self.assertGreaterEqual(tick-full,4)
                moment=s['clock']
                advance(s,d,moment+.1,moment+.3,moment+.57,moment+.7,moment+.92)
                self.assertEqual(len(a),4)
                s['meters'][rid,'charge']=0
                advance(s,d,moment+1.02,moment+1.12)
                self.assertIn(a[-1],SWAPS)
                self.assertEqual(a.count(HOLD_E),1)

    def test_no_double_payment_when_the_observed_full_bar_persists(self):
        for rid in ('1001','1002'):
            with self.subTest(actor=rid), battle_as(rid,bars={'ammo':50,'charge':100},
                    ready='E') as (s,d,_,a):
                pressed=None
                for tick in range(5,40):
                    tick_at(s,d,tick/10)
                    if pressed is None and a:
                        pressed=s['clock']
                    if a and a[-1] in SWAPS:
                        break
                self.assertEqual(a[:-1],[HOLD_E])
                self.assertIn(a[-1],SWAPS)
                self.assertGreaterEqual(s['clock']-pressed,1.38)
                self.assertLess(s['clock']-pressed,1.65)

    def test_tap_does_not_shorten_execution_or_earlier_skill_lock(self):
        with battle_as('1007',ready='') as (s,d,_,a), \
                patch('rotation_driver.resolve_interaction_key',return_value='F'):
            advance(s,d,.5,.6)
            r=d.rotation
            s['clock']=.63
            d.execute_edge(0,{},s['dispatch'],lambda:True,(720,1280,3),.63)
            self.assertEqual(a,['F'])
            self.assertTrue(r.swap_blocked(1.7))
            r.sent(1.80,'tap')
            self.assertTrue(r.swap_blocked(2.72))
            self.assertFalse(r.swap_blocked(2.74))
            r.sent(2.8,'Q')
            r.confirm(2.9,r.slot,'Q',2.8)
            r.sent(3.,'tap')
            self.assertTrue(r.swap_blocked(3.51))
            self.assertFalse(r.swap_blocked(3.53))
