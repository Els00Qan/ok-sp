"""Offline combat inputs only. No live window, SendInput or mouse hooks."""
from contextlib import contextmanager
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import win32con as wc

import actions
from simple_combat import T, combat_menu_visible
from vision import Seen

_packet_builder=actions.send


class InputFixture(unittest.TestCase):
    h=20
    other=21
    shape=(720,1280)
    owner=(4,5)

    def setUp(self):
        self.now=10.
        self.manual=set()
        self.physical=set()
        self.messages=[]
        self.live=True
        self.guarded=False
        self.before=Mock(return_value=False)
        self.attack=actions.BasicAttack()
        self.cfg=dict(actions.DEFAULTS,auto_combat=True,mouse_guard=True,attack_recheck=self.before)
        self.win=self.enterContext(patch.object(actions,'w'))
        self.win.IsWindow.return_value=True
        self.win.IsIconic.return_value=False
        self.win.GetClientRect.return_value=(0,0,1280,720)
        self.win.GetCursorInfo.return_value=(0,0,(0,0))
        self.win.PostMessage.side_effect=lambda *msg:self.messages.append(msg)
        self.mode('background')
        self.enterContext(patch.object(actions,'is_game',return_value=True))
        self.enterContext(patch.object(actions.win32process,'GetWindowThreadProcessId',
                          side_effect=lambda h:self.owner if h==self.h else (6,7)))
        self.enterContext(patch.object(actions,'down',side_effect=lambda k:k in self.manual|self.physical))
        self.enterContext(patch.object(actions,'time',SimpleNamespace(monotonic=lambda:self.now,sleep=self.advance)))
        self.enterContext(patch.object(actions,'u',SendInput=Mock(side_effect=AssertionError('real input'))))
        self.enterContext(patch.object(actions,'mouse_gesture',self.gesture))
        self.send=self.enterContext(patch.object(actions,'send',side_effect=self.inject))
        self.addCleanup(self.attack.end_battle)

    @contextmanager
    def gesture(self,h,enabled,*,foreground=False):
        self.assertFalse(self.guarded)
        self.guarded=bool(enabled)
        try:yield lambda:self.guarded
        finally:self.guarded=False

    def slow_guard_rearm(self):
        calls=0
        @contextmanager
        def slow(*args,**kwargs):
            nonlocal calls
            calls+=1
            if calls==2:self.advance(.08)
            with self.gesture(*args,**kwargs) as guard:yield guard
        return patch.object(actions,'mouse_gesture',slow)

    def inject(self,key,up,**kwargs):
        vk={'attack':1,'lock_on':4,'guard':2}.get(key)
        if vk is None:vk=kwargs['binding'][1]
        self.messages.append((key,up,vk))
        if up:self.physical.discard(vk)
        else:self.physical.add(vk)

    def advance(self,seconds):
        self.now+=seconds

    def mode(self,mode):
        self.bg=mode=='background'
        self.win.GetForegroundWindow.return_value=self.other if self.bg else self.h
        self.win.WindowFromPoint.return_value=self.h if mode=='foreground' else self.other

    def allowed(self):
        return self.live

    def update(self,*,reaction=False,retry=False,**opts):
        return self.attack.update(self.h,self.bg,self.allowed,self.shape,dict(self.cfg,**opts),
                                  reaction=reaction,retry=retry)

    def start(self,mode='background'):
        self.mode(mode)
        self.assertFalse(self.update())
        self.assertTrue(self.update())

    def count(self,msg):
        return sum(m[1]==msg for m in self.messages)

    def dispatch(self,move,**opts):
        cfg=dict(self.cfg,team_rotation={'roster':True},verified_battle=True,attempt=self.attempt)
        cfg.update(opts)
        fn=actions.background_input if self.bg else actions.perform
        return fn(self.h,move,Seen('模拟输入',move),cfg,self.allowed,self.shape)


class AssistedAttack(InputFixture):
    def test_activation_and_hook_installation_share_the_original_frame_deadline(self):
        from combat import Guard
        from combat_dispatch import attack_options
        for mode in ('foreground','background','covered'):
            with self.subTest(mode=mode),self.slow_guard_rearm():
                self.attack.end_battle()
                self.mode(mode)
                self.messages.clear()
                self.assertFalse(self.update())
                stamp=self.now-(.02 if self.bg else .06)
                options=attack_options(self.cfg,Guard(),stamp,lambda:self.now,self.before)
                self.before.reset_mock()
                self.assertFalse(self.update(**options))
                self.before.assert_called_once_with()
                self.assertGreater(self.now-stamp,.16)
                self.assertNotIn(('attack',False,1),self.messages)
                self.assertEqual(self.count(wc.WM_LBUTTONDOWN),0)
                self.assertFalse(self.physical)

    def test_guard_preflight_during_lock_on_queues_new_prompt_once_and_resumes_after_clear(self):
        from combat import Guard,PriorityFrame
        from combat_dispatch import attack_options
        from tests.test_defense import hud
        from viewport import Viewport

        for mode in ('foreground','background','covered'):
            for move in ('guard','dodge'):
                with self.subTest(mode=mode,move=move):
                    self.attack.end_battle()
                    self.mode(mode)
                    self.messages.clear()
                    cfg=dict(actions.DEFAULTS,auto_combat=True,mouse_guard=True,prompts_only=True)
                    guard=Guard()
                    clock=lambda:self.now
                    pending=PriorityFrame(clock)
                    clear=hud()
                    prompt=hud(move,move)
                    layout=Viewport.detect(clear)
                    scope=(self.h,self.owner,self.bg)
                    camera=Mock()
                    camera.grab.return_value=prompt
                    def check():
                        self.assertFalse(self.guarded)
                        return pending.check(camera,self.h,scope,layout,guard,cfg)
                    def tick(img,reacting=False):
                        action=guard.observe(img,self.now,prompts_only=True,background=self.bg)[2]
                        self.assertEqual(action,move if reacting else '')
                        options=attack_options(cfg,guard,self.now,clock,check,reacting=reacting)
                        return self.attack.update(self.h,self.bg,self.allowed,layout,options,reaction=reacting)
                    # The first two HUDs have no prompt. Lock-on consumes 45 ms
                    # (+65 ms activation in the background), so preflight is due.
                    self.assertFalse(tick(clear))
                    self.advance(.03)
                    self.assertFalse(tick(clear))
                    camera.grab.assert_called_once_with(self.h)
                    self.assertFalse(self.attack.posted or self.attack.held)
                    self.assertFalse(guard.prompt)
                    frame,stamp,_=pending.take(scope)
                    self.assertIs(frame,prompt)
                    self.assertIsNone(pending.take(scope))
                    self.assertFalse(tick(frame,reacting=True))
                    self.attempt=actions.InputAttempt()
                    self.assertTrue(self.dispatch(move))
                    self.assertEqual(self.attempt.pressed_at,stamp)
                    guard.prompt_result(move,self.bg,True)
                    self.now=stamp+.13
                    self.assertFalse(tick(prompt))
                    self.assertEqual(guard.details['decision'],'latched')
                    self.assertNotIn(('attack',False,1),self.messages)
                    self.assertEqual(self.count(wc.WM_LBUTTONDOWN),0)
                    camera.grab.return_value=clear
                    self.advance(.05)
                    self.assertFalse(tick(clear))
                    self.advance(.05)
                    self.assertTrue(tick(clear))
                    self.assertEqual(self.count(wc.WM_LBUTTONDOWN)+self.messages.count(('attack',False,1)),1)
                    self.assertEqual(self.count(wc.WM_MBUTTONDOWN)+self.messages.count(('lock_on',False,4)),1)

    def test_entry_needs_two_recent_frames_from_same_client_and_route(self):
        for change in ('owner','size','focus','gap'):
            with self.subTest(change=change):
                self.attack.end_battle()
                self.mode('background')
                self.assertFalse(self.update())
                if change=='owner':self.owner=(4,8)
                if change=='size':
                    self.shape=(720,1281)
                    self.win.GetClientRect.return_value=(0,0,1281,720)
                if change=='focus':self.mode('foreground')
                if change=='gap':self.advance(.9)
                self.assertFalse(self.update())
                self.assertTrue(self.update())

    def test_wait_between_defenses_lifts_once_and_never_relocks_or_restarts_burst(self):
        for mode in ('foreground','covered','background'):
            with self.subTest(mode=mode):
                self.attack.end_battle()
                self.messages.clear()
                self.before.reset_mock()
                self.start(mode)
                self.assertFalse(self.update(wait_repeat=True,retry=True))
                self.assertFalse(self.update(reaction=True))
                self.advance(.2)
                self.assertFalse(self.update(wait_repeat=True))
                self.assertFalse(self.update(reaction=True))
                self.advance(.08)
                self.assertFalse(self.update())
                self.assertEqual(self.before.call_count,1)
                self.advance(.08)
                if mode=='foreground':self.assertFalse(self.update())
                self.assertTrue(self.update())
                self.advance(.5)
                self.assertTrue(self.update())
                self.assertEqual(self.before.call_count,2)
                self.attack.end_battle()
                self.attack.end_battle()
                if mode=='foreground':
                    self.assertEqual(self.messages,[('lock_on',False,4),('lock_on',True,4),
                                                   ('attack',False,1),('attack',True,1)] + [
                                                   ('attack',False,1),('attack',True,1)])
                else:
                    self.assertEqual(self.count(wc.WM_MBUTTONDOWN),1)
                    self.assertEqual(self.count(wc.WM_LBUTTONDOWN),2)
                    self.assertEqual(self.count(wc.WM_LBUTTONUP),2)
                    self.assertEqual(self.count(wc.WM_ACTIVATEAPP),2 if self.bg else 0)

    def test_defense_before_first_down_invalidates_partial_entry(self):
        self.assertFalse(self.update())
        self.assertFalse(self.update(reaction=True))
        self.advance(.2)
        self.assertFalse(self.update())
        self.assertFalse(self.messages)
        self.assertTrue(self.update())

    def test_foreground_manual_input_and_menu_require_fresh_entry(self):
        self.mode('foreground')
        with patch.dict(actions.VIRTUAL,walk=ord('I')):
            for k in (1,2,4,9,16,27,ord('I'),ord('E'),ord('Q'),ord('3'),actions.hotkey_vk()):
                with self.subTest(key=k):
                    self.manual.add(k)
                    self.assertFalse(self.update())
                    self.assertFalse(self.update())
                    self.manual.clear()
                    self.assertFalse(self.update())
        self.assertTrue(self.update())
        self.manual.add(ord('E'))
        self.attack.watch()
        self.assertFalse(self.physical)
        self.manual.clear()
        self.assertFalse(self.update())
        self.assertTrue(self.update())
        self.win.GetCursorInfo.return_value=(1,0,(0,0))
        self.assertFalse(self.update())
        self.assertFalse(self.physical)
        self.assertEqual(self.messages.count(('attack',True,1)),2)

    def test_user_left_up_before_next_watch_tick_never_receives_an_extra_up(self):
        self.start('foreground')
        self.physical.remove(1)
        self.assertFalse(self.update())
        self.attack.release()
        self.assertNotIn(('attack',True,1),self.messages)
        self.assertFalse(self.update())
        self.assertTrue(self.update())

    def test_desktop_pointer_over_overlay_does_not_act_as_in_game_cursor(self):
        self.win.GetCursorInfo.return_value=(1,50,(20,30))
        self.start('covered')
        self.assertTrue(self.attack.posted_covered)
        self.send.assert_not_called()
        self.win.WindowFromPoint.return_value=self.h
        self.attack.watch()
        self.assertEqual(self.count(wc.WM_LBUTTONUP),1)
        self.assertFalse(self.update())
        self.send.assert_not_called()

    def test_recheck_runs_after_settle_outside_mouse_guard_and_can_veto(self):
        for mode in ('background','covered','foreground'):
            with self.subTest(mode=mode):
                self.attack.end_battle()
                self.mode(mode)
                self.messages.clear()
                def preflight():
                    self.assertFalse(self.guarded)
                    self.assertTrue(self.attack.locked)
                    return True
                self.before.side_effect=preflight
                self.assertFalse(self.update())
                self.assertFalse(self.update())
                self.assertEqual(self.count(wc.WM_LBUTTONDOWN),0)
                self.assertNotIn(('attack',False,1),self.messages)
                self.assertFalse(self.attack.posted or self.attack.held)
                self.assertEqual(self.count(wc.WM_ACTIVATEAPP),2 if self.bg else 0)

    def test_recheck_vetoes_resume_refresh_and_retry_without_duplicate_up(self):
        for trigger in ('resume','refresh','retry'):
            with self.subTest(trigger=trigger):
                self.attack.end_battle()
                self.messages.clear()
                self.before.return_value=False
                self.start()
                if trigger=='resume':self.assertFalse(self.update(reaction=True))
                self.advance(.4)
                self.before.return_value=True
                self.assertFalse(self.update(retry=trigger=='retry'))
                self.assertFalse(self.attack.posted)
                self.assertEqual(self.count(wc.WM_LBUTTONDOWN),1)
                self.assertEqual(self.count(wc.WM_LBUTTONUP),1)

    def test_stop_can_release_during_slow_recheck_and_old_frame_cannot_restart(self):
        self.start()
        self.advance(.4)
        released=threading.Event()
        def stop():
            self.attack.release()
            released.set()
        worker=threading.Thread(target=stop)
        def preflight():
            worker.start()
            self.assertTrue(released.wait(1.))
            return False
        self.before.side_effect=preflight
        self.assertFalse(self.update())
        worker.join(1.)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.count(wc.WM_LBUTTONDOWN),1)
        self.assertEqual(self.count(wc.WM_LBUTTONUP),1)

    def test_stop_during_activation_or_lock_on_never_reaches_left_down(self):
        for mode,delay in (('background',.065),('background',.045),('foreground',.045),('covered',.045)):
            with self.subTest(mode=mode,delay=delay):
                self.attack.end_battle()
                self.mode(mode)
                self.messages.clear()
                released=threading.Event()
                def stop():
                    self.attack.end_battle()
                    released.set()
                worker=threading.Thread(target=stop)
                def sleep(dt):
                    self.advance(dt)
                    if dt==delay:
                        worker.start()
                        self.assertTrue(released.wait(1.))
                actions.time.sleep=sleep
                self.assertFalse(self.update())
                self.assertFalse(self.update())
                worker.join(1.)
                self.assertFalse(worker.is_alive())
                self.assertFalse(self.physical or self.attack.locked)
                self.assertNotIn(('attack',False,1),self.messages)
                self.assertEqual(self.count(wc.WM_LBUTTONDOWN),0)
                self.assertEqual(self.count(wc.WM_MBUTTONDOWN),self.count(wc.WM_MBUTTONUP))
                self.assertEqual(self.count(wc.WM_ACTIVATEAPP),2 if self.bg else 0)

    def test_disabled_or_paused_during_recheck_prevents_down(self):
        for mode in ('background','foreground'):
            for change in (dict(auto_combat=False),dict(wait_repeat=True)):
                with self.subTest(mode=mode,change=change):
                    self.attack.end_battle()
                    self.mode(mode)
                    self.messages.clear()
                    cfg=dict(self.cfg)
                    cfg['attack_recheck']=lambda:cfg.update(change)
                    self.assertFalse(self.update())
                    self.assertFalse(self.attack.update(self.h,self.bg,self.allowed,self.shape,cfg))
                    self.assertFalse(self.count(wc.WM_LBUTTONDOWN))
                    self.assertNotIn(('attack',False,1),self.messages)

    def test_resume_rechecks_focus_owner_size_and_authorization_after_preflight(self):
        for reason in ('focus','owner','size','cancel'):
            with self.subTest(reason=reason):
                self.attack.end_battle()
                self.live=True
                self.win.GetClientRect.return_value=(0,0,1280,720)
                self.messages.clear()
                self.before.side_effect=None
                self.start()
                self.assertFalse(self.update(reaction=True))
                self.advance(.2)
                def change():
                    if reason=='focus':self.mode('foreground')
                    if reason=='owner':self.owner=(8,9)
                    if reason=='size':self.win.GetClientRect.return_value=(0,0,1281,720)
                    if reason=='cancel':self.live=False
                    return False
                self.before.side_effect=change
                self.assertFalse(self.update())
                self.assertFalse(self.attack.posted)
                self.assertEqual(self.count(wc.WM_LBUTTONDOWN),1)
                self.assertEqual(self.count(wc.WM_LBUTTONUP),1)

    def test_failed_up_stays_owned_until_watchdog_and_blocks_new_down(self):
        self.start()
        def reject(*msg):
            if msg[1]==wc.WM_LBUTTONUP:raise OSError('busy')
            self.messages.append(msg)
        self.win.PostMessage.side_effect=reject
        with self.assertLogs('coffee_bot',level='ERROR'):
            self.assertFalse(self.attack.release())
        self.assertFalse(self.update())
        self.assertIsNotNone(self.attack.posted)
        self.win.PostMessage.side_effect=lambda *msg:self.messages.append(msg)
        self.attack.watch()
        self.assertFalse(self.attack.posted)
        self.assertFalse(self.update())
        self.assertEqual(self.count(wc.WM_LBUTTONDOWN),1)
        self.assertEqual(self.count(wc.WM_LBUTTONUP),1)
        self.assertEqual(self.count(wc.WM_ACTIVATEAPP),2)

    def test_failed_deactivation_retries_only_notification(self):
        self.start()
        def reject(*msg):
            if msg[1]==wc.WM_ACTIVATEAPP:raise OSError('busy')
            self.messages.append(msg)
        self.win.PostMessage.side_effect=reject
        with self.assertLogs('coffee_bot',level='ERROR'):
            self.assertFalse(self.attack.release())
        self.win.PostMessage.side_effect=lambda *msg:self.messages.append(msg)
        self.attack.watch()
        self.assertEqual(self.count(wc.WM_LBUTTONUP),1)
        self.assertEqual(self.count(wc.WM_ACTIVATEAPP),2)

    def test_watchdog_resume_does_not_start_another_burst_or_toggle_lock(self):
        self.start()
        self.advance(.4)
        self.attack.watch()
        self.assertTrue(self.update())
        for _ in range(6):
            self.advance(.4)
            self.assertTrue(self.update())
        self.assertEqual(self.count(wc.WM_LBUTTONDOWN),2)
        self.assertEqual(self.count(wc.WM_MBUTTONDOWN),1)
        self.attack.end_battle()
        self.start()
        self.advance(.4)
        self.assertTrue(self.update())
        self.assertEqual(self.count(wc.WM_LBUTTONDOWN),4)
        self.assertEqual(self.count(wc.WM_MBUTTONDOWN),2)

    def test_failed_middle_up_does_not_arm_left_and_finally_balances_notification(self):
        def reject(*msg):
            if msg[1]==wc.WM_MBUTTONUP:raise OSError('busy')
            self.messages.append(msg)
        self.win.PostMessage.side_effect=reject
        self.assertFalse(self.update())
        with self.assertLogs('coffee_bot',level='ERROR'),self.assertRaises(OSError):
            self.update()
        self.win.PostMessage.side_effect=lambda *msg:self.messages.append(msg)
        self.attack.watch()
        self.assertEqual([m[1] for m in self.messages],
                         [wc.WM_ACTIVATEAPP,wc.WM_MBUTTONDOWN,wc.WM_MBUTTONUP,wc.WM_ACTIVATEAPP])

    def test_paused_hold_on_resize_cannot_become_a_watchdog_resume(self):
        self.start()
        self.assertFalse(self.update(reaction=True))
        self.advance(.4)
        self.attack.watch()
        self.assertIsNone(self.attack.resume_target)
        self.assertFalse(self.update())
        self.assertTrue(self.update())
        self.win.GetClientRect.return_value=(0,0,1281,720)
        self.attack.watch()
        self.assertFalse(self.attack.posted)
        self.assertEqual(self.count(wc.WM_LBUTTONUP),2)

    def test_exception_in_preflight_releases_old_button_and_propagates(self):
        self.start()
        self.advance(.4)
        self.before.side_effect=RuntimeError('lost frame')
        with self.assertRaisesRegex(RuntimeError,'lost frame'):self.update()
        self.assertIsNone(self.attack.posted)
        self.assertEqual(self.count(wc.WM_LBUTTONUP),1)

    def test_only_paired_menu_controls_block_animation_hold(self):
        for a,b in ((('menu',238,229),('gear',1039,244)),(('config',50,43),('close',1230,42))):
            img=np.zeros((720,1280,3),np.uint8)
            for name,x,y in (a,b):
                self.assertFalse(combat_menu_visible(img))
                h,w=T[name].shape
                img[y-h//2:y-h//2+h,x-w//2:x-w//2+w]=T[name][...,None]
            self.assertTrue(combat_menu_visible(img))


class TimedInputs(InputFixture):
    def test_original_attempt_positions_stay_compatible(self):
        check=Mock(return_value=True)
        attempt=actions.InputAttempt(True,False,'busy',True,False,True,12.,check)
        self.assertEqual((attempt.switched,attempt.pressed,attempt.cursor_busy,attempt.cursor_moved,
                          attempt.cursor_restored,attempt.cursor_wait_timeout,attempt.move_ms,
                          attempt.before_press),(True,False,'busy',True,False,True,12.,check))
        self.assertIsNone(attempt.pressed_at)
        self.assertEqual(attempt.refused_by,'')
        self.assertIsNone(attempt.on_time)

    def setUp(self):
        super().setUp()
        self.attempt=actions.InputAttempt()
        self.holds=actions.ComboHolds()
        # Deterministic tests drive old and new watchdog generations by hand.
        self.threads=Mock()
        def timer():
            done=threading.Event()
            def wait(delay):
                self.advance(delay)
                return done.is_set()
            return SimpleNamespace(wait=wait,set=done.set)
        self.enterContext(patch.object(actions,'threading',SimpleNamespace(
            Thread=self.threads,Event=timer,RLock=threading.RLock)))
        self.addCleanup(self.holds.release)
        self.cfg.update(combo_holds=self.holds)

    def test_key_up_uses_old_binding_and_owner_despite_revoked_authorization(self):
        for mode in ('foreground','background'):
            with self.subTest(mode=mode):
                self.mode(mode)
                self.messages.clear()
                self.live=True
                with patch.dict(actions.VIRTUAL,walk=ord('I')),patch.dict(actions.SCANS,walk=23):
                    self.assertTrue(self.dispatch('trial_down:W'))
                self.live=False
                self.assertTrue(self.dispatch('trial_up:W',background=False,auto_combat=False,
                                              team_rotation=None,verified_battle=False))
                self.assertTrue(self.dispatch('trial_up:W'))
                self.assertEqual([m[1:3] for m in self.messages],
                                 [(wc.WM_KEYDOWN,ord('I')),(wc.WM_KEYUP,ord('I'))])
                self.send.assert_not_called()

    def test_rejected_or_exceptional_second_press_releases_other_owned_edges(self):
        for fault in ('busy','permission','exception'):
            with self.subTest(fault=fault):
                self.messages.clear()
                self.manual.clear()
                self.attempt.before_press=None
                self.assertTrue(self.dispatch('trial_mdown'))
                if fault=='busy':
                    self.manual.add(ord('E'))
                    self.assertFalse(self.dispatch('trial_down:E'))
                elif fault=='permission':
                    self.assertFalse(self.dispatch('trial_down:E',verified_battle=False))
                else:
                    self.attempt.before_press=Mock(side_effect=RuntimeError('lost'))
                    with self.assertRaises(RuntimeError):self.dispatch('trial_down:E')
                self.assertEqual([m[1] for m in self.messages],[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def test_failed_release_retries_only_failed_key_and_stale_watchdog_cannot_lift_new_key(self):
        self.assertTrue(self.dispatch('trial_down:W'))
        old_watch=self.threads.call_args.kwargs['target']
        self.assertTrue(self.dispatch('trial_down:E'))
        self.win.PostMessage.side_effect=OSError('busy')
        with self.assertLogs('coffee_bot',level='ERROR'):
            self.assertFalse(self.dispatch('trial_up:W'))
        self.win.PostMessage.side_effect=lambda *msg:self.messages.append(msg)
        self.assertTrue(self.holds.retry_release())
        self.assertEqual(self.count(wc.WM_KEYUP),1)
        self.assertTrue(self.dispatch('trial_down:W'))
        old_watch()
        self.assertEqual(self.count(wc.WM_KEYUP),1)
        self.holds.release()
        self.assertEqual([m[2] for m in self.messages if m[1]==wc.WM_KEYUP],list(map(ord,'WEW')))

    def test_lookup_failure_retains_original_release_but_replacement_never_receives_it(self):
        self.assertTrue(self.dispatch('trial_rdown'))
        with (patch.object(actions.win32process,'GetWindowThreadProcessId',side_effect=OSError('unknown')),
              self.assertLogs('coffee_bot',level='ERROR')):
            self.assertFalse(self.holds.release())
            self.assertFalse(self.holds.retry_release())
        self.owner=(9,10)
        self.assertTrue(self.holds.retry_release())
        self.assertEqual(self.count(wc.WM_RBUTTONUP),0)

    def test_manual_movement_interrupts_foreground_posted_skill_even_without_new_frame(self):
        self.mode('foreground')
        self.assertTrue(self.dispatch('trial_down:E',combo_seconds=.5))
        watch=self.threads.call_args.kwargs['target']
        self.manual.add(actions.VIRTUAL['left'])
        watch()
        self.assertAlmostEqual(self.now-self.attempt.pressed_at,.04)
        self.assertEqual([m[1:3] for m in self.messages],[(wc.WM_KEYDOWN,69),(wc.WM_KEYUP,69)])

    def test_background_typing_cannot_release_a_held_key_early(self):
        self.assertTrue(self.dispatch('trial_down:E',combo_seconds=.5))
        self.manual.update((69,ord('W')))
        self.threads.call_args.kwargs['target']()
        self.assertAlmostEqual(self.now-self.attempt.pressed_at,.5)
        self.assertFalse(self.dispatch('trial_down:E'))
        self.assertEqual([m[1:3] for m in self.messages],[(wc.WM_KEYDOWN,69),(wc.WM_KEYUP,69)])

    def test_foreground_charge_and_skill_refuse_manual_input_without_any_release(self):
        self.mode('foreground')
        for move in ('trial_E','trial_Q','trial_holdE','trial_2','attack'):
            with self.subTest(move=move):
                self.manual={actions.VIRTUAL.get(move,1)}
                self.assertFalse(self.dispatch(move))
                self.assertFalse(self.attempt.pressed)
                self.assertIsNone(self.attempt.pressed_at)
                self.assertFalse(self.messages)

    def test_foreground_dodge_uses_same_scan_after_mid_press_rebinding(self):
        self.mode('foreground')
        with patch.dict(actions.VIRTUAL),patch.dict(actions.SCANS):
            def change(seconds):
                self.advance(seconds)
                actions.VIRTUAL['dodge']=38
                actions.SCANS['dodge']=72
            actions.time.sleep=change
            self.assertTrue(self.dispatch('dodge'))
        self.assertEqual([c.kwargs['binding'] for c in self.send.call_args_list],[(42,16),(42,16)])
        self.assertFalse(self.physical)

    def test_extended_movement_key_up_keeps_original_scan_after_manual_interruption(self):
        self.mode('foreground')
        # Exercise the actual packet builder with a fail-closed fake user32.
        sent=actions.u.SendInput
        sent.side_effect=None
        sent.return_value=1
        with (patch.dict(actions.VIRTUAL,left=wc.VK_LEFT),patch.dict(actions.SCANS,left=75),
              patch.object(actions,'send',_packet_builder)):
            def changed(dt):
                self.advance(dt)
                actions.VIRTUAL['left']=ord('A')
                actions.SCANS['left']=30
                self.manual.add(ord('Q'))
            actions.time.sleep=changed
            self.assertFalse(self.dispatch('left'))
        self.assertEqual(self.attempt.refused_by,'manual_input')
        packets=[call.args[1]._obj.event.key for call in sent.call_args_list]
        self.assertEqual([(k.scan,k.flags) for k in packets],[(75,9),(75,11)])

    def test_cancel_at_final_edge_reports_pressed_time_but_never_complete(self):
        for mode in ('background','foreground'):
            for move in ('trial_E','trial_Q','trial_holdE','attack','guard','dodge'):
                with self.subTest(mode=mode,move=move):
                    self.messages.clear()
                    self.mode(mode)
                    self.live=True
                    self.attempt=actions.InputAttempt()
                    def stop(seconds):
                        self.advance(1.)
                        self.live=False
                    actions.time.sleep=stop
                    first=self.now
                    self.assertFalse(self.dispatch(move,quest=True,quest_fight=True))
                    self.assertTrue(self.attempt.pressed)
                    self.assertEqual(self.attempt.pressed_at,first)
                    self.assertEqual(self.attempt.refused_by,'not_allowed')
                    self.assertEqual(len(self.messages),2)
                    self.assertFalse(self.physical)

    def test_defense_rejections_identify_first_failed_check_without_a_down(self):
        for mode in ('background','foreground'):
            for reason in ('disabled','hotkey','minimized','focus_changed','size_changed',
                           'target_changed','before_press','invalid_target','not_allowed'):
                with self.subTest(mode=mode,reason=reason):
                    self.mode(mode)
                    self.live=reason!='not_allowed'
                    self.manual={actions.hotkey_vk()} if reason=='hotkey' else set()
                    self.win.IsIconic.return_value=reason=='minimized'
                    self.win.GetClientRect.return_value=(0,0,1152 if reason=='size_changed' else 1280,720)
                    if reason=='focus_changed':
                        self.win.GetForegroundWindow.return_value=self.h if self.bg else self.other
                    actions.is_game.return_value=reason!='invalid_target'
                    self.attempt=actions.InputAttempt()
                    def check():
                        if reason=='target_changed':self.owner=(self.owner[0],self.owner[1]+1)
                        return reason!='before_press'
                    self.attempt.before_press=check
                    self.assertFalse(self.dispatch('guard',guard=reason!='disabled'))
                    self.assertEqual(self.attempt.refused_by,reason)
                    self.assertFalse(self.messages)
                    self.assertFalse(self.attempt.pressed)

    def test_transient_release_failure_retries_up_only(self):
        self.mode('foreground')
        fail=True
        def blocked(key,up,**kwargs):
            nonlocal fail
            if up and fail:
                fail=False
                raise OSError('busy')
            self.inject(key,up,**kwargs)
        self.send.side_effect=blocked
        with self.assertLogs('coffee_bot',level='WARNING'):
            self.assertTrue(self.dispatch('trial_E'))
        self.assertEqual(self.messages,[('trial_E',False,69),('trial_E',True,69)])
        self.assertFalse(self.physical)

    def test_before_press_authorizes_only_one_down_and_is_never_called_for_up(self):
        for mode in ('background','foreground'):
            for move in ('trial_down:E','trial_down:W','trial_holdE','trial_mdown','trial_rdown',
                         'trial_E','trial_Q','trial_2','trial_6','F','attack','guard','dodge'):
                with self.subTest(mode=mode,move=move):
                    self.mode(mode)
                    self.messages.clear()
                    check=Mock(return_value=False)
                    self.attempt=actions.InputAttempt(before_press=check)
                    self.assertFalse(self.dispatch(move,quest=True,quest_fight=True))
                    check.assert_called_once_with()
                    self.assertFalse(self.attempt.pressed)
                    self.assertIsNone(self.attempt.pressed_at)
                    self.assertFalse(self.messages)
                    def allow():
                        self.assertFalse(self.guarded)
                        return True
                    check=Mock(side_effect=allow)
                    self.attempt=actions.InputAttempt(before_press=check)
                    self.assertTrue(self.dispatch(move,quest=True,quest_fight=True))
                    self.assertTrue(self.attempt.pressed)
                    if 'down' in move:
                        self.attempt.on_time=Mock(side_effect=AssertionError('deadline on up'))
                        self.assertTrue(self.dispatch(move.replace('down','up')))
                    check.assert_called_once_with()
                    self.assertEqual(len(self.messages),2)
                    self.assertFalse(self.physical)

    def test_rearming_mouse_guard_cannot_extend_an_attack_tap_deadline(self):
        from combat_dispatch import OffenseGate
        for mode in ('foreground','background'):
            with self.subTest(mode=mode),self.slow_guard_rearm():
                self.mode(mode)
                self.before.reset_mock()
                gate=OffenseGate(self.now-.1,lambda:self.now,self.before)
                self.attempt=actions.InputAttempt(before_press=gate.allowed,on_time=gate.on_time)
                self.assertFalse(self.dispatch('attack',quest=True,quest_fight=True))
                self.before.assert_called_once_with()
                self.assertEqual(self.attempt.refused_by,'stale_frame')
                self.assertIsNone(self.attempt.pressed_at)
                self.assertFalse(self.messages)

    def test_clock_only_veto_also_covers_keyboard_and_combo_downs(self):
        for mode in ('foreground','background'):
            for move in ('trial_down:W','trial_1','trial_holdE','trial_mdown','F'):
                with self.subTest(mode=mode,move=move):
                    self.mode(mode)
                    self.attempt=actions.InputAttempt(before_press=lambda:True,on_time=lambda:False)
                    self.assertFalse(self.dispatch(move))
                    self.assertEqual(self.attempt.refused_by,'stale_frame')
                    self.assertFalse(self.attempt.pressed or self.messages)

    def test_binding_change_inside_preflight_does_not_press_either_key(self):
        for mode in ('foreground','background'):
            for move in ('trial_down:SHIFT','dodge'):
                with self.subTest(mode=mode,move=move),patch.dict(actions.VIRTUAL),patch.dict(actions.SCANS):
                    self.mode(mode)
                    def rebind():
                        actions.VIRTUAL['dodge']=ord('X')
                        actions.SCANS['dodge']=45
                        return True
                    self.attempt=actions.InputAttempt(before_press=rebind)
                    self.assertFalse(self.dispatch(move))
                    self.assertFalse(self.messages)
                    self.assertEqual(self.attempt.refused_by,'binding_changed')

    def test_revoking_rotation_during_recheck_cannot_fall_back_to_a_quest_tap(self):
        for mode in ('foreground','background'):
            with self.subTest(mode=mode):
                self.mode(mode)
                cfg=dict(self.cfg,verified_battle=True,team_rotation={'roster':True},quest=True,quest_fight=True)
                def revoke():
                    cfg.pop('team_rotation')
                    return True
                cfg['attempt']=actions.InputAttempt(before_press=revoke)
                dispatch=actions.background_input if self.bg else actions.perform
                self.assertFalse(dispatch(self.h,'attack',Seen('模拟输入','attack'),cfg,self.allowed,self.shape))
                self.assertFalse(self.messages)
                self.assertEqual(cfg['attempt'].refused_by,'disabled')

    def test_background_skill_requires_combat_authorization(self):
        for move in ('trial_E','trial_holdE','trial_mdown','attack'):
            self.assertFalse(self.dispatch(move,combat_background=False,quest=True,quest_fight=True))
        self.assertFalse(self.messages)

    def test_timer_start_failure_cleans_up_and_keeps_receipt(self):
        self.threads.return_value.start.side_effect=RuntimeError('timer')
        with self.assertRaisesRegex(RuntimeError,'timer'):self.dispatch('trial_down:W')
        self.assertEqual(self.attempt.pressed_at,self.now)
        self.assertEqual([m[1] for m in self.messages],[wc.WM_KEYDOWN,wc.WM_KEYUP])


if __name__=='__main__':
    unittest.main()
