"""The combo axis must always make progress.

A real fight exposed two ways it could stall: a plain key step whose icon read
dark sat there forever, so the switch behind it never ran, and a switch
animation washes the icons out, which made an "if lit" branch skip itself.
Both looked like "this role never switches and never casts".
"""
import unittest
from unittest.mock import Mock,patch
from contextlib import ExitStack
import threading
import time

import numpy as np
import win32con as wc

from actions import (background_input,perform,InputAttempt,ComboHolds,
                     COMBO_KEYS,DEFAULTS,SCANS,VIRTUAL)
from combo_engine import compile_combo,describe,SCRIPT_KEYS,SLOT_NAMES
from combat_resources import SLOT_NAMES as READERS
from replay import Journal
from role_policy import Policies
from rotation_driver import Director
from vision import Seen

from combo_axis import ComboAxis, KEY_WAIT, SWITCH_SETTLE

ROSTER = ('1505', '1509', '1502', '1501')


def axis_for(rid, script):
    axis = ComboAxis(ROSTER, {rid: script})
    assert not axis.errors, axis.errors
    return axis


def settle(axis, slot, now, e=True, q=True):
    """Two frames are needed before the slot is adopted and the script runs."""
    axis.observe(now, slot, e, q)
    return axis.observe(now + .1, slot, e, q)


class KeyStepTests(unittest.TestCase):
    def test_dark_key_does_not_stall_the_switch_behind_it(self):
        # 库拉蒂's real script: E sits in front of the switch to slot 2.
        axis = axis_for('1502', 'E, switch(2)')
        settle(axis, 3, 0., False, False)
        now, seen = .1, []
        for tick in range(40):
            now += .1
            key = axis.observe(now, 3, False, False)
            if key and key != 'idle':
                seen.append(key)
                break
        self.assertEqual(seen, ['2'], 'the switch must still happen when E never lights')
        self.assertLessEqual(now, SWITCH_SETTLE + KEY_WAIT + .5, 'the wait must be bounded')

    def test_a_key_that_lights_in_time_is_pressed(self):
        axis = axis_for('1502', 'E, switch(2)')
        settle(axis, 3, 0., True, False)
        self.assertEqual(axis.observe(.2, 3, True, False), 'E')

    def test_plain_skill_advances_only_after_dispatch_in_entry_and_nested_branch(self):
        for key in ('E','Q'):
            with self.subTest(key=key):
                axis=ComboAxis(ROSTER,{'1502':f'if_({key}, {key}, switch(2)), switch(1)'},entry=key)
                settle(axis,3,0.)
                self.assertEqual(axis.observe(.2,3,True,True),key)
                axis.rejected()
                self.assertFalse(axis.entry_done)
                self.assertEqual(axis.observe(.3,3,True,True),key)
                axis.sent(.3,key)
                self.assertTrue(axis.entry_done)
                self.assertEqual(axis.observe(.9,3,True,True),'idle')
                # The same skill may not repeat during the same visit.
                self.assertEqual(axis.observe(1.,3,True,True),'2')
                axis=axis_for('1502',f'if_({key}, {key}, switch(2)), switch(1)')
                settle(axis,3,0.)
                self.assertEqual(axis.observe(.2,3,True,True),'idle')
                self.assertEqual(axis.observe(.3,3,True,True),key)
                axis.rejected()
                self.assertEqual(axis.observe(.4,3,True,True),key)
                axis.sent(.4,key)
                self.assertEqual(axis.observe(.5,3,True,True),'2')


class SwitchAnimationTests(unittest.TestCase):
    SCRIPT = 'if_(Q, Q, switch(2)), switch(4)'

    def test_a_wash_out_right_after_a_switch_does_not_skip_the_branch(self):
        # On arrival the icons read dark, which is the animation, not a "no".
        axis = axis_for('1502', self.SCRIPT)
        settle(axis, 1, 0., True, True)
        # Land on slot 3; Q reads dark through the settle window, then returns.
        axis.observe(.2, 3, False, False)
        axis.observe(.3, 3, False, False)
        self.assertEqual(axis.observe(.4, 3, False, False), 'idle',
                         'the wash-out must hold, not skip')
        lit = None
        for tick in range(8):
            now = .5 + tick * .1
            key = axis.observe(now, 3, False, True)
            if key and key != 'idle':
                lit = key
                break
        self.assertEqual(lit, 'Q', 'the branch must survive the wash-out')

    def test_dark_icons_after_the_window_are_a_real_no(self):
        axis = axis_for('1502', self.SCRIPT)
        settle(axis, 1, 0., True, True)
        axis.observe(.2, 3, False, False)
        axis.observe(.3, 3, False, False)
        seen, now = [], .3
        for tick in range(40):
            now += .1
            key = axis.observe(now, 3, False, False)
            if key and key != 'idle':
                seen.append(key)
                break
        # Q is genuinely dark, so the if_ branch is skipped and the step after
        # it runs. Skipping too early would have thrown the Q branch away.
        self.assertEqual(seen, ['4'], 'the fallthrough step runs once the window ends')
        self.assertGreater(now, SWITCH_SETTLE)


class ValidationTests(unittest.TestCase):
    def test_long_flat_and_conditional_scripts_validate_the_entire_tail(self):
        prefix='wait(.01),'*1024
        steps,error=compile_combo(prefix+'if_(full,'+prefix+'Q)')
        self.assertIsNone(error)
        self.assertEqual(len(steps),1025)
        self.assertEqual(len(steps[-1][2]),1025)
        self.assertEqual(steps[-1][2][-1][1],'Q')
        for suffix in ('unknown','E,,Q','wait(11)','keydown(ALT)','if_(slot(30,ammo),E)',
                       'if_(E,if_(E,if_(E,if_(E,Q))))','__import__("os")','x=1'):
            with self.subTest(suffix=suffix):
                steps,error=compile_combo(prefix+suffix,rid='1502')
                self.assertTrue(error)
                self.assertEqual(steps,[])

    def test_parser_exhaustion_rejects_the_whole_draft(self):
        # Simulate a malformed, deeply nested expression without relying on
        # the recursion limits of the Python version running the test.
        with patch('combo_engine.ast.parse',side_effect=MemoryError):
            steps,error=compile_combo('l_click,'*1024+'invalid_tail_after_a_complete_batch')
        self.assertEqual(steps,[])
        self.assertEqual(error,'出招表无法解析')

    def test_long_batches_preserve_arguments_role_checks_and_legacy_syntax(self):
        part='if_(full,walk(W,.1),if_(Q,wait(.1),Q)), switch(1,2)'
        unit,error=compile_combo(part)
        self.assertIsNone(error)
        text=', '.join([part]*400)
        steps,error=compile_combo(text)
        self.assertIsNone(error)
        self.assertEqual(steps,unit*400)
        steps.clear()
        self.assertEqual(compile_combo(text)[0],unit*400)
        script=text+',if_(slot(20,ammo),E)'
        self.assertIsNone(compile_combo(script,rid='1001')[1])
        self.assertTrue(compile_combo(script,rid='1502')[1])
        legacy=text+' # end of line\nwalk("A", 0.2)'
        self.assertEqual(compile_combo(legacy),(unit*400+compile_combo('walk(A,.2)')[0],None))

    def test_legacy_short_press_is_hidden_and_preserves_timing(self):
        self.assertNotIn('arc',{name for name,*_ in describe()})
        for script,key in (('arc','E'),('arc()','E'),('holdE(0.06)','E'),('jump','SPACE'),('dodge','SHIFT'),('dodge()','SHIFT')):
            with self.subTest(script=script):
                a=axis_for('1502',script+', switch(4)')
                settle(a,3,0.,False,False)
                press=a.observe(.2,3,False,False)
                self.assertEqual(press,'trial_down:'+key)
                a.sent(.2,press)
                self.assertEqual(a.observe(.24,3,False,False),'idle')
                self.assertEqual(a.observe(.27,3,False,False),'trial_up:'+key)
                self.assertEqual(a.observe(.3,3,False,False),'4')
        for bad in ('arc(1)','arc(seconds=1)','if_(arc,E)','until(empty,arc)',
                    'dodge(1)','dodge(seconds=1)','if_(dodge,E)','until(empty,dodge)'):
            self.assertTrue(compile_combo(bad)[1],bad)

    def test_key_and_meter_whitelists(self):
        self.assertEqual(set(COMBO_KEYS),set(SCRIPT_KEYS))
        self.assertEqual(set(SLOT_NAMES),set(READERS))
        for name in SCRIPT_KEYS:
            self.assertIsNone(compile_combo(f'keydown({name}), keyup({name})')[1])
        for bad in ('keydown(F8)','keyup(5)','keydown(ALT)','walk(Shift,2)','E(1,2)',
                    'attack(1,2)','holdE(.1,2)','if_(E,full)','until(E,Q,Q)',
                    'if_(spend(0),switch(1))','if_(slot(10,unknown),E)',
                    'wait('+('9'*350)+')','jump(1)','switch(True)','E\x00','__import__("os")'):
            self.assertTrue(compile_combo(bad)[1],bad)

    def test_named_slot_must_belong_to_current_role_even_when_nested(self):
        p=Policies(None)
        for rid,name in (('1509','ammo'),('1501','lance'),('1505','charge')):
            command=f'if_(Q, if_(slot(30,{name}), switch(2)))'
            self.assertIsNotNone(p.set_script(rid,command))
            self.assertIn(rid,ComboAxis(ROSTER,{rid:command}).errors)
            self.assertIsNotNone(p.set_script(rid,f'until(spend(1,5,{name}), E)'))
        for rid,name in (('1001','ammo'),('1001','charge'),('1509','lance'),('1502','gauge')):
            self.assertIsNone(p.set_script(rid,f'if_(slot(30,{name}), switch(2))'))

    def test_spend_uses_pre_cast_reading_including_unnamed_primary_and_forgets_on_switch(self):
        for condition in ('spend(2)','spend(2,15,gauge)'):
            a=axis_for('1502',f'E, if_({condition},switch(2)), attack')
            settle(a,3,0.)
            a.slot_meter=85
            a.slots={'gauge':85}
            self.assertEqual(a.observe(.2,3,True,True),'E')
            a.sent(.2,'E')
            a.slot_meter=20
            a.slots={'gauge':20}
            self.assertEqual(a.observe(.3,3,False,True),'idle')
            self.assertEqual(a.observe(.4,3,False,True),'2')
            settle(a,2,.5)
            self.assertIsNone(a.pre_cast)

    def test_until_spend_is_bounded_and_observes_drop(self):
        a=axis_for('1502','until(spend(1), E), switch(4)')
        settle(a,3,0.)
        a.slot_meter=70
        self.assertEqual(a.observe(.2,3,True,True),'E')
        a.sent(.2,'E')
        a.slot_meter=45
        self.assertEqual(a.observe(.3,3,False,True),'4')

    def test_manual_holds_never_arm_on_rejection_or_leak_across_script_boundary(self):
        for script,press,release in (('keydown(A)','trial_down:A','trial_up:A'),
                                     ('mousedown','trial_mdown','trial_mup')):
            a=axis_for('1502',script)
            settle(a,3,0.)
            self.assertEqual(a.observe(.2,3,True,True),press)
            a.rejected()
            self.assertFalse(a.held or a.pending_release)
            self.assertEqual(a.observe(.3,3,True,True),press)
            a.sent(.3,press)
            self.assertEqual(a.pending_release,(release,))
            self.assertFalse(a.held)

    def test_missing_meter_cannot_drive_until_loop(self):
        for condition in ('slot(30)','spend(2,15,gauge)','empty'):
            a=axis_for('1502',f'until({condition}, E), switch(4)')
            settle(a,3,0.)
            self.assertEqual(a.observe(.2,3,True,True),'idle')
            self.assertEqual(a.observe(.3,3,True,True),'4')

    def test_timed_holds_advance_only_on_delivery_in_nonfirst_slot(self):
        for script,start,end in (('walk(A,.2)','trial_down:A','trial_up:A'),
                                ('holdE(.2)','trial_down:E','trial_up:E'),
                                ('Q(.2)','trial_down:Q','trial_up:Q'),
                                ('r_click(.2)','trial_rdown','trial_rup'),
                                ('l_hold(.2)','trial_mdown','trial_mup')):
            a=axis_for('1502',script+', switch(4)')
            settle(a,3,0.)
            self.assertEqual(a.observe(.2,3,True,True),start)
            a.rejected()
            self.assertFalse(a.held)
            self.assertEqual(a.observe(.3,3,True,True),start)
            a.sent(.3,start)
            self.assertEqual(a.observe(.4,3,True,True),'idle')
            self.assertEqual(a.observe(.55,3,True,True),end)
            self.assertFalse(a.held)
            self.assertEqual(a.observe(.6,3,True,True),'4')


class BackgroundEdgeTests(unittest.TestCase):
    """No desktop access: all window, physical input and recipient probes are mocks."""
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.win=stack.enter_context(patch('actions.w'))
        self.win.GetClientRect.return_value=(0,0,1280,720)
        self.win.IsWindow.return_value=True
        self.win.IsIconic.return_value=False
        self.win.GetForegroundWindow.return_value=999
        self.owner=stack.enter_context(patch('actions.win32process.GetWindowThreadProcessId',return_value=(2,3)))
        stack.enter_context(patch('actions.is_game',return_value=True))
        stack.enter_context(patch('actions.down',return_value=False))
        stack.enter_context(patch('rotation_driver.down',return_value=False))
        self.send=stack.enter_context(patch('actions.send',side_effect=AssertionError('desktop input')))
        self.holds=ComboHolds()
        self.addCleanup(self.holds.release)
        self.cfg=dict(DEFAULTS,verified_battle=True,auto_combat=True,team_rotation={'roster':True},
                      combo_holds=self.holds,attempt=InputAttempt())
        self.shape=(720,1280,3)

    def dispatch(self,move,fn=background_input,**changes):
        return fn(42,move,Seen('test',move),dict(self.cfg,**changes),lambda:True,self.shape)

    def test_automatic_holds_reach_only_the_owned_key_for_the_expected_role(self):
        from team_workshop import automatic_rotation
        self.cfg.update(team_rotation=automatic_rotation(),combo_seconds=.55)
        for rid, move in (('1002', 'trial_down:E'), ('1013', 'trial_down:E'),
                          ('1013', 'trial_mdown'), ('1014', 'trial_mdown'), ('1509', 'trial_mdown')):
            with self.subTest(rid=rid):
                self.win.PostMessage.reset_mock()
                self.assertTrue(self.dispatch(move,automatic_hold_actor=rid))
                self.assertTrue(self.holds.release())
                self.assertTrue(self.holds.release())
                expected=[wc.WM_KEYDOWN,wc.WM_KEYUP] if move=='trial_down:E' else [
                    wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP]
                posted=[p.args[1] for p in self.win.PostMessage.call_args_list]
                self.assertEqual(posted,expected)
        self.send.assert_not_called()

    @patch('actions.duration',return_value=0.)  # taps use a frozen frame clock
    def test_auto_actor_holds_reach_the_window_and_lift_once_before_defense(self,_duration):
        from team_workshop import automatic_rotation
        from tests.test_character_rotation import battle_as
        from tests.test_rotation_feedback import FRAME

        cfg=dict(self.cfg,team_rotation=automatic_rotation(),guard=True,dodge=True)
        for rid,bars,move,down_msg,up_msg in (
                ('1002',{'charge':100},'guard',wc.WM_KEYDOWN,wc.WM_KEYUP),
                ('1509',{'lance':0,'heavy':0},'dodge',wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP)):
            with self.subTest(rid=rid), battle_as(rid,bars=bars,ready='E') as (s,d,_,_):
                self.win.PostMessage.reset_mock()
                try:
                    for tick in range(5,22):
                        now=s['clock']=tick/10
                        d.tick(FRAME,now,None,Mock(),background_input,42,cfg,lambda:True,self.shape)
                        if d.rotation.cycle.held:
                            break
                    self.assertTrue(d.rotation.cycle.held)
                    self.assertEqual(self.win.PostMessage.call_args.args[:2],(42,down_msg))
                    if rid=='1002':
                        self.assertEqual(self.win.PostMessage.call_args.args[2],VIRTUAL['trial_E'])
                    count=self.win.PostMessage.call_count
                    s['clock']=now+.02
                    # The outer loop owns the defensive command. It can take
                    # control only after the active automatic key has lifted.
                    self.assertFalse(d.control(FRAME,s['clock'],None,Mock(),background_input,
                                               42,cfg,lambda:True,self.shape,Mock(pending=False),move))
                    self.assertFalse(d.rotation.cycle.held)
                    self.assertEqual(self.win.PostMessage.call_args.args[:2],(42,up_msg))
                    from replay import redact_record
                    from combat_review import describe_record
                    events=[redact_record(e) for e in d.journal.snapshot()
                            if e['kind']=='rotation_release']
                    self.assertEqual(len(events),1)
                    self.assertEqual(events[0]['actor'],rid)
                    self.assertEqual(events[0]['held_ms'],20)
                    self.assertEqual(events[0]['reason'],'防御优先')
                    self.assertIn('20 ms',describe_record(events[0]))
                    self.assertNotIn('sent',events[0])
                finally:
                    d.reset()
                self.assertEqual(self.win.PostMessage.call_count,count+1)
        self.send.assert_not_called()

    def test_charged_actions_press_and_release_in_both_window_modes(self):
        from team_workshop import automatic_rotation
        from tests.test_character_rotation import battle_as
        from tests.test_rotation_feedback import FRAME
        from combat_review import event_details, filter_records
        import i18n

        self.addCleanup(i18n.set_language, i18n.get_language())
        self.win.GetCursorInfo.return_value=(0,None,(0,0))
        for handler in (perform,background_input):
            bg=handler is background_input
            self.win.GetForegroundWindow.return_value=999 if bg else 42
            cfg=dict(self.cfg,team_rotation=automatic_rotation(),assume_combat=True,
                     background=bg,combat_background=bg,holding_attack=False)
            for rid,bars in (('1013',{}),('1001',{'charge':100}),('1509',{'lance':0,'heavy':0})):
                self.win.PostMessage.reset_mock()
                with self.subTest(rid=rid,bg=bg), battle_as(rid,bars=bars,ready='E') as (s,d,j,_), \
                        patch('rotation_driver.joint_delivery',return_value=100), \
                        patch('actions.threading.Thread'):
                    start=None
                    try:
                        for i in range(5,41):
                            now=s['clock']=i/10
                            if rid=='1509' and i in (13,22,28):
                                s['meters'][rid,'lance']={13:33,22:67,28:100}[i]
                            if rid=='1509' and i==31:
                                s['meters'][rid,'heavy']=100
                            d.tick(FRAME,now,None,Mock(),handler,42,cfg,lambda:True,FRAME.shape)
                            if start is None and d.rotation.cycle.held:
                                start=now
                            if start is not None and not d.rotation.cycle.held:
                                break
                        self.assertIsNotNone(start)
                        self.assertFalse(d.rotation.cycle.held)
                        if rid=='1509':
                            self.assertEqual(i,32)
                        rows=[e for e in j.snapshot() if e['kind']=='rotation_release']
                        self.assertEqual(len(rows),1)
                        row=rows[0]
                        self.assertEqual(row['held_ms'],round((now-start)*1000))
                        for lang in ('zh_CN','en_US'):
                            i18n.set_language(lang)
                            detail=event_details(row,rows)
                            self.assertIn(str(row['held_ms'])+' ms',detail)
                            if lang=='en_US':
                                self.assertNotRegex(detail,'[一-龥]')
                            else:
                                self.assertEqual(filter_records(rows,text='长按记录'),rows)
                    finally:
                        d.reset()
                    msgs=[p.args[1] for p in self.win.PostMessage.call_args_list]
                    expected=([wc.WM_KEYDOWN,wc.WM_KEYUP] if rid=='1001'
                              else [wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
                    if bg and rid!='1001':
                        expected=[wc.WM_ACTIVATEAPP,*expected,wc.WM_ACTIVATEAPP]
                    self.assertEqual(msgs,expected)
        self.send.assert_not_called()

    def test_loading_requires_recent_holder_and_lifts_the_same_press_once(self):
        from team_workshop import automatic_rotation
        self.cfg.update(team_rotation=automatic_rotation(),combo_seconds=4.80,
                        automatic_hold_actor='1509',automatic_loading=True)
        attempt=self.cfg['attempt']
        with patch('actions.time.monotonic',return_value=3.) as clock, \
                patch('actions.threading.Thread') as watch:
            for changes in ({'automatic_hold_actor':'1013'}, {'automatic_loading':False},
                            {'automatic_loading':1}, {'combo_seconds':4.81}, {'combo_seconds':float('nan')}):
                self.assertFalse(self.dispatch('trial_mdown',**changes))
            self.assertFalse(self.dispatch('trial_mdown'))
            for stamp in (2.54,3.1):
                attempt.holder_at=stamp
                self.assertFalse(self.dispatch('trial_mdown'))
            attempt.holder_at=2.99
            for key in ('trial_down:E','trial_down:Q','trial_rdown'):
                self.assertFalse(self.dispatch(key))
            self.win.PostMessage.assert_not_called()
            attempt.refused_by=''
            self.assertTrue(self.dispatch('trial_mdown'))
            self.assertEqual(attempt.pressed_at,3.)
            # Run the captured watchdog once without sleeping or using a
            # real thread. The next sample is stale, long before 4.8 s.
            clock.return_value=3.47
            watch.call_args.kwargs['target']()
            self.assertEqual(attempt.released_at,3.47)
            self.assertTrue(self.holds.release())
            self.assertEqual([p.args[1] for p in self.win.PostMessage.call_args_list],
                             [wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
            self.send.assert_not_called()

    def test_automatic_hold_cannot_authorize_a_script_or_a_task(self):
        from team_workshop import automatic_rotation, preset
        self.cfg.update(team_rotation=automatic_rotation(),combo_seconds=.52,
                        automatic_hold_actor='1001')
        for move in ('trial_mdown','trial_rdown','trial_down:Q','trial_down:W'):
            self.assertFalse(self.dispatch(move))
        for kw in (dict(combo_seconds=.71),dict(combo_seconds=True),dict(combo_seconds=float('nan')),
                   dict(team_rotation=preset('cinderella')),dict(verified_battle=False),
                   dict(automatic_hold_actor=None),dict(automatic_hold_actor='1003'),
                   dict(hotel=True),dict(daily_nav=True),dict(managed_task=True)):
            with self.subTest(kw=kw):
                self.assertFalse(self.dispatch('trial_down:E',**kw))
        self.win.PostMessage.assert_not_called()
        self.send.assert_not_called()

    def test_rebound_key_released_only_once_and_only_by_owner(self):
        with patch.dict(VIRTUAL,walk=ord('I')),patch.dict(SCANS,walk=23):
            self.assertTrue(self.dispatch('trial_down:W'))
        self.assertTrue(self.cfg['attempt'].pressed)
        self.assertFalse(self.dispatch('trial_down:W'))
        self.assertTrue(self.dispatch('trial_up:D'))
        self.assertTrue(self.dispatch('trial_up:W'))
        self.holds.release()
        calls=[p.args[:3] for p in self.win.PostMessage.call_args_list]
        self.assertEqual(calls,[(42,wc.WM_KEYDOWN,ord('I')),(42,wc.WM_KEYUP,ord('I'))])
        self.send.assert_not_called()

    def test_dodge_taps_rebound_key_and_releases_the_same_binding(self):
        with patch.dict(VIRTUAL,dodge=ord('X')),patch.dict(SCANS,dodge=45):
            self.assertTrue(self.dispatch('trial_down:SHIFT'))
        self.assertTrue(self.dispatch('trial_up:SHIFT'))
        self.holds.release()
        calls=[p.args[:3] for p in self.win.PostMessage.call_args_list]
        self.assertEqual(calls,[(42,wc.WM_KEYDOWN,ord('X')),(42,wc.WM_KEYUP,ord('X'))])
        self.send.assert_not_called()

    def test_guarded_inputs_never_reach_daily_hotel_or_unverified_target(self):
        for cfg in (dict(hotel=True),dict(background=False),dict(combat_background=False),
                    dict(managed_task=True),dict(verified_battle=False),dict(daily_nav=True),
                    dict(team_rotation={'roster':False}),dict(auto_combat=False)):
            self.assertFalse(self.dispatch('trial_down:W',**cfg))
        for bad in ('trial_down:F8','trial_down:X','trial_mdown:X','trial_down','trial_down:'):
            self.assertFalse(self.dispatch(bad))
        self.assertFalse(self.dispatch('trial_down:W',fn=perform))
        self.win.PostMessage.assert_not_called()

    def test_focus_change_releases_without_a_new_frame(self):
        lifted=threading.Event()
        self.win.PostMessage.side_effect=lambda h,msg,*_:lifted.set() if msg==wc.WM_LBUTTONUP else None
        self.assertTrue(self.dispatch('trial_mdown'))
        self.win.GetForegroundWindow.return_value=42
        self.assertTrue(lifted.wait(.6))
        self.assertEqual(self.win.PostMessage.call_count,2)
        self.assertEqual(self.win.PostMessage.call_args_list[0].args[2],wc.MK_LBUTTON)

    def test_short_timer_releases_even_when_capture_freezes(self):
        lifted=threading.Event()
        self.win.PostMessage.side_effect=lambda h,msg,*_:lifted.set() if msg==wc.WM_RBUTTONUP else None
        self.assertTrue(self.dispatch('trial_rdown',combo_seconds=.05))
        self.assertTrue(lifted.wait(.6))
        self.holds.release()
        self.assertEqual(self.win.PostMessage.call_count,2)

    def test_reused_window_number_never_receives_release(self):
        self.assertTrue(self.dispatch('trial_down:W'))
        self.owner.return_value=(2,4)
        self.holds.release()
        self.assertEqual(self.win.PostMessage.call_count,1)

    def test_director_needs_two_identical_four_person_rosters_and_releases_for_defense(self):
        p=Policies(None)
        self.assertIsNone(p.set_script('1502','walk(A,2),switch(1)'))
        cfg=dict(self.cfg,team_rotation=p.plan())
        d=Director(cfg['team_rotation'],Journal(),Mock())
        self.addCleanup(d.reset)
        img=np.zeros(self.shape,np.uint8)
        with patch('rotation_driver.read_team',side_effect=[ROSTER[:3],ROSTER,ROSTER,ROSTER]), \
             patch('rotation_driver.active_slot',return_value=3), \
             patch('rotation_driver.lit_skill',return_value=True):
            self.assertFalse(d.match(img,0.))
            self.assertFalse(d.match(img,.7))
            self.assertTrue(d.match(img,1.))
            now=time.monotonic()
            d.last_seen=now
            d.check_at=now+3
            attack=Mock()
            for _ in range(3):
                d.tick(img,time.monotonic(),None,attack,background_input,42,cfg,lambda:True,self.shape)
            self.assertEqual(self.win.PostMessage.call_count,1)
            self.assertEqual(self.win.PostMessage.call_args.args[1],wc.WM_KEYDOWN)
            d.interrupt(time.monotonic(),defense='guard')
            self.assertEqual(self.win.PostMessage.call_args.args[1],wc.WM_KEYUP)
            self.assertFalse(d.rotation.held)
            d.reset()
            self.assertEqual(self.win.PostMessage.call_count,2)


if __name__ == '__main__':
    unittest.main()
