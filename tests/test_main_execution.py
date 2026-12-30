"""A prompt is an opportunity for the carry, never a blind interaction."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from execution_prompt import detect_execution_prompt
from project_paths import ASSETS
from tests.test_character_rotation import battle_as
from tests.test_execute_prompt33 import blank, prompt_frame, RED, WHITE
from tests.test_gravity_route import PARTY


def frame_key(active=True, letter='f', *, connected=False, ring=True):
    image = blank()
    x, y = 708, 380
    if active:
        cv2.circle(image, (x, y), 27, RED, -1)
        if connected:
            cv2.rectangle(image, (x+11, y-3), (x+220, y+15), RED, -1)
        if ring:
            cv2.ellipse(image, (x, y), (21, 21), 0, -90, 185, WHITE, 2, cv2.LINE_AA)
    with np.load(ASSETS/'anchors.npz', allow_pickle=False) as bank:
        cap = cv2.resize(bank[letter], (17, 17), interpolation=cv2.INTER_AREA)
    image[y-8:y+9,x-8:x+9] = cap[:,:,None]
    return image


def step(row, when, *, frame=None, move='', on=True, unsafe=False, combat=True, pending=False):
    s, d, _, a = row
    start = len(a)
    s['clock'] = when
    image = prompt_frame() if frame is None else frame
    guard = SimpleNamespace(in_combat=combat, pending=pending, prompt='', details={})
    cfg = dict(auto_combat=True, auto_execute=on, managed_task=unsafe, guard=True,
               dodge=True, team_rotation=d.plan)
    d.control(image,when,None,Mock(),s['dispatch'],0,cfg,lambda:True,image.shape,guard,move)
    return a[start:]


def own(row, *, job='', ready='EQ'):
    s, d, _, _ = row
    r = d.rotation
    r.candidate = r.slot = s['slot']
    r.count = 4
    r.entered = .45
    r.cycle.reset_visit(r.slot)
    r.cycle.job = job
    s['lit'] = {'E': 'E' in ready, 'Q': 'Q' in ready}
    return r


class ScreenPrompts(TestCase):
    def test_keycap_center_survives_connected_red_effect_and_partial_ring(self):
        frame = frame_key(connected=True)
        prompt = detect_execution_prompt(frame)
        self.assertIsNotNone(prompt)
        self.assertLessEqual(max(abs(a-b) for a,b in zip(prompt.center,(708,380))),1)
        self.assertIsNone(detect_execution_prompt(frame_key(False)))
        self.assertIsNone(detect_execution_prompt(frame_key(ring=False)))
        self.assertIsNone(detect_execution_prompt(frame_key(connected=True,ring=False)))
        both = frame.copy()
        both[:,100:500] = frame[:,540:940]
        self.assertIsNone(detect_execution_prompt(both))


class MainExecution(TestCase):
    def setUp(self):
        p = patch('rotation_driver.resolve_interaction_key', return_value='F')
        p.start()
        self.addCleanup(p.stop)

    def test_press_on_main_even_with_active_route_or_lit_next_skill(self):
        for team in (PARTY,PARTY[::-1],('1013','1002','1509','1014')):
            slot = next(i for i,x in enumerate(team,1) if x in ('1001','1002'))
            with self.subTest(team=team), battle_as(team[slot-1],slot=slot,team=team) as row:
                r = own(row)
                self.assertIsNotNone(r.gravity)
                r.lit = frozenset([(slot,'E')])
                self.assertEqual(step(row,1.), [])
                self.assertEqual(step(row,1.07), ['F'])
                self.assertEqual(step(row,1.14), [])
                self.assertEqual(step(row,1.25), [])
                self.assertGreaterEqual(r.cycle.swap_after,3.1)
                self.assertEqual(row[3],['F'])

    def test_select_damage_role_by_id_then_require_new_actor_pair(self):
        for team in (PARTY,PARTY[::-1],('1013','1509','1505','1002'),
                     ('1007','1006','1503','1014'),('1501','1004','1007','1006')):
            target = next(i for i,rid in enumerate(team,1) if rid in ('1001','1002','1503','1501'))
            source = next(i for i,rid in enumerate(team,1) if rid in ('1505','1007'))
            with self.subTest(team=team), battle_as(team[source-1],slot=source,team=team) as row:
                s,d,j,a = row
                r = own(row)
                r.tried.add('Q')
                step(row,1.)
                step(row,1.10)
                self.assertEqual(a,['trial_'+str(target)])
                s['slot'] = target
                for t in (1.21,1.30):
                    self.assertEqual(step(row,t), [])
                self.assertEqual(r.slot,target)
                self.assertNotIn('F',a)
                for t in (1.39,1.48,1.57):
                    step(row,t)
                self.assertEqual(a,['trial_'+str(target),'F'])
                self.assertEqual(r.switches,1)
                self.assertEqual([x['slot'] for x in j.snapshot() if
                                  x.get('sent') and x.get('combat_action')=='F'], [target])

    def test_second_pair_requires_current_visible_and_safe_prompt(self):
        for case in ('absent','guard','dodge','pending','unknown','inactive','binding',
                     'managed','off','cooldown','manual','switched','stuck'):
            with self.subTest(case=case), battle_as('1013',slot=3,team=PARTY) as row:
                s,d,_,a = row
                r=own(row)
                step(row,1.)
                step(row,1.08)
                self.assertEqual(a,['trial_1'])
                if case=='stuck':
                    for i in range(1,17):
                        step(row,1.08+i/10,frame=blank())
                    self.assertEqual(a.count('trial_1'),1)
                    self.assertNotIn('F',a)
                    continue
                s['slot']=1
                step(row,1.18)
                step(row,1.26)
                step(row,1.34)
                if case=='switched':s['slot']=4
                if case=='unknown':s['slot']=None
                if case=='cooldown':r.next_cast=3.
                if case=='manual':d.interrupt(1.36)
                with patch('rotation_driver.resolve_interaction_key',
                           return_value=None if case=='binding' else 'F'):
                    step(row,1.42,frame=blank() if case=='absent' else None,
                         move=case if case in ('guard','dodge') else '',
                         pending=case=='pending',on=case!='off',unsafe=case=='managed',
                         combat=case!='inactive')
                self.assertNotIn('F',a)

    def test_hold_burst_and_followups_are_never_abandoned_for_a_prompt(self):
        for mode in ('loading','sight','joint','charge','defense','spent','double'):
            with self.subTest(mode=mode), battle_as('1509',slot=2,team=PARTY) as row:
                s,d,_,a=row
                r=own(row)
                c=r.cycle
                if mode=='loading':c.load_retry_until=2.5
                if mode=='sight':s['sight']=True
                if mode=='joint':c.joint_until=2.5
                if mode=='charge':c.release_until=2.5
                if mode=='spent':r.exhausted.add(1)
                if mode=='double':c.remaining=2;c.deadline=c.next_tap=3.
                for t in (1.,1.07):
                    step(row,t,move='guard' if mode=='defense' else '')
                self.assertNotIn('F',a)
                self.assertNotIn('trial_1',a)


class RecoveredExecution(TestCase):
    """Drive the real portrait planner and dispatcher with a fake clock and key sink."""

    def setUp(self):
        key = patch('rotation_driver.resolve_interaction_key', return_value='F')
        key.start()
        self.addCleanup(key.stop)

    def test_switch_for_f_keeps_a_short_recheck_window_through_camera_cut(self):
        for team in (PARTY, PARTY[::-1], ('1013','1002','1014','1509')):
            source = team.index('1013') + 1
            damage = next(i for i, rid in enumerate(team, 1) if rid in ('1001','1002'))
            with self.subTest(team=team), battle_as('1013',slot=source,team=team) as row:
                s, _, _, a = row
                s['meters'][team[damage-1],'ammo'] = 100
                r = own(row)
                r.tried.add('Q')
                step(row,1.)
                step(row,1.08)
                self.assertEqual(a, ['trial_'+str(damage)])
                s['slot'] = damage
                step(row,1.16)
                step(row,1.24)
                self.assertEqual(r.slot, damage)
                self.assertEqual(step(row,1.32,frame=blank()), [])
                self.assertEqual(step(row,1.40), [])
                self.assertEqual(step(row,1.48), ['F'])
                self.assertEqual(r.switches,1)

    def test_switch_for_vanished_f_releases_normal_rotation_promptly(self):
        with battle_as('1013',slot=3,team=PARTY) as row:
            s, _, _, a = row
            s['meters']['1001','ammo'] = 100
            s['meters']['1001','charge'] = 15
            own(row).tried.add('Q')
            step(row,1.)
            step(row,1.08)
            s['slot'] = 1
            for t in (1.16,1.24,1.32,1.40,1.48,1.56,1.64):
                step(row,t,frame=blank())
            self.assertEqual(a, ['trial_1','trial_E'])

    def test_on_field_f_waits_for_real_skill_receipt_but_not_swap_cooldown(self):
        team = ('1502','1009','1014','1013')
        for spent in (True,False):
            with self.subTest(spent=spent), battle_as('1502',team=team) as row:
                s, d, _, a = row
                r = own(row)
                step(row,.92,frame=blank())
                step(row,1.,frame=blank())
                self.assertEqual(a,['trial_E'])
                if spent:
                    s['lit']['E'] = False
                    s['meters']['1502','gauge'] = 0
                for t in (1.32,1.40):
                    self.assertFalse(step(row,t))
                self.assertTrue(r.swap_blocked(1.47))
                self.assertEqual(bool(d.feedback),not spent)
                for t in (1.47,1.55):
                    step(row,t)
                self.assertEqual(a,['trial_E','F'] if spent else ['trial_E'])

    def test_two_enemies_need_real_clear_and_a_new_pair_not_a_second_swap(self):
        for gap in ('clear','same','single','invalid','changed'):
            with self.subTest(gap=gap), battle_as('1001',team=PARTY,ready='') as row:
                s, _, _, a = row
                r=own(row,ready='')
                step(row,1.)
                step(row,1.08)
                for t in (1.80,2.05):
                    step(row,t,frame=None if gap=='same' or gap=='single' and t<2 else blank(),
                         combat=gap!='invalid')
                self.assertEqual(a,['F'])
                self.assertTrue(r.swap_blocked(2.29))
                self.assertFalse(step(row,2.20,frame=prompt_frame(center=(810,350))))
                if gap=='changed':
                    s['slot']=3
                step(row,2.29,frame=prompt_frame(center=(810,350)))
                self.assertEqual(a.count('F'),1)
                if gap=='clear':
                    for n in range(24,32):
                        step(row,n/10,frame=prompt_frame(center=(810,350)))
                    self.assertEqual(a,['F'])
                    self.assertEqual(step(row,3.20,frame=prompt_frame(center=(810,350))),['F'])

    def test_portrait_loss_does_not_spend_the_next_prompt_grace_period(self):
        with battle_as('1001',team=PARTY) as row:
            s, _, _, a = row
            r=own(row)
            s['slot']=None
            step(row,1.)
            s['slot']=1
            step(row,1.12)
            self.assertIsNone(r.prompt_start)
            step(row,1.27)
            self.assertEqual(r.prompt_start,1.27)
            step(row,1.42)
            self.assertEqual(a,['F'])

    def test_never_retry_an_uncertain_press_and_bound_clean_refusals(self):
        for outcome in ('retry','refused','uncertain','defense','invisible'):
            with self.subTest(outcome=outcome), battle_as('1001',team=PARTY) as row:
                s, d, _, a = row
                own(row)
                def reject(_,key,seen,opts,*args):
                    self.assertEqual(key,'F')
                    if outcome=='uncertain':
                        opts['attempt'].pressed=True
                    return False
                s['dispatch_impl']=reject
                step(row,1.)
                step(row,1.08)
                self.assertEqual(a,['F'])
                self.assertEqual(d.execution.fired,outcome=='uncertain')
                if outcome!='refused':
                    s['dispatch_impl']=None
                step(row,1.30,move='guard' if outcome=='defense' else '',
                     frame=blank() if outcome=='invisible' else None)
                self.assertEqual(a.count('F'),1)
                step(row,1.37)
                self.assertEqual(a.count('F'),2 if outcome in ('retry','refused') else 1)
                if outcome=='refused':
                    s['dispatch_impl']=None
                    for n in range(15,35):
                        step(row,n/10)
                    self.assertEqual(a.count('F'),2)

    def test_combat_evidence_cannot_be_reused_by_a_bare_tick(self):
        with battle_as('1001',team=PARTY) as row:
            s, d, _, a = row
            own(row)
            step(row,1.)
            s['clock']=1.08
            img=prompt_frame()
            d.tick(img,s['clock'],None,Mock(),s['dispatch'],0,
                   dict(auto_combat=True,auto_execute=True),lambda:True,img.shape)
            self.assertNotIn('F',a)

    def test_free_execution_requires_confirmed_holder_and_no_pending_skill(self):
        from role_policy import Policies
        from tests.test_rotation_feedback import harness
        for pending in (True,False):
            with self.subTest(pending=pending), harness(PARTY, Policies(None).plan(auto_execute=True)) as row:
                s,d,_,a=row
                for t in (0.,.21,.42):
                    s['clock']=t
                    d.match(None,t)
                step(row,1.)
                step(row,1.08)
                self.assertEqual(d.rotation.slot,1)
                self.assertNotIn('F',a)
                if pending:
                    d.start_feedback(1.10,'E',True,None)
                    s['lit']['E']=True
                step(row,1.16)
                step(row,1.24)
                self.assertEqual(a.count('F'),0 if pending else 1)

    def test_f_requires_an_unambiguous_portrait_not_a_continuity_guess(self):
        with battle_as('1001',team=PARTY) as row, \
                patch('rotation_driver.same_holder',return_value=True):
            s, _, _, a = row
            own(row)
            step(row,1.)
            s['slot'] = None
            step(row,1.08)
            self.assertNotIn('F',a)
            s['slot']=1
            step(row,1.16)
            self.assertNotIn('F',a)

    def test_initial_execution_cut_does_not_rearm_a_persistent_f(self):
        with battle_as('1001',team=PARTY,ready='') as row:
            _, _, _, a = row
            own(row,ready='')
            step(row,1.)
            step(row,1.08)
            for n in range(12,26):
                step(row,n/10,frame=blank() if n<15 else None)
            self.assertEqual(a.count('F'),1)
