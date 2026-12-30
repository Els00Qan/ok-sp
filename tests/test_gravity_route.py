"""No real input. Each fake skill and switch must survive Director.tick()."""
from contextlib import contextmanager
from itertools import permutations
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from character_rotation import HOLD_A, HOLD_E
from combat_planner import AdaptiveRotation, SkillState
from gravity_route import JOBS, gravity_route
from resource_marks import bounce_prompt, delivery_ready, magazine_rounds
from team_workshop import free_rotation
from tests.test_automatic_hud import magazine
from tests.test_character_rotation import battle_as
from tests.test_rotation_feedback import tick_at

PARTY = ('1001', '1509', '1013', '1505')


def _dial(needle, start=125, end=235):
    frame = np.zeros((720, 1280, 3), np.uint8)
    cv2.circle(frame, (800,345), 54, (85,80,166), 17)
    cv2.ellipse(frame, (800,345), (52,52), 0, start, end, (98,211,255), 6)
    theta = np.deg2rad(needle)
    cv2.line(frame, (800,345), (800+round(67*np.cos(theta)),345+round(67*np.sin(theta))),
             (255,255,255), 4)
    cv2.circle(frame, (800,345), 4, (36,211,232), -1)
    frame[419:429,795:805] = 192
    return frame


def _wings():
    frame = np.full((720,1280,3), 164, np.uint8)
    frame[629:641,638:641] = 80
    for x in (546,652):
        frame[641:644,x:x+81] = 237
    for x,y in ((1201,577),(1189,588),(1213,588)):
        frame[y:y+5,x:x+3] = 239
    return frame


class ActorHUD(TestCase):
    def test_spent_rounds_are_dark_slashes_in_order(self):
        for kept in range(1,7):
            img = magazine()
            for x in range(533+kept*12,605,12):
                img[640:643,x+8:x+11] = 30
                img[645:648,x+3:x+6] = 52
            self.assertEqual(magazine_rounds(img), kept)
            # A lost tip, white band or gap in the lit prefix is unknown.
            img[640:643,541:544] = 204
            self.assertIsNone(magazine_rounds(img))
        img = magazine()
        img[640:643,553:556] = 25
        img[645:648,548:551] = 44
        self.assertIsNone(magazine_rounds(img))

    def test_dual_wings_require_the_central_needle_and_transformed_e(self):
        self.assertTrue(delivery_ready(_wings()))
        for x,y,w,h in ((546,641,81,3),(652,641,81,3),(638,629,3,12),
                        (1189,588,3,5),(1201,577,3,5),(1213,588,3,5)):
            img = _wings()
            img[y:y+h,x:x+w] = 164
            self.assertFalse(delivery_ready(img))
        for bad in (None, img[:-1], img.astype(float), np.full_like(img,255)):
            self.assertFalse(delivery_ready(bad))
            self.assertIsNone(bounce_prompt(bad))

    def test_ring_pointer_and_highlight_are_separate_requirements(self):
        self.assertTrue(bounce_prompt(_dial(180)))
        self.assertTrue(bounce_prompt(_dial(90,35,145)))
        for where in (0,100,220,246,289):
            self.assertIs(bounce_prompt(_dial(where)), False, where)
        for y,x in ((345,800),(424,800)):
            img = _dial(180)
            img[y-9:y+9,x-9:x+9] = 255
            self.assertIsNone(bounce_prompt(img))
        img = _dial(180)
        cv2.line(img,(800,345),(800,280),(255,255,255),4)
        self.assertFalse(bounce_prompt(img))


@contextmanager
def live_hud(team=PARTY, slot=1):
    # A readable reactor anchors the HUD. It is deliberately NOT full.
    with battle_as(team[slot-1], team=team, slot=slot) as row, \
            patch('rotation_driver.reactor_full',return_value=False):
        s,dr,_,_ = row
        s['meters'] = {('1509','lance'):0, ('1509','heavy'):0,
                       ('1505','fluff'):0, ('1505','sugar'):100}
        for rid in ('1001','1002'):
            s['meters'][rid,'ammo'] = 100
            s['meters'][rid,'charge'] = 0
        s['delivery'] = False
        s['dial'] = None
        with patch('rotation_driver.delivery_ready',side_effect=lambda _:s['delivery']), \
                patch('rotation_driver.bounce_prompt',side_effect=lambda _:s['dial']):
            yield row


def advance(s, dr, *times):
    for t in times:
        tick_at(s, dr, t)


def drive(row, dt):
    """A simulated world confirms each action by a different visual change."""
    s, dr, journal, actions = row
    visits = []
    spent = set()
    shots = 0
    for i in range(int(40/dt)):
        prev = len(actions)
        if s['team'][s['slot']-1]=='1509':
            s['lit']['E'] = s['meters']['1509','lance'] > 0
        tick_at(s,dr,round(.5+i*dt,6))
        r = dr.rotation
        if not r.gravity:
            break
        if len(actions)==prev:
            continue
        cmd = actions[-1]
        rid = s['team'][s['slot']-1]
        if cmd[-1].isdigit():
            s['slot'] = int(cmd[-1])
            s['lit'] = dict(E=True,Q=s['slot'] not in spent)
            continue
        if not visits or visits[-1][0] != rid:
            visits.append([rid,''])
        visits[-1][1] += {'attack':'A', HOLD_A:'L', HOLD_E:'H', 'trial_E':'E','trial_Q':'Q'}[cmd]
        if cmd == 'trial_Q':
            spent.add(s['slot'])
            s['lit']['Q'] = False
        if rid=='1509' and cmd==HOLD_A and r.cycle.job=='load':
            s['meters'][rid,'lance'] = s['meters'][rid,'heavy'] = 100
        if rid=='1509' and cmd=='attack' and r.cycle.job in ('fire','barrage'):
            steel=s['meters'][rid,'lance']
            if steel:
                s['meters'][rid,'lance'] = {100:67,67:33,33:0}[steel]
            else:
                s['meters'][rid,'heavy'] = 0
        if rid in ('1001','1002'):
            if cmd=='trial_E':
                shots += 1
                remaining = round(s['meters'][rid,'ammo']*.06)-1
                s['meters'][rid,'ammo'] = round(100*remaining/6)
                if shots==6:
                    s['meters'][rid,'charge'] = 100
            elif cmd=='attack' and s['meters'][rid,'ammo']<=17:
                s['meters'][rid,'ammo'] = 50
            elif cmd==HOLD_E:
                s['meters'][rid,'charge'] = 0
        elif cmd=='trial_E':
            if rid=='1013' and r.cycle.job=='delivery':
                s['delivery'] = True
            else:
                s['lit']['E'] = False
    return [(rid,seq) for rid,seq in visits]


class CoordinatedVisits(TestCase):
    def test_two_builds_with_reordered_slots_and_different_frame_intervals(self):
        a = [('1509','L'), ('1013','E'), ('1505','QL'), ('1509','L'),
             ('1505','E'), ('1001','EEE'), ('1509','EAAAAQ'), ('1001','EEAEH'),
             ('1013','EHQ'), ('1001','QEEAEA')]
        b = [('1509','L'), ('1014','AAAAQEL'), ('1013','E'), ('1509','L'),
             ('1013','EHQ'), ('1002','EEEA'), ('1509','EAAAAQ'), ('1002','QEEAEH')]
        for team, expected in ((PARTY,a), (PARTY[::-1],a), (('1002','1509','1013','1014'),b),
                               (('1509','1014','1002','1013'),b)):
            for dt in (.033,.1,.2):
                with self.subTest(team=team,dt=dt), live_hud(team) as row:
                    self.assertEqual(drive(row,dt), expected)
                    s,dr,journal,actions = row
                    self.assertTrue(dr.rotation.gravity_repeat)
                    self.assertEqual(dr.rotation.switches,len(expected)-int(team[0]=='1509'))
                    self.assertNotIn('execute',actions)
                    self.assertNotIn('trial_F',actions)
                    self.assertTrue(any(x.get('entry_job')=='volley' or x.get('entry_job')=='reload'
                                        for x in journal.snapshot()))
                    self.assertTrue(all(x['visit_ms']==0 for x in journal.snapshot()
                                        if x.get('reason')=='切人已确认'))

    def test_every_permutation_uses_actor_ids_not_the_four_default_keys(self):
        for detective in ('1001','1002'):
            for support in ('1014','1505'):
                for party in permutations((detective, '1509', '1013', support)):
                    with self.subTest(party=party):
                        route = gravity_route(party)
                        self.assertEqual(party[route.visits[0][0]-1],'1509')
                        self.assertEqual(party[route.visits[-1][0]-1],detective)
                        self.assertTrue(all(job in JOBS for _,job in route.visits))
                        plan = free_rotation(party)
                        r = AdaptiveRotation(SkillState(party,{})).configure(party,plan)
                        self.assertIsNone(r.gravity)
        self.assertIsNone(gravity_route(('1001','1509','1013','1006')))
        self.assertIsNone(gravity_route(('1001','1002','1509','1013')))

    def test_confirmation_frame_is_used_once_and_does_not_fire_by_itself(self):
        with live_hud() as (s,d,j,a):
            advance(s,d,.5,.6,.7)
            r=d.rotation
            self.assertEqual(a,['trial_2'])
            self.assertEqual(r.gravity.index,-1)
            self.assertEqual(r.switches,0)
            s['slot']=2
            tick_at(s,d,.75)
            self.assertEqual(r.slot,1)
            self.assertEqual(r.gravity.index,-1)
            tick_at(s,d,.80)
            self.assertEqual(r.gravity.index,0)
            self.assertEqual(a,['trial_2'])
            tick_at(s,d,.85)
            self.assertEqual(a,['trial_2',HOLD_A])
            self.assertEqual([x['visit_ms'] for x in j.snapshot() if x.get('held_skill')],[50])

    def test_recover_from_missing_actor_without_a_phantom_filler_tap(self):
        with live_hud() as (s,d,j,a):
            advance(s,d,.5,.6,.7)
            s['slot']=2
            advance(s,d,.8,.9,1.)
            s['slot']=None
            tick_at(s,d,1.05)
            s['slot']=2
            tick_at(s,d,1.15)
            self.assertEqual(a,['trial_2',HOLD_A])
            self.assertFalse(d.rotation.cycle.held)
            self.assertFalse(any(x['kind']=='rotation_tap' for x in j.snapshot()))

    def test_last_portrait_check_can_cancel_a_switch_before_the_key_is_sent(self):
        with live_hud() as (s,dr,j,a):
            advance(s,dr,.5,.6)
            s['team']=None
            def knocked_out(*_):
                dr.party.missing=2
                return True
            with patch.object(dr.party,'partial',side_effect=knocked_out):
                advance(s,dr,.7)
            self.assertEqual(dr.rotation.exhausted,{2})
            self.assertIsNone(dr.rotation.target)
            self.assertIsNone(dr.rotation.gravity)
            self.assertEqual(a,[])

    def test_wrong_switch_and_exhausted_or_missed_actor_leave_the_opener(self):
        for mode in ('wrong','exhausted','missed','manual'):
            with self.subTest(mode=mode), live_hud() as (s,d,j,a):
                advance(s,d,.5,.6,.7)
                r=d.rotation
                if mode=='wrong':
                    s['slot']=4
                    advance(s,d,.8,.9)
                    self.assertEqual(r.slot,4)
                elif mode=='exhausted':
                    r.skip_exhausted(.8)
                elif mode=='missed':
                    r.defer_switch(.8)
                else:
                    d.interrupt(.8)
                self.assertIsNone(r.gravity)
                self.assertIsNone(r.target)
                self.assertEqual(r.switches,0)
                self.assertEqual(a,['trial_2'])
                if mode in ('exhausted','missed'):
                    advance(s,d,1.3,1.4,1.5,1.6,1.7,1.8)
                    self.assertEqual(a.count('trial_2'),1)

    def test_after_one_cycle_only_a_new_verified_support_q_resumes_its_followup(self):
        with live_hud() as row:
            drive(row,.1)
            s,d,_,_=row
            r=d.rotation
            self.assertTrue(r.gravity_repeat)
            now = s['clock']+1.2
            r.target=4
            s['slot']=4
            s['lit']=dict(E=False,Q=False)
            advance(s,d,now,now+.1)
            s['lit']['Q']=True
            advance(s,d,now+.2,now+.3)
            self.assertEqual(row[-1][-1],'trial_Q')
            self.assertIsNone(r.gravity)
            r.confirm(now+.4,3,'Q',now+.3)
            self.assertIsNone(r.gravity)
            s['lit']['Q']=False
            advance(s,d,now+.45,now+.55)
            self.assertEqual(r.gravity.job,'gather')
            self.assertEqual(r.cycle.job,'gather')
            d.interrupt(now+.60)
            self.assertIsNone(r.gravity)
            self.assertFalse(r.gravity_repeat)

    def test_long_hud_gap_cannot_reuse_the_last_cycle(self):
        with live_hud() as row:
            drive(row,.1)
            s,d,_,a=row
            self.assertTrue(d.rotation.gravity_repeat)
            before=len(a)
            tick_at(s,d,s['clock']+8.)
            self.assertIsNone(d.rotation)
            self.assertEqual(len(a),before)

    def test_unknown_reactor_keeps_ordinary_rotation(self):
        with live_hud() as (s,d,_,a), patch('rotation_driver.reactor_full',return_value=None):
            advance(s,d,.5,.6,.7,.8)
            self.assertIsNone(d.rotation.gravity)
            self.assertEqual(a,['trial_E'])

    def test_unconfirmed_shots_never_become_a_full_volley_even_with_q_lit(self):
        with live_hud() as (s,d,_,a):
            prepare_return(s,d,1,'volley')
            advance(s,d,.5,.6,.7,.8,.9,1.,1.2,1.4,1.6,1.8,2.)
            self.assertEqual(a,['trial_E'])
            advance(s,d,2.21,2.3)
            self.assertEqual(a,['trial_E','trial_2'])

    def test_early_dim_does_not_close_a_late_paid_shot_or_enable_a_free_one(self):
        for detective in ('1001','1002'):
            for gap in (.05,.15,.2,.25):
                for spent in (True,False):
                    team=(detective,*PARTY[1:])
                    with self.subTest(id=detective,gap=gap,spent=spent), live_hud(team) as (s,d,j,a):
                        prepare_return(s,d,1,'volley')
                        advance(s,d,.5,.6,.7)
                        self.assertEqual(a,['trial_E'])
                        for i in range(1,round(2./gap)+1):
                            age=round(i*gap,4)
                            s['lit']['E']=age>.68
                            if spent and age>=.45:
                                s['meters'][detective,'ammo']=83
                            tick_at(s,d,round(.7+age,4))
                            if len(a)>1:
                                break
                        self.assertEqual(a,['trial_E','trial_E' if spent else 'trial_2'])
                        receipts=[x for x in j.snapshot() if x['kind']=='skill_feedback']
                        if spent:
                            self.assertEqual(receipts[0]['reason'],'资源条连续下降')
                            self.assertEqual(receipts[0]['after'],83)

    def test_defense_between_arrival_and_attack_invalidates_the_pair(self):
        with live_hud() as (s,d,_,a):
            prepare_return(s,d,1,'volley')
            advance(s,d,.5,.6)
            d.interrupt(.63,defense='guard')
            advance(s,d,.99,1.04)
            self.assertFalse(a)
            tick_at(s,d,1.10)
            self.assertEqual(a,['trial_E'])

    def test_translation_of_jobs_and_observed_decisions(self):
        import i18n
        self.addCleanup(i18n.set_language, i18n.get_language())
        i18n.set_language('en_US')
        messages=set(JOBS.values())
        for support in ('1014','1505'):
            with live_hud((*PARTY[:3], support)) as row:
                drive(row,.1)
                messages.update(e['reason'] for e in row[2].snapshot() if e['kind']=='rotation')
        for text in sorted(messages):
            with self.subTest(text=text):
                self.assertNotRegex(i18n.combat_text(text),'[一-龥]')


def prepare_return(s,d,slot,job):
    r=d.rotation
    ix=r.gravity.visits.index((slot,job))
    r.gravity.index=ix-1
    r.gravity.pending=ix
    r.gravity.expires=12.
    r.slot=r.candidate=r.gravity.visits[ix-1][0]
    r.target=s['slot']=slot
    r.retry_at=1.8
    r.cycle.reset_visit(r.slot)


class FollowUpPriority(TestCase):
    def test_no_double_tap_on_one_dial_and_no_more_than_two_followups(self):
        with live_hud() as (s,d,j,a):
            prepare_return(s,d,4,'bounce')
            advance(s,d,.5,.6,.7)
            self.assertEqual(a,['trial_E'])
            s['dial']=False
            advance(s,d,1.1,1.25)
            self.assertEqual(a,['trial_E'])
            s['dial']=True
            advance(s,d,1.35,1.45,1.6,1.8,2.,2.1)
            self.assertEqual(a,['trial_E']*2)
            s['dial']=None
            advance(s,d,2.2,2.3)
            s['dial']=True
            advance(s,d,2.4,2.5,2.6,2.7,3.,3.2)
            self.assertEqual(a.count('trial_E'),3)
            self.assertNotIn('attack',a)
            self.assertNotIn(HOLD_A,a)

    def test_bounce_does_not_continue_after_a_guard_bad_delivery_or_a_missing_icon(self):
        for failure in ('defense','uncertain','glyph','stale','absent'):
            with self.subTest(failure=failure), live_hud() as (s,d,j,a):
                prepare_return(s,d,4,'bounce')
                if failure=='uncertain':
                    def unclear(h,key,seen,opts,*args):
                        opts['attempt'].pressed=True
                        return False
                    s['dispatch_impl']=unclear
                advance(s,d,.5,.6,.7)
                s['dial']=False
                advance(s,d,.8,1.)
                if failure=='defense':
                    d.interrupt(1.06,defense='guard')
                if failure=='glyph':
                    s['lit']['E']=None
                s['dial']=None if failure=='absent' else True
                tick_at(s,d,1.45 if failure=='stale' else 1.30)
                s['dial']=None
                advance(s,d,1.5,1.6,1.7,1.95,2.15,2.4,2.7)
                self.assertEqual(a.count('trial_E'),1)
                self.assertNotIn(HOLD_A,a)

    def test_unavailable_or_interrupted_double_wings_do_not_turn_into_a_hold(self):
        for mode in ('normal','cancel','missing','guard'):
            with self.subTest(mode=mode), live_hud() as (s,d,j,a):
                prepare_return(s,d,3,'delivery')
                advance(s,d,.5,.6,.7)
                s['delivery']=True
                advance(s,d,.85,1.,1.15)
                if mode=='cancel':
                    s['delivery']=False
                if mode=='missing':
                    s['slot']=None
                if mode=='guard':
                    d.interrupt(1.17,defense='guard')
                advance(s,d,1.22,1.3,1.4)
                self.assertEqual(a.count(HOLD_E),int(mode=='normal'))
                self.assertEqual(a.count('trial_E'),1)
                if mode=='normal':
                    self.assertNotIn('attack',a)
                    self.assertEqual(a,['trial_E',HOLD_E])
                    d.interrupt(1.41,defense='dodge')
                    self.assertFalse(d.rotation.cycle.held)

    def test_volley_reserves_the_next_actor_while_the_e_icon_is_dim(self):
        with live_hud() as (s,d,j,a):
            prepare_return(s,d,1,'volley')
            advance(s,d,.5,.6,.7)
            s['meters']['1001','ammo']=83
            s['lit']['E']=False
            advance(s,d,.8,.9,1.,1.1,1.25,1.38)
            self.assertEqual(a,['trial_E'])
            s['lit']['E']=True
            advance(s,d,1.49,1.54)
            self.assertEqual(a,['trial_E','trial_E'])
