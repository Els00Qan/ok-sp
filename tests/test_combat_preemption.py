"""Cross the recognition / actual down boundary without operating a window."""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from combat_dispatch import OffenseGate, attack_options
from role_policy import Policies
from tests.test_rotation_feedback import FRAME, harness, tick_at
from tests.test_tactics_runtime import battle, frames, feedback


class LateInput(unittest.TestCase):
    def test_check_is_reused_for_a_fast_down_and_repeated_after_slow_activation(self):
        clock=Mock(return_value=1.007)
        peek=Mock(side_effect=(False,True))
        gate=OffenseGate(1.,clock,peek)
        self.assertTrue(gate.allowed())
        peek.assert_not_called()
        clock.return_value=1.021
        self.assertTrue(gate.allowed())
        clock.return_value=1.026
        self.assertTrue(gate.allowed())
        peek.assert_called_once()
        clock.return_value=1.046
        self.assertFalse(gate.allowed())
        self.assertFalse(gate.allowed())
        self.assertEqual(peek.call_count,2)
        self.assertEqual(gate.reason,'new_frame')

    def test_a_new_frame_never_refreshes_the_absolute_deadline(self):
        clock=Mock(return_value=3.14)
        def peek():
            clock.return_value=3.17
            return False
        gate=OffenseGate(3.,clock,peek)
        self.assertFalse(gate.allowed())
        self.assertEqual(gate.reason,'stale_frame')
        for now in (2.9,3.161):
            check=Mock(return_value=False)
            self.assertFalse(OffenseGate(3.,lambda:now,check).allowed())
            check.assert_not_called()

    def test_simplified_same_deadline_and_no_down_between_defenses(self):
        g=SimpleNamespace(prompt='guard',details={'decision':'latched'},pending=None,repeat_until=4.)
        for bg in (True,False):
            opts=attack_options({'background':bg,'guard':True},g,3.91,lambda:3.95,lambda:False)
            self.assertTrue(opts['wait_repeat'])
            self.assertNotIn('attack_recheck',opts)
            opts=attack_options({'background':bg},g,4.,lambda:4.162,lambda:False)
            self.assertTrue(opts['attack_recheck']())
            self.assertFalse(opts['attack_on_time']())

    @staticmethod
    def enter(s,d,t,peek,*,age=.008):
        s['clock']=t+age
        return d.tick(FRAME,t,None,Mock(),s['dispatch'],42,{},lambda:True,FRAME.shape,recheck=peek)

    def test_no_failure_or_phantom_skill_on_a_late_preemption(self):
        for expired in (False,True):
            with self.subTest(expired=expired),battle(lit={'Q':True}) as (s,d,j,requested):
                frames(s,d,5,7)
                def delayed(h,k,seen,opts,valid,shape):
                    self.assertEqual(k,'trial_Q')
                    attempt=opts['attempt']
                    s['clock']+=.04
                    if expired:
                        self.assertTrue(attempt.before_press())
                        s['clock']+=.12
                        return attempt.on_time()
                    return attempt.before_press()
                s['dispatch_impl']=delayed
                cue=Mock(return_value=not expired)
                self.assertTrue(self.enter(s,d,.8,cue))
                cue.assert_called_once()
                self.assertFalse(feedback(j))
                self.assertIsNone(d.feedback)
                r=d.rotation
                self.assertFalse(r.tried or r.failed_skills or r.spent)
                self.assertEqual([x['reason'] for x in j.snapshot() if x['kind']=='rotation_recheck'],
                                 ['stale_frame' if expired else 'new_frame'])
                requested.clear()
                s['dispatch_impl']=None
                d.interrupt(1.01,defense='dodge')
                frames(s,d,11,19)
                self.assertEqual([k for k in requested if k!='attack'],['trial_Q'])

    def test_deferred_filler_never_reports_a_posted_tap(self):
        with battle() as (s,d,j,requested):
            # Missing the active portrait of a known team no longer
            # authorizes an attack. Test the fallback on an unknown party.
            s['slot']=None
            tick_at(s,d,.5)
            self.assertFalse(requested)
            d.reset()
            s['team']=None
            tick_at(s,d,.6)
            self.assertFalse(requested)
            def delayed(_,k,seen,opts,*args):
                self.assertEqual(k,'attack')
                s['clock']+=.035
                return opts['attempt'].before_press()
            s['dispatch_impl']=delayed
            self.assertTrue(self.enter(s,d,1.2,lambda:True))
            self.assertEqual(d.pulse_at,0.)
            self.assertFalse(any(x['kind']=='rotation_tap' for x in j.snapshot()))
            self.assertEqual(j.snapshot()[-1]['key'],'tap')

    def test_preempted_prompt_must_be_reverified_and_is_not_consumed(self):
        with battle() as (s,d,j,requested):
            frames(s,d,5,6)
            with patch('rotation_driver.resolve_interaction_key',return_value='F'), \
                    patch.object(d,'decide',return_value='execute'):
                def delayed(_,k,seen,opts,*args):
                    self.assertEqual(k,'F')
                    s['clock']+=.04
                    return opts['attempt'].before_press()
                s['dispatch_impl']=delayed
                self.assertTrue(self.enter(s,d,.7,lambda:True))
                self.assertFalse(d.execution.fired)
                self.assertEqual(d.execution.streak,0)
                self.assertEqual(j.snapshot()[-1]['key'],'execute')

    @contextmanager
    def axis(self,script):
        p=Policies(None)
        team=('1502','1509','1001','1501')
        self.assertIsNone(p.set_script(team[0],script))
        with harness(team,p.plan(),lit={'E':True,'Q':True}) as (s,d,j,a), \
                patch('rotation_driver.exhausted_slot',return_value=False):
            d.background=True
            delivered=[]
            for t in (10.,10.25,10.35):
                self.enter(s,d,t,None)
            def post(h,key,seen,opts,*args):
                attempt=opts['attempt']
                s['clock']+=.04
                if key.startswith(('trial_up:', 'trial_mup', 'trial_rup')):
                    self.assertIsNone(attempt.before_press)
                    self.assertIsNone(attempt.on_time)
                elif not attempt.before_press() or not attempt.on_time():
                    return False
                delivered.append(key)
                return True
            s['dispatch_impl']=post
            self.assertEqual(a,[])
            yield s,d,j,delivered

    def test_axis_holds_and_switches_are_not_consumed_before_down(self):
        cases=(('l_click','trial_mdown'),('keydown(A),keyup(A)','trial_down:A'),
               ('walk(W,.2)','trial_down:W'),('holdE(.2)','trial_down:E'),
               ('switch(2)','trial_2'),('E','trial_E'),('Q','trial_Q'))
        for script,first in cases:
            with self.subTest(script=script),self.axis(script) as (s,d,j,moves):
                peek=Mock(return_value=True)
                for t in (10.45,10.55,10.65):
                    self.enter(s,d,t,peek)
                    if peek.called:
                        break
                peek.assert_called_once()
                self.assertFalse(moves)
                self.assertFalse(d.rotation.held)
                self.assertIsNone(d.feedback)
                self.assertEqual(j.snapshot()[-1]['kind'],'rotation_recheck')
                self.assertEqual(d.rotation.step,0)
                d.interrupt(10.71,defense='guard')
                for t in (10.8,11.1,11.2,11.3,11.4):
                    self.enter(s,d,t,lambda:False)
                    if moves:
                        break
                self.assertEqual(moves,[first])

    def test_axis_up_does_not_wait_for_a_camera_read(self):
        with self.axis('l_click,switch(3)') as (s,d,j,moves):
            self.enter(s,d,10.45,lambda:False)
            peek=Mock(return_value=True)
            self.enter(s,d,10.58,peek,age=.027)
            self.assertEqual(moves,['trial_mdown','trial_mup'])
            peek.assert_not_called()

    def test_timed_skill_has_one_receipt_for_its_down_only(self):
        with self.axis('holdE(.2),switch(3)') as (s,d,j,moves):
            self.enter(s,d,10.45,lambda:False)
            self.assertEqual(moves,['trial_down:E'])
            self.assertEqual(d.feedback[:2], (1,'E'))
            s['lit']['E']=False
            self.enter(s,d,10.56,None)
            self.enter(s,d,10.74,None)
            self.assertEqual(moves,['trial_down:E','trial_up:E'])
            result = feedback(j)
            self.assertEqual(len(result),1)
            self.assertEqual(result[0]['reason'],'图标已连续两帧变暗')
            self.assertTrue(result[0]['held_skill'])
            self.assertIsNone(d.feedback)
