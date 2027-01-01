"""Offline QA82 regressions: rebinding key-up snapshots and uncertain setup presses."""
from contextlib import ExitStack
from dataclasses import dataclass
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import win32con as wc

import actions
from actions import DEFAULTS, InputAttempt
from vision import Seen
import worker as worker_module
from worker import Worker
import simple_combat
from simple_combat import Setup, Step, VERIFIED

_packet_builder=actions.send


class FakeTime:
    def __init__(self,on_sleep=None):
        self.now=10.
        self.on_sleep=on_sleep

    def monotonic(self):
        return self.now

    def perf_counter_ns(self):
        return int(self.now*1e9)

    def sleep(self,seconds):
        self.now+=seconds
        callback,self.on_sleep=self.on_sleep,None
        if callback is not None:
            callback()


class FakeLayout:
    def frame(self,img):
        return img


@dataclass(frozen=True)
class FakeStep:
    label:str
    action:str=''

    def seen(self):
        return Seen(self.label,self.action,())


class FakeSetup:
    def __init__(self,step):
        self.step=step
        self.verified=False
        self.ready=False
        self.history=[]
        self.records=[]
        self.suspended=0
        self.preempted=0
        self.uncertain=None
        self.resolved=False

    def propose(self,img):
        return self.step

    def observe(self,img,now,step=None):
        target=self.step if step is None else step
        if self.uncertain is not None:
            if target.label==self.uncertain.label:return None
            self.uncertain=None
        return target

    def mark_uncertain(self,step,now):
        self.uncertain=step

    def record(self,step,now):
        self.records.append(step)
        self.history.append(step)

    def suspend(self):
        self.suspended+=1

    def preempt(self):
        self.preempted+=1


class InputHandoff(unittest.TestCase):
    h=20
    other=21
    owner=(4,5)
    shape=(720,1280)

    def setUp(self):
        self.messages=[]
        self.packets=[]
        self.calls=[]
        self.win=self.enterContext(patch.object(actions,'w'))
        self.win.IsWindow.return_value=True
        self.win.IsIconic.return_value=False
        self.win.GetClientRect.return_value=(0,0,1280,720)
        self.win.GetCursorInfo.return_value=(0,0,(0,0))
        self.win.PostMessage.side_effect=lambda *message:self.messages.append(message)
        self.enterContext(patch.object(actions,'is_game',return_value=True))
        self.enterContext(patch.object(actions,'down',return_value=False))
        self.enterContext(patch.object(actions.win32process,'GetWindowThreadProcessId',
                          return_value=self.owner))
        self.enterContext(patch.object(actions.win32api,'MapVirtualKey',
                          side_effect=self.scan_for_vk))
        def send_input(count,pointer,size):
            event=pointer._obj.event.key
            self.packets.append((event.scan,event.flags))
            return 1
        self.enterContext(patch.object(actions,'u',SimpleNamespace(SendInput=send_input)))

        def spy_send(key,up,**kwargs):
            self.calls.append((key,up,kwargs))
            return _packet_builder(key,up,**kwargs)
        self.enterContext(patch.object(actions,'send',side_effect=spy_send))

    @staticmethod
    def scan_for_vk(vk,flag=0):
        return (vk+10)&0xff

    def foreground(self):
        self.win.GetForegroundWindow.return_value=self.h
        self.win.WindowFromPoint.return_value=self.h

    def background(self):
        self.win.GetForegroundWindow.return_value=self.other
        self.win.WindowFromPoint.return_value=self.other

    def rebind_on_sleep(self,move,scan,vk):
        def rebind():
            actions.VIRTUAL[move]=vk
            actions.SCANS[move]=scan
        return rebind

    def test_foreground_short_keys_snapshot_binding_for_key_up(self):
        self.foreground()
        cases=(
            ('F',{}),
            ('todo',{'daily_nav':True}),
            ('menu',{'prepare_combat':True}),
            ('settings_prev',{'prepare_combat':True}),
            ('settings_next',{'prepare_combat':True}),
            ('Space',{}),
            ('grapple',{'auto_grapple':True}),
        )
        for move,extra in cases:
            with self.subTest(move=move),patch.dict(actions.VIRTUAL),patch.dict(actions.SCANS):
                old_vk=actions.VIRTUAL[move]
                old_scan=actions.SCANS[move]
                self.calls.clear()
                self.packets.clear()
                clock=FakeTime()
                clock.on_sleep=self.rebind_on_sleep(move,old_scan+1,old_vk+1)
                cfg=dict(DEFAULTS,attempt=InputAttempt(),**extra)
                with patch.object(actions,'time',clock):
                    self.assertTrue(actions.perform(
                        self.h,move,Seen('模拟输入',move,()),cfg,lambda:True,self.shape))
                self.assertEqual([(call[0],call[1],call[2])
                                  for call in self.calls],
                                 [(move,False,{'binding':(old_scan,old_vk)}),
                                  (move,True,{'binding':(old_scan,old_vk)})])
                ext=int(actions.extended_key(old_vk))
                self.assertEqual(self.packets,
                                 [(old_scan,8|ext),(old_scan,10|ext)])

    def test_hotel_card_keeps_selected_virtual_key_and_scan(self):
        self.foreground()
        selected_vk=0x34
        with patch.dict(actions.VIRTUAL),patch.dict(actions.SCANS), \
                patch.object(actions,'card_key',return_value=selected_vk):
            old_vk=actions.VIRTUAL['hotel_card']
            old_scan=actions.SCANS['hotel_card']
            clock=FakeTime()
            clock.on_sleep=self.rebind_on_sleep('hotel_card',old_scan+1,old_vk+1)
            cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,attempt=InputAttempt())
            seen=Seen('希尔伯特旅馆 · 按 2 选卡','hotel_card',())
            with patch.object(actions,'time',clock):
                self.assertTrue(actions.perform(
                    self.h,'hotel_card',seen,cfg,lambda:True,self.shape))
        self.assertEqual([call[2] for call in self.calls],
                         [{'vk':selected_vk},{'vk':selected_vk}])
        expected_scan=self.scan_for_vk(selected_vk)
        self.assertEqual([scan for scan,_ in self.packets],[expected_scan,expected_scan])

    def test_background_postmessage_snapshots_key_and_never_drops_key_up(self):
        self.background()
        cases=(
            ('F',{},False),
            ('todo',{'daily_nav':True,'prepare_combat':True},False),
            ('hotel_card',{'hotel':True,'hotel_start':True,'hotel_route':True},True),
        )
        for move,extra,selected in cases:
            with self.subTest(move=move),patch.dict(actions.VIRTUAL),patch.dict(actions.SCANS):
                old_vk=actions.VIRTUAL[move]
                old_scan=actions.SCANS[move]
                self.messages.clear()
                clock=FakeTime()
                clock.on_sleep=self.rebind_on_sleep(move,old_scan+1,old_vk+1)
                cfg=dict(DEFAULTS,background=True,attempt=InputAttempt(),**extra)
                seen=Seen('希尔伯特旅馆 · 按 2 选卡' if selected else '模拟输入',move,())
                with ExitStack() as stack:
                    stack.enter_context(patch.object(actions,'time',clock))
                    if selected:
                        stack.enter_context(patch.object(actions,'card_key',return_value=0x34))
                    self.assertTrue(actions.background_input(
                        self.h,move,seen,cfg,lambda:True,self.shape))
                vk=0x34 if selected else old_vk
                # Posted input always derives the scan code from the virtual
                # key; SCANS is not the source for the background path.
                scan=self.scan_for_vk(vk)
                flags=(scan<<16)|1|(int(actions.extended_key(vk))<<24)
                self.assertEqual([message[1:3] for message in self.messages],
                                 [(wc.WM_KEYDOWN,vk),(wc.WM_KEYUP,vk)])
                self.assertEqual([message[3] for message in self.messages],
                                 [flags,flags|0xc0000000])

    def test_background_postmessage_keeps_extended_key_flag_and_snapshot(self):
        self.background()
        extended_vk=wc.VK_LEFT
        with patch.dict(actions.VIRTUAL,F=extended_vk),patch.dict(actions.SCANS), \
                patch.object(actions,'EXTENDED_VKS',{extended_vk}):
            old_scan=actions.SCANS['F']
            clock=FakeTime()
            clock.on_sleep=self.rebind_on_sleep('F',old_scan+1,extended_vk+1)
            cfg=dict(DEFAULTS,background=True,attempt=InputAttempt())
            with patch.object(actions,'time',clock):
                self.assertTrue(actions.background_input(
                    self.h,'F',Seen('模拟输入','F',()),cfg,lambda:True,self.shape))
        scan=self.scan_for_vk(extended_vk)
        self.assertNotEqual(scan,old_scan)
        flags=(scan<<16)|1|(1<<24)
        self.assertEqual([message[1:3] for message in self.messages],
                         [(wc.WM_KEYDOWN,extended_vk),(wc.WM_KEYUP,extended_vk)])
        self.assertEqual([message[3] for message in self.messages],
                         [flags,flags|0xc0000000])


class SetupFixture(unittest.TestCase):
    h=1
    other=2
    bg=False

    def setUp(self):
        self.worker=Worker()
        self.worker.configure(dict(DEFAULTS,auto_combat=True,background=False),True)
        self.worker.task_trace=Mock()
        self.events=[]
        self.worker.event.connect(self.events.append)
        self.small=np.zeros((720,1280,3),dtype=np.uint8)
        self.layout=FakeLayout()
        self.cam=Mock()
        self.cam.grab.return_value=self.small
        self.win=self.enterContext(patch.object(worker_module,'w'))
        self.win.GetForegroundWindow.return_value=self.h
        self.enterContext(patch.object(worker_module,'read_only',return_value=False))
        self.enterContext(patch.object(worker_module,'Viewport',
                          SimpleNamespace(detect=lambda img:self.layout)))
        self.enterContext(patch.object(worker_module,'task_frame',side_effect=lambda frame:frame))
        self.now=20.
        self.enterContext(patch.object(worker_module,'CLOCK',new=lambda:self.now))
        self.enterContext(patch.object(self.worker.exit,'wait',return_value=False))
        self.attempts=[]
        self.sent=False
        self.pressed=True

        def dispatch(h,action,seen,cfg,allowed,layout):
            self.attempts.append((action,cfg['attempt']))
            if self.pressed:
                cfg['attempt'].pressed=True
            return self.sent
        self.dispatch=dispatch

    def check(self,setup,step):
        setup.step=step
        with patch.object(worker_module,'perform',side_effect=self.dispatch):
            return self.worker.check_combat(
                setup,self.cam,self.h,self.bg,self.layout,self.small,self.worker.version)


class SetupPressHandoff(SetupFixture):
    def test_uncertain_press_is_not_repeated_or_recorded_until_screen_changes(self):
        first=FakeStep('选择简化模式','click')
        setup=FakeSetup(first)
        self.assertTrue(self.check(setup,first))
        self.assertEqual(len(self.attempts),1)
        self.assertEqual(self.attempts[0][0],'click')
        self.assertFalse(self.sent)
        self.assertTrue(self.attempts[0][1].pressed)
        self.assertEqual(setup.records,[])
        self.assertFalse(setup.verified)
        self.assertIsNone(self.worker.checked)
        self.assertEqual(self.events,[])

        self.win.GetForegroundWindow.return_value=self.other
        self.assertTrue(self.check(setup,first))
        self.assertGreaterEqual(setup.suspended,1)
        self.assertEqual(len(self.attempts),1)

        self.win.GetForegroundWindow.return_value=self.h
        self.assertTrue(self.check(setup,first))
        self.assertEqual(len(self.attempts),1)
        self.assertEqual(setup.records,[])
        self.assertFalse(setup.verified)
        self.assertIsNone(self.worker.checked)

        second=FakeStep('选择简化模式 · 已确认','click')
        self.sent=True
        self.assertTrue(self.check(setup,second))
        self.assertEqual([attempt[0] for attempt in self.attempts],['click','click'])
        self.assertEqual(setup.records,[second])
        self.assertFalse(setup.verified)
        self.assertIsNone(self.worker.checked)
        self.assertEqual(self.events,['自动战斗 · '+second.label])

    def test_unpressed_failure_can_be_sent_again_on_next_frame(self):
        step=FakeStep('选择简化模式','click')
        setup=FakeSetup(step)
        self.pressed=False
        self.sent=False
        self.assertTrue(self.check(setup,step))
        self.assertTrue(self.check(setup,step))
        self.assertEqual(len(self.attempts),2)
        self.assertEqual(setup.records,[])


class RealSetupPressHandoff(SetupFixture):
    def setUp(self):
        super().setUp()
        self.state='combat'
        self.combat_step=Step('展开进攻辅助','click',1087,300)
        self.arrow=True
        self.enterContext(patch.object(simple_combat,'page',side_effect=lambda g:self.state))
        self.enterContext(patch.object(simple_combat,'inspect_settings',
                          side_effect=lambda g,verified=False:self.combat_step))
        self.enterContext(patch.object(simple_combat,'menu_gear',return_value=217))
        self.enterContext(patch.object(simple_combat,'find',side_effect=self.fake_find))
        def dispatch(h,action,seen,cfg,allowed,layout):
            self.attempts.append((action,seen.label,cfg['attempt']))
            if self.pressed:cfg['attempt'].pressed=True
            return self.sent
        self.dispatch=dispatch
        self.setup=Setup()

    def fake_find(self,g,name,x,y,dx=5,dy=5,threshold=.76,contrast=.34):
        if name=='open':return 1 if self.arrow else 0
        return 0

    def check(self):
        with patch.object(worker_module,'perform',side_effect=self.dispatch):
            return self.worker.check_combat(
                self.setup,self.cam,self.h,self.bg,self.layout,self.small,self.worker.version)

    def test_real_setup_uncertain_click_waits_for_aligned_target_page(self):
        setup=self.setup
        first=Step('展开进攻辅助','click',1087,300)
        self.combat_step=first
        self.assertTrue(self.check())
        self.assertEqual(self.attempts,[])
        self.assertTrue(self.check())
        self.assertEqual([(action,label) for action,label,_ in self.attempts],
                         [('click','展开进攻辅助')])
        self.assertIsNotNone(setup.uncertain)
        self.assertEqual(setup.history,[])
        self.assertFalse(setup.verified)
        self.assertIsNone(self.worker.checked)

        self.win.GetForegroundWindow.return_value=self.other
        self.assertTrue(self.check())
        self.win.GetForegroundWindow.return_value=self.h
        self.assertEqual(len(self.attempts),1)

        # Same label with coordinate jitter must not trigger the switch again.
        self.combat_step=Step('展开进攻辅助','click',1087,305)
        self.assertTrue(self.check())
        self.now+=.1
        self.assertTrue(self.check())
        self.now+=.1
        self.assertEqual(len(self.attempts),1)
        self.assertEqual(setup.history,[])
        self.assertFalse(setup.verified)

        # An unknown page keeps the uncertain press pending.
        self.state='unknown'
        self.assertFalse(self.check())
        self.assertIsNotNone(setup.uncertain)
        self.assertEqual(setup.history,[])
        self.assertFalse(setup.verified)
        self.assertEqual(len(self.attempts),1)

        # The opened dropdown must still be anchored on the clicked row.
        self.state='combat'
        target=Step('开启进攻辅助','click',1087,358)
        self.combat_step=target
        self.arrow=False
        self.assertTrue(self.check())
        self.now+=.1
        self.assertTrue(self.check())
        self.now+=.1
        self.assertEqual(len(self.attempts),1)
        self.assertIsNotNone(setup.uncertain)
        self.assertEqual(setup.history,[])

        self.arrow=True
        self.assertTrue(self.check())
        self.now+=.1
        self.assertEqual(len(self.attempts),1)
        self.sent=True
        self.assertTrue(self.check())
        self.assertEqual([(action,label) for action,label,_ in self.attempts],
                         [('click','展开进攻辅助'),('click','开启进攻辅助')])
        self.assertIsNone(setup.uncertain)
        self.assertEqual(setup.history,[first,target])
        self.assertFalse(setup.verified)
        self.assertEqual(self.events,['自动战斗 · 开启进攻辅助'])
        self.assertIsNone(self.worker.checked)

    def test_real_setup_uncertain_esc_needs_leaving_combat_settings(self):
        setup=self.setup
        self.state='combat'
        esc=Step(VERIFIED,'menu')
        self.combat_step=esc
        self.assertTrue(self.check())
        self.assertEqual(self.attempts,[])
        self.assertTrue(self.check())
        self.assertEqual([(action,label) for action,label,_ in self.attempts],
                         [('menu',VERIFIED)])
        self.assertIsNotNone(setup.uncertain)
        self.assertFalse(setup.verified)
        self.assertEqual(setup.history,[])

        self.win.GetForegroundWindow.return_value=self.other
        self.assertTrue(self.check())
        self.win.GetForegroundWindow.return_value=self.h
        self.assertEqual(len(self.attempts),1)
        self.assertIsNotNone(setup.uncertain)

        # Same label (even if coordinates jitter) is not proof of leaving.
        self.combat_step=esc
        self.assertTrue(self.check())
        self.now+=.1
        self.assertTrue(self.check())
        self.now+=.1
        self.assertFalse(setup.verified)
        self.assertEqual(setup.history,[])

        # A different combat-settings step must not mark the check verified.
        self.combat_step=Step('展开进攻辅助','click',1087,320)
        self.assertTrue(self.check())
        self.now+=.1
        self.assertTrue(self.check())
        self.now+=.1
        self.assertFalse(setup.verified)
        self.assertIsNotNone(setup.uncertain)
        self.assertEqual(setup.history,[])
        self.assertEqual(len(self.attempts),1)
        self.assertIsNone(self.worker.checked)

        self.state='unknown'
        self.assertFalse(self.check())
        self.assertFalse(setup.verified)
        self.assertIsNotNone(setup.uncertain)
        self.assertEqual(setup.history,[])

        # Seeing the menu (leaving combat settings) releases and verifies it.
        self.state='menu'
        self.now+=.1
        self.assertTrue(self.check())
        self.assertFalse(setup.verified)
        self.assertIsNotNone(setup.uncertain)
        self.now+=.1
        self.assertTrue(self.check())
        self.assertTrue(setup.verified)
        self.assertIsNone(setup.uncertain)
        self.assertEqual(setup.history,[esc])
        self.assertEqual([(action,label) for action,label,_ in self.attempts],
                         [('menu',VERIFIED)])
        self.assertIsNone(self.worker.checked)
        self.assertEqual(self.events,[])


class RealSetupProtections(unittest.TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),dtype=np.uint8)

    def test_stable_two_frames_and_timeout_are_preserved(self):
        setup=Setup()
        step=Step('展开进攻辅助','click',1087,300)
        with patch.object(simple_combat,'page',return_value='combat'), \
                patch.object(simple_combat,'inspect_settings',return_value=step), \
                patch.object(simple_combat,'find',return_value=0):
            proposed=setup.propose(self.img)
            self.assertEqual(proposed,step)
            self.assertIsNone(setup.observe(self.img,10.,proposed))
            self.assertEqual(setup.observe(self.img,10.1,proposed),step)
            setup.deadline=10.2
            with self.assertRaisesRegex(RuntimeError,'未能核对简化模式和战斗辅助'):
                setup.observe(self.img,10.3)

    def test_expansion_option_must_still_belong_to_the_clicked_row(self):
        setup=Setup()
        clicked=Step('展开进攻辅助','click',1087,300)
        option=Step('开启进攻辅助','click',1087,358)
        setup.record(clicked,0.)
        with patch.object(simple_combat,'page',return_value='combat'), \
                patch.object(simple_combat,'inspect_settings',return_value=option), \
                patch.object(simple_combat,'find',return_value=0) as find:
            self.assertIsNone(setup.propose(self.img))
            self.assertEqual(find.call_args.args[1:4],('open',simple_combat.ARROW_X,300))
            self.assertEqual(find.call_args.kwargs,{'dy':3})
            find.return_value=1
            self.assertEqual(setup.propose(self.img),option)

    def test_uncertain_option_after_open_is_reconciled_on_new_row(self):
        setup=Setup()
        opened=Step('展开进攻辅助','click',1087,300)
        selected=Step('开启进攻辅助','click',1087,358)
        next_row=Step('展开操作模式','click',1087,212)
        setup.record(opened,1.)
        setup.mark_uncertain(selected,2.)
        with patch.object(simple_combat,'page',return_value='combat'), \
                patch.object(simple_combat,'inspect_settings',return_value=opened) as inspect:
            for t in (2.2,2.3):
                self.assertIsNone(setup.observe(self.img,t))
            self.assertEqual(setup.uncertain,selected)
            inspect.return_value=next_row
            self.assertIsNone(setup.observe(self.img,2.4))
            self.assertEqual(setup.observe(self.img,2.5),next_row)
            self.assertEqual(setup.history,[opened,selected])
            self.assertIsNone(setup.uncertain)
            self.assertFalse(setup.ready)

    def test_uncertain_navigation_consumes_same_scroll_and_tab_limits(self):
        for step,limit in ((Step('上滚至操作模式','scroll_up',686,412),5),
                           (Step(simple_combat.SWITCH_TAB+' · E 键 · 相距 1 页','settings_next'),2)):
            setup=Setup()
            for i in range(limit):
                now=i*3.
                self.assertIsNone(setup.observe(self.img,now,step))
                self.assertEqual(setup.observe(self.img,now+.1,step),step)
                setup.mark_uncertain(step,now+.1)
                self.assertIsNone(setup.observe(self.img,now+.2,step))
            self.assertIsNone(setup.observe(self.img,now+3.,step))
            with self.assertRaises(RuntimeError):
                setup.observe(self.img,now+3.1,step)
            self.assertFalse(setup.verified or setup.ready)

    def test_scroll_attempts_stay_bounded(self):
        setup=Setup()
        step=Step('上滚至操作模式','scroll_up',686,412)
        with patch.object(simple_combat,'page',return_value='combat'), \
                patch.object(simple_combat,'inspect_settings',return_value=step), \
                patch.object(simple_combat,'find',return_value=0):
            now=0.
            for _ in range(5):
                self.assertIsNone(setup.observe(self.img,now,step))
                now+=.1
                self.assertEqual(setup.observe(self.img,now,step),step)
                setup.record(step,now)
                now+=1.9
            self.assertIsNone(setup.observe(self.img,now,step))
            now+=.1
            with self.assertRaisesRegex(RuntimeError,'无法完整显示五项战斗设置'):
                setup.observe(self.img,now,step)


if __name__=='__main__':
    unittest.main()
