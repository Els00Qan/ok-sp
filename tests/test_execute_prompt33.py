"""Offline checks for red-ring execution recognition and the execute axis line.

Only synthetic frames and fake dispatch callbacks are used. No system hook,
real window or game input is touched.
"""
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

import actions
from combo_axis import ComboAxis, EXECUTE_WAIT
from combo_engine import compile_combo, describe
from execution_prompt import (ExecutionGate, MAX_FRAME_GAP,
                              detect_execution_prompt, resolve_interaction_key)
from replay import Journal
from role_policy import Policies, parse_plan, validated_timeline
from rotation_driver import Director


ROSTER=('1505','1509','1502','1501')
BG=(48,52,60)
RED=(36,36,214)
WHITE=(245,245,245)


def blank():
    return np.full((720,1280,3),BG,np.uint8)


def draw_prompt(img,center=(640,360),radius=34,letter='F',ring=True,disk=True):
    cx,cy=center
    r=float(radius)
    if disk:
        cv2.circle(img,(cx,cy),int(round(r)),RED,-1)
    if ring:
        cv2.circle(img,(cx,cy),int(round(r)),WHITE,max(2,int(round(r*.09))))
    if not letter:
        return img
    thick=max(2,int(round(r*.12)))
    left=int(round(cx-.20*r))
    right=int(round(cx+.30*r))
    top=int(round(cy-.42*r))
    bottom=int(round(cy+.42*r))
    mid=int(round(cy+.02*r))
    if letter=='F':
        cv2.line(img,(left,top),(left,bottom),WHITE,thick)
        cv2.line(img,(left,top),(right,top),WHITE,thick)
        cv2.line(img,(left,mid),(int(round(cx+.18*r)),mid),WHITE,thick)
    elif letter=='E':
        cv2.line(img,(left,top),(left,bottom),WHITE,thick)
        cv2.line(img,(left,top),(right,top),WHITE,thick)
        cv2.line(img,(left,mid),(int(round(cx+.18*r)),mid),WHITE,thick)
        cv2.line(img,(left,bottom),(right,bottom),WHITE,thick)
    elif letter=='H':
        cv2.line(img,(left,top),(left,bottom),WHITE,thick)
        cv2.line(img,(right,top),(right,bottom),WHITE,thick)
        cv2.line(img,(left,mid),(right,mid),WHITE,thick)
    elif letter=='T':
        cv2.line(img,(left,top),(right,top),WHITE,thick)
        cv2.line(img,(int(round(cx+.05*r)),top),(int(round(cx+.05*r)),bottom),WHITE,thick)
    return img


def prompt_frame(**kw):
    return draw_prompt(blank(),**kw)


def settle(axis,slot,now,e=True,q=True):
    axis.observe(now,slot,e,q)
    return axis.observe(now+.1,slot,e,q)


class PromptVisionTests(unittest.TestCase):
    def test_red_disk_white_ring_and_verifiable_f_are_detected(self):
        for center,radius in (((320,240),24),((640,360),34),((900,430),40)):
            with self.subTest(center=center,radius=radius):
                img=prompt_frame(center=center,radius=radius)
                found=detect_execution_prompt(img)
                self.assertIsNotNone(found)
                self.assertEqual(found.label,'F')
                self.assertLessEqual(abs(found.center[0]-center[0]),2)
                self.assertLessEqual(abs(found.center[1]-center[1]),2)
                self.assertGreater(found.radius,0)

    def test_scaled_keycap_both_closed_and_partial_ring(self):
        from project_paths import ASSETS
        from viewport import task_frame
        with np.load(ASSETS/'anchors.npz',allow_pickle=False) as bank:
            key=bank['f']
        for height in (720,1080,1440,2160):
            def pixels(x):return round(x*height/1080)
            center=(pixels(878),pixels(330))
            n=pixels(26)
            x,y=(c-n//2 for c in center)
            for degrees in (360,255,90):
                with self.subTest(height=height,degrees=degrees):
                    img=np.full((height,pixels(1920),3),53,np.uint8)
                    cv2.circle(img,center,pixels(40),RED,-1,cv2.LINE_AA)
                    cv2.ellipse(img,center,(pixels(31),)*2,0,-40,degrees-40,WHITE,
                                pixels(3),cv2.LINE_AA)
                    self.assertIsNone(detect_execution_prompt(task_frame(img)))
                    img[y:y+n,x:x+n]=cv2.resize(key,(n,n),interpolation=cv2.INTER_CUBIC)[:,:,None]
                    result=detect_execution_prompt(task_frame(img))
                    self.assertEqual(bool(result),degrees>180)

    def test_multiple_prompts_or_hud_never_choose_an_enemy(self):
        both=draw_prompt(prompt_frame(),center=(890,353))
        self.assertIsNone(detect_execution_prompt(both))
        self.assertIsNone(detect_execution_prompt(prompt_frame(center=(1127,670))))

    def test_incomplete_or_wrong_letters_are_rejected(self):
        for name,img in (
                ('plain',blank()),
                ('red_only',draw_prompt(blank(),ring=False,letter='')),
                ('no_ring',draw_prompt(blank(),ring=False)),
                ('no_letter',draw_prompt(blank(),letter='')),
                ('letter_e',draw_prompt(blank(),letter='E')),
                ('letter_h',draw_prompt(blank(),letter='H')),
                ('letter_t',draw_prompt(blank(),letter='T'))):
            with self.subTest(name=name):
                self.assertIsNone(detect_execution_prompt(img))

    def test_invalid_frames_and_other_expected_labels_are_rejected(self):
        good=prompt_frame()
        for frame in (None,good[:,:,0],good[:360],good.astype(float),
                      np.zeros((720,1280),np.uint8)):
            self.assertIsNone(detect_execution_prompt(frame))
        self.assertIsNone(detect_execution_prompt(good,expected_label='G'))


class PromptGateTests(unittest.TestCase):
    def test_two_fresh_stable_combat_frames_fire_once_and_rearm_after_disappear(self):
        gate=ExecutionGate()
        frame=prompt_frame()
        empty=blank()
        self.assertFalse(gate.observe(frame,1.,combat=True,actor=('1','1505')).ready)
        signal=gate.observe(frame,1.1,combat=True,actor=('1','1505'))
        self.assertTrue(signal.ready)
        self.assertEqual(signal.label,'F')
        gate.consume(1.1)
        self.assertFalse(gate.observe(frame,1.2,combat=True,actor=('1','1505')).ready)
        self.assertFalse(gate.observe(frame,1.3,combat=True,actor=('1','1505')).ready)
        self.assertFalse(gate.observe(empty,1.4,combat=True,actor=('1','1505')).ready)
        self.assertFalse(gate.observe(frame,1.5,combat=True,actor=('1','1505')).ready)
        self.assertFalse(gate.observe(frame,1.6,combat=True,actor=('1','1505')).ready)
        # A single obscured frame, invalid samples or a repeated source frame
        # cannot re-arm an already handled prompt.
        self.assertFalse(gate.observe(None,1.7,combat=True))
        self.assertFalse(gate.observe(empty,1.8,combat=True,frame_id=17))
        self.assertFalse(gate.observe(empty,1.9,combat=True,frame_id=17))
        self.assertTrue(gate.fired)
        self.assertFalse(gate.observe(empty,1.94,combat=True,frame_id=18))
        self.assertFalse(gate.fired)
        self.assertFalse(gate.observe(frame,1.95,combat=True,actor=('1','1505')))
        self.assertFalse(gate.observe(frame,1.99,combat=True,actor=('1','1505')))
        self.assertTrue(gate.observe(frame,2.12,combat=True,actor=('1','1505')))

    def test_same_timestamp_noncombat_blocked_and_unstable_pairs_never_fire(self):
        gate=ExecutionGate()
        frame=prompt_frame()
        self.assertFalse(gate.observe(frame,1.,combat=True))
        self.assertFalse(gate.observe(frame,1.,combat=True))
        self.assertFalse(gate.observe(frame,1.05,combat=False))
        self.assertFalse(gate.observe(frame,1.10,combat=True,blocked=True))
        self.assertFalse(gate.observe(frame,1.15,combat=True))
        self.assertTrue(gate.observe(frame,1.20,combat=True))
        # A moved or handed-off prompt starts a fresh pair.
        gate.reset()
        self.assertFalse(gate.observe(frame,2.,combat=True,actor=('1','1505')))
        self.assertFalse(gate.observe(prompt_frame(center=(650,360)),2.1,combat=True,
                                     actor=('1','1505')))
        self.assertTrue(gate.observe(prompt_frame(center=(650,360)),2.2,combat=True,
                                     actor=('1','1505')))
        gate.reset()
        self.assertFalse(gate.observe(frame,3.,combat=True,actor=('1','1505')))
        self.assertFalse(gate.observe(frame,3.1,combat=True,actor=('2','1509')))
        self.assertTrue(gate.observe(frame,3.2,combat=True,actor=('2','1509')))
        # A long gap invalidates the first frame of the pair.
        gate.reset()
        self.assertFalse(gate.observe(frame,4.,combat=True))
        self.assertFalse(gate.observe(frame,4.+MAX_FRAME_GAP+.1,combat=True))
        self.assertTrue(gate.observe(frame,4.+MAX_FRAME_GAP+.2,combat=True))

    def test_unknown_binding_never_arms_even_on_stable_frames(self):
        gate=ExecutionGate()
        frame=prompt_frame()
        for t in (1.,1.1,1.2):
            signal=gate.observe(frame,t,combat=True,allow=False,label=None)
            self.assertFalse(signal.ready)
            self.assertIn('键位',signal.reason)
        self.assertFalse(gate.observe(frame,1.3,combat=True,allow=True,label='F').ready)
        self.assertTrue(gate.observe(frame,1.4,combat=True,allow=True,label='F').ready)

    def test_project_interaction_mapping_is_verified_not_assumed(self):
        with patch.dict(actions.VIRTUAL,{'F':ord('F')}), \
             patch.dict(actions.SCANS,{'F':0x21}):
            self.assertEqual(resolve_interaction_key(),'F')
        with patch.dict(actions.VIRTUAL,{'F':ord('G')}):
            self.assertIsNone(resolve_interaction_key())
        with patch.dict(actions.VIRTUAL,{'F':ord('F'),'dodge':ord('F')}):
            self.assertIsNone(resolve_interaction_key())
        with patch.dict(actions.VIRTUAL,{'F':ord('F')}), \
             patch.dict(actions.SCANS,{'F':17}):
            self.assertIsNone(resolve_interaction_key())
        with patch.dict(actions.VIRTUAL,{},clear=True):
            self.assertIsNone(resolve_interaction_key())


class ExecuteAxisTests(unittest.TestCase):
    def test_execute_command_validation_and_description(self):
        steps,error=compile_combo('execute')
        self.assertIsNone(error)
        self.assertEqual(steps,[('execute',)])
        self.assertIsNone(compile_combo('if_(E, execute), switch(1)')[1])
        self.assertIn('execute',{name for name,*_ in describe()})
        for bad in ('execute(1)','if_(execute, E)','until(empty, execute)',
                    'execute, execute(2)'):
            self.assertTrue(compile_combo(bad)[1],bad)

    def test_execute_axis_declares_ownership_and_waits_with_timeout(self):
        a=ComboAxis(ROSTER,{'1502':'execute, switch(2)'})
        self.assertTrue(a.uses_execute)
        self.assertFalse(ComboAxis(ROSTER,{'1502':'E'}).uses_execute)
        self.assertTrue(ComboAxis(ROSTER,{'1502':'E'},entry='execute').uses_execute)
        self.assertTrue(ComboAxis(ROSTER,{'1502':'if_(E, execute)'}).uses_execute)
        settle(a,3,0.,False,False)
        self.assertEqual(a.observe(.2,3,False,False),'idle')
        self.assertIn('处决',a.reason)
        a.execution_ready=True
        self.assertEqual(a.observe(.3,3,False,False),'execute')
        a.sent(.3,'execute')
        self.assertEqual(a.observe(.4,3,False,False),'2')

        timeout=ComboAxis(ROSTER,{'1502':'execute, switch(2)'})
        settle(timeout,3,0.,False,False)
        self.assertEqual(timeout.observe(.2,3,False,False),'idle')
        self.assertEqual(timeout.observe(.2+EXECUTE_WAIT+.1,3,False,False),'2')

    def test_executed_unconfirmed_advances_without_replaying(self):
        a=ComboAxis(ROSTER,{'1502':'execute, switch(2)'})
        settle(a,3,0.,False,False)
        a.execution_ready=True
        self.assertEqual(a.observe(.3,3,False,False),'execute')
        a.executed(.3,False)
        self.assertEqual(a.observe(.4,3,False,False),'2')

    def test_timeline_validation_accepts_execute_steps(self):
        timeline=validated_timeline(
            dict(team=list(ROSTER),ticks=[0,0,100],repeat=False),
            'switch(1), execute',1)
        self.assertIsInstance(timeline,dict)

    def test_auto_execute_plan_option_is_default_off_and_strict(self):
        p=Policies(None)
        self.assertFalse(p.plan()['auto_execute'])
        self.assertFalse(parse_plan(p.plan())['auto_execute'])
        self.assertFalse(p.plan(auto_execute='yes')['auto_execute'])
        self.assertTrue(parse_plan(p.plan(auto_execute=True))['auto_execute'])


class DirectorExecuteTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.clock=stack.enter_context(patch('rotation_driver.time')).monotonic
        stack.enter_context(patch('rotation_driver.down',return_value=False))
        stack.enter_context(patch('rotation_driver.read_team',return_value=ROSTER))
        stack.enter_context(patch('rotation_driver.active_slot',return_value=1))
        stack.enter_context(patch('rotation_driver.lit_skill',return_value=True))
        stack.enter_context(patch('rotation_driver.gauge',return_value=None))
        stack.enter_context(patch.object(ComboAxis,'sample_resource'))
        self.key=stack.enter_context(patch('rotation_driver.resolve_interaction_key',
                                          return_value='F'))
        self.frame=prompt_frame()
        self.empty=blank()
        self.attack=Mock()
        self.send=Mock(return_value=True)
        self.valid=Mock(return_value=True)
        self.guard=SimpleNamespace(in_combat=True,pending=False,prompt='',details={})

    def start(self,script='',auto_execute=False):
        p=Policies(None)
        if script:
            self.assertIsNone(p.set_script(ROSTER[0],script))
        plan=p.plan(auto_execute=auto_execute)
        self.d=Director(plan,Journal(),Mock())
        self.d.background=True
        self.addCleanup(self.d.reset)
        for t in (10.,10.25,10.35):
            self.tick(t,self.empty)
        self.assertEqual(self.d.rotation.slot,1)
        self.send.reset_mock()

    def tick(self,t,frame=None,age=0.,move='',cfg_extra=None,guard=None):
        self.clock.return_value=t+age
        cfg=dict(guard=True,dodge=True,auto_combat=True,team_rotation=self.d.plan)
        if cfg_extra:
            cfg.update(cfg_extra)
        return self.d.control(self.empty if frame is None else frame,t,None,self.attack,
                              self.send,42,cfg,self.valid,self.empty.shape,
                              guard or self.guard,move)

    def keys(self):
        return [call.args[1] for call in self.send.call_args_list]

    def test_targeted_f_waits_for_target_and_new_prompt_pair(self):
        self.start('F(1509)',auto_execute=True)
        self.tick(10.5,self.frame)
        self.assertEqual(self.keys(),[])
        self.tick(10.6,self.frame)
        self.assertEqual(self.keys(),['trial_2'])
        self.assertEqual(self.d.rotation.pending_exec,2)
        for t in (10.7,10.8):
            self.tick(t,self.frame)
        with patch('rotation_driver.active_slot',return_value=2):
            for t in (10.9,11.0,11.1):
                self.tick(t,self.empty)
            self.assertEqual(self.keys(),['trial_2'])
            self.tick(11.2,self.frame)
            self.assertEqual(self.keys(),['trial_2'])
            for t in (11.3,11.4,11.5):
                self.tick(t,self.frame)
        self.assertEqual(self.keys(),['trial_2','F'])
        self.assertFalse(self.d.rotation.pending_exec)
        self.assertEqual(self.d.rotation.slot,2)

    def test_targeted_f_aborts_if_another_portrait_takes_over(self):
        self.start('F(2)')
        self.tick(10.5,self.frame)
        self.tick(10.6,self.frame)
        with patch('rotation_driver.active_slot',return_value=3):
            for i in range(8):
                self.tick(10.7+i*.1,self.frame)
        self.assertFalse(self.d.rotation.pending_exec)
        self.assertEqual(self.keys(),['trial_2'])

    def test_missing_target_never_executes_on_current_actor_even_with_auto_on(self):
        self.start('F(9999), wait(1)',auto_execute=True)
        for i in range(15):
            self.tick(10.5+i*.1,self.frame)
        self.assertEqual(self.keys(),[])
        self.assertFalse(self.d.rotation.pending_exec)

    def test_denied_or_expired_target_switch_does_not_arm_f(self):
        self.start('F(2)')
        self.tick(10.5,self.frame)
        self.tick(10.6,self.frame,age=.2)
        self.assertEqual(self.keys(),[])
        self.send.return_value=False
        for i in range(11):
            self.tick(10.7+i*.1,self.frame)
        self.assertTrue(self.keys())
        self.assertEqual(set(self.keys()),{'trial_2'})
        self.assertFalse(self.d.rotation.target)
        self.assertFalse(self.d.rotation.pending_exec)
        self.assertFalse(self.d.rotation._exec_key)
        with patch('rotation_driver.active_slot',return_value=2):
            for i in range(8):
                self.tick(11.9+i*.1,self.frame)
        self.assertNotIn('F',self.keys())

    def test_targeted_f_does_not_switch_if_binding_or_combat_missing(self):
        self.start('F(2)')
        self.key.return_value=None
        self.tick(10.5,self.frame)
        self.tick(10.6,self.frame)
        self.key.return_value='F'
        self.guard.in_combat=False
        self.tick(10.7,self.frame)
        self.tick(10.8,self.frame)
        self.assertEqual(self.keys(),[])

    def test_cycle_suppresses_global_execution_during_handoff(self):
        self.start('switch(5), wait(1)',auto_execute=True)
        for t in (10.5,10.6,10.7,10.8,10.9):
            self.tick(t,self.frame)
        self.assertEqual(self.keys(),['trial_5'])
        self.assertIsNone(self.d.rotation.target)
        self.assertEqual(self.d.rotation.slot,1)

    def test_configured_execute_axis_fires_once_and_rearms_after_vanish(self):
        self.start('execute')
        self.tick(10.5,self.frame)
        self.assertFalse(self.send.called)
        self.tick(10.6,self.frame)
        self.assertEqual(self.keys(),['F'])
        for t in (10.7,10.8,10.9):
            self.tick(t,self.frame)
        self.assertEqual(self.send.call_count,1)
        self.tick(11.0,self.empty)
        self.tick(11.1,self.frame)
        self.assertEqual(self.send.call_count,1)
        self.tick(11.2,self.frame)
        self.assertEqual(self.keys(),['F'])
        self.tick(11.3,self.empty)
        self.tick(11.4,self.empty)
        self.tick(11.6,self.frame)
        self.tick(11.7,self.frame)
        self.assertEqual(self.keys(),['F','F'])

    def test_global_auto_execute_is_off_by_default_and_fires_once_when_enabled(self):
        self.start('')
        for t in (10.5,10.6,10.7):
            self.tick(t,self.frame)
        self.assertFalse(self.send.called)
        for t in (10.8,10.9):
            self.tick(t,self.frame,cfg_extra={'auto_execute':True})
        self.assertEqual(self.keys(),['F'])
        self.tick(11.0,self.frame,cfg_extra={'auto_execute':True})
        self.assertEqual(self.send.call_count,1)
        self.tick(11.1,self.empty,cfg_extra={'auto_execute':True})
        self.tick(11.2,self.frame,cfg_extra={'auto_execute':True})
        self.assertEqual(self.send.call_count,1)
        self.tick(11.3,self.frame,cfg_extra={'auto_execute':True})
        self.assertEqual(self.keys(),['F'])
        for t in (11.5,11.6):
            self.tick(t,self.empty,cfg_extra={'auto_execute':True})
        for t in (12.0,12.1):
            self.tick(t,self.frame,cfg_extra={'auto_execute':True})
        self.assertEqual(self.keys(),['F','F'])

    def test_configured_execute_axis_suppresses_global_duplicate(self):
        self.start('execute, attack(2)',auto_execute=True)
        for t in (10.5,10.6,10.7,10.8):
            self.tick(t,self.frame)
        self.assertEqual(self.keys(),['F'])
        self.assertTrue(self.d.rotation.uses_execute)

    def test_unknown_binding_is_silent_and_axis_times_out_to_next_step(self):
        self.key.return_value=None
        self.start('execute, switch(2)')
        for t in (10.5,10.6,10.7):
            self.tick(t,self.frame)
        self.assertNotIn('F',self.keys())
        for i in range(30):
            self.tick(10.8+i*.1,self.empty)
        self.assertNotIn('F',self.keys())
        self.assertIn('trial_2',self.keys())

    def test_defense_preempts_and_requires_a_fresh_pair_afterwards(self):
        self.start('')
        result=self.tick(10.5,self.frame,move='guard',
                         cfg_extra={'auto_execute':True})
        self.assertFalse(result)
        self.assertFalse(self.send.called)
        self.tick(10.6,self.frame,cfg_extra={'auto_execute':True})
        self.assertFalse(self.send.called)
        self.tick(10.7,self.frame,cfg_extra={'auto_execute':True})
        self.assertEqual(self.keys(),['F'])

    def test_pending_dodge_and_unsafe_modes_never_fire(self):
        self.start('')
        pending=SimpleNamespace(in_combat=True,pending=(1.,(2,2)),prompt='',details={})
        result=self.tick(10.5,self.frame,guard=pending,
                         cfg_extra={'auto_execute':True})
        self.assertTrue(result)
        self.assertFalse(self.send.called)
        for extra,guard in (({'hotel':True,'auto_execute':True},self.guard),
                            ({'managed_task':True,'auto_execute':True},self.guard),
                            ({'daily_nav':True,'auto_execute':True},self.guard),
                            ({'auto_combat':False,'auto_execute':True},self.guard),
                            ({'auto_execute':True},
                             SimpleNamespace(in_combat=False,pending=False,prompt='',details={}))):
            for t in (10.6,10.7,10.8):
                self.tick(t,self.frame,cfg_extra=extra,guard=guard)
        self.assertFalse(self.send.called)

    def test_global_option_with_unknown_binding_stays_silent(self):
        self.key.return_value=None
        self.start('')
        for t in (10.5,10.6,10.7):
            self.tick(t,self.frame,cfg_extra={'auto_execute':True})
        self.assertFalse(self.send.called)


if __name__=='__main__':
    unittest.main()
