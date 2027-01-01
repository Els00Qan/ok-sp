"""Manual full-run hotel navigation, checkout and loop safeguards. No OS input."""
from contextlib import ExitStack
import unittest
from unittest.mock import Mock,patch

import numpy as np

import actions
import hotel_entry
import worker
from daily import F2, PASS
from hotel import Hotel, finish_objective
from vision import Seen


def manual(**opts):
    cfg=dict(actions.DEFAULTS,hotel=True,hotel_manual=True,hotel_start=True,hotel_route=True,
             auto_combat=False,hotel_claim=False,hotel_return=True,hotel_loops=2,
             mouse_guard=False,background=True)
    cfg.update(opts)
    return cfg


class ManualEntry(unittest.TestCase):
    def test_whitelisted_pages_only(self):
        for state in ('world','menu',F2[0],PASS[0],None,'detail','battle','result','shop'):
            with self.subTest(state=state),patch.object(hotel_entry.dv,'navigation',return_value=state):
                self.assertEqual(hotel_entry.needs_travel(object()),
                                 state in ('world','menu',F2[0],PASS[0]))
        self.assertFalse(hotel_entry.needs_travel(None))

    def setUp(self):
        w=self.w=worker.Worker()
        w.configure(manual(),True)
        w.run_target=(19,(19,27,300.))
        self.h=Hotel(w.hotel_chest,w.hotel_checkout)
        self.cam,self.reader=object(),object()
        self.saved_version=w.version
        for name,result in [('worker.is_game',w.run_target[1]),('daily.owner',27),
                            ('worker.read_only',False),('hotel_entry.read_only',False),
                            ('worker.down',False),('actions.down',False)]:
            p=patch(name,return_value=result)
            p.start()
            self.addCleanup(p.stop)

    def arrive(self,battle=None):
        return self.w.travel_to_hotel(self.h,self.w.cfg,None,self.saved_version,19,
                                      self.cam,self.reader,object(),battle,Seen('idle'))

    def test_world_uses_existing_capture_verified_identity_and_no_budget(self):
        with patch('hotel_entry.dv.navigation',return_value='world'), \
                patch('daily.Capture',side_effect=AssertionError('duplicate capture')), \
                patch('daily.Vision',side_effect=AssertionError('duplicate OCR')), \
                patch('hotel_entry.travel') as go:
            self.assertTrue(self.arrive())
            self.assertFalse(self.arrive())
            go.assert_called_once()
            route=go.call_args.args[0]
            self.assertIs(route.cam,self.cam)
            self.assertIs(route.reader,self.reader)
            self.assertEqual(route.run_identity,self.w.run_target[1])
            self.assertIs(route.attack,self.w.attack)
            self.assertEqual(route.book.limit,0)
            self.assertFalse(route.plan.rewards or route.plan.coffee or route.plan.consumable)
            self.assertFalse(route.stop.is_set())
            self.w.version+=1
            self.assertTrue(route.stop.wait(1.))
            route.stop.set()
            self.assertFalse(self.w.exit.is_set())

    def test_no_second_trip_after_failed_interaction(self):
        labels=[]
        self.w.halted.connect(labels.append)
        with patch('hotel_entry.needs_travel',return_value=True), \
                patch('hotel_entry.travel',side_effect=RuntimeError('未确认旅馆大厅')) as trip:
            self.assertTrue(self.arrive())
            self.assertFalse(self.w.live)
            self.assertIn('未确认旅馆大厅',labels[-1])
            self.assertFalse(self.arrive())
            trip.assert_called_once()

    def test_interrupted_at_wait_not_worker_exit(self):
        stop=hotel_entry._TravelStop(self.w,19,self.w.version)
        with patch('actions.down',return_value=True):
            self.assertTrue(stop.wait(5))
        self.assertFalse(self.w.exit.is_set())
        stopped=hotel_entry._TravelStop(self.w,19,self.w.version)
        with patch('worker.is_game',return_value=(19,27,450.)):
            self.assertTrue(stopped.is_set())
        self.assertFalse(self.w.exit.is_set())

    def test_existing_room_and_checkout_cannot_trigger_prelude(self):
        with patch('hotel_entry.needs_travel',return_value=True),patch('hotel_entry.travel') as trip:
            for attr in ('session_seen','stage','reward_page','bill'):
                self.h=Hotel()
                setattr(self.h,attr,True)
                self.assertFalse(self.arrive())
            self.h=Hotel()
            self.assertFalse(self.arrive((0,0,'battle')))
            self.assertFalse(self.arrive())
            self.h=Hotel()
            self.h.checkout.phase='return'
            self.assertFalse(self.arrive())
            self.h=Hotel()
            self.h.entry.clicked=True
            self.assertFalse(self.arrive())
            trip.assert_not_called()

    def test_noisy_final_caption_requires_final_count_and_correct_row(self):
        for text,y,progress,valid in [
                ('交互后结杏融励',205,'12/12',True),('交互后结香融励',204,'8/8',True),
                ('交互后结杏融励',204,'11/12',False),('交互后结香融励',202,'12/15',False),
                ('交互后结杏融励',174,'12/12',False),('交互后开启战斗',205,'12/12',False),
                ('交互后领取奖励',205,'12/12',False),('交互后进行随机事件',205,'12/12',False)]:
            with self.subTest(text=text,y=y,progress=progress):
                reader=Mock()
                reader.words.side_effect=lambda img,x,*_: ([(text,109,y)] if x==23 else
                                                            [(progress,61,111)] if x==19 else [])
                self.assertEqual(finish_objective(reader,object()),valid)

    def next(self,ledger=None,**updates):
        return self.w.next_hotel(self.h,manual(**updates),ledger,self.saved_version,19)

    def verified(self):
        c=self.h.checkout
        c.phase='result'
        c.last=('exit',(530,659))
        c.record(1.)
        self.assertFalse(c.confirm('world','大世界','',(0,0)).action)
        self.assertFalse(c.returned)
        c.confirm('world','大世界','',(0,0))
        self.assertTrue(c.halted and c.returned)

    def test_two_complete_rounds_never_replace_budget_or_target(self):
        chest,target=self.w.hotel_chest,self.w.run_target
        self.verified()
        with patch.object(self.w.exit,'wait',return_value=False) as wait:
            self.assertEqual(self.next(),(True,''))
            self.assertAlmostEqual(sum(c.args[0] for c in wait.call_args_list),1.5)
            self.assertIs(self.w.hotel_chest,chest)
            self.assertEqual(self.w.run_target,target)
            self.assertIsNot(self.w.hotel_checkout,self.h.checkout)
            self.h=Hotel(chest,self.w.hotel_checkout)
            self.verified()
            repeat,message=self.next()
            self.assertFalse(repeat)
            self.assertIn('循环完成 2/2',message)

    def test_queue_paid_sprint_timeout_and_malformed_counts_never_repeat(self):
        self.h.checkout.halted=True
        self.assertFalse(self.next()[0])
        self.h.checkout.confirm('world','大世界','',(0,0))
        self.h.checkout.confirm('world','大世界','',(0,0))
        self.assertFalse(self.h.checkout.returned)
        self.assertFalse(self.next()[0])
        self.verified()
        with patch.object(self.w.exit,'wait',side_effect=AssertionError('unexpected loop')):
            for changes in (dict(hotel_manual=False),dict(hotel_claim=True),dict(ledger=object()),
                            dict(hotel_return=False),dict(hotel_mode='weekly'),dict(hotel_mode='elite'),
                            dict(queue_resume_stay=True),dict(managed_task=True),dict(hotel_start=False),
                            dict(hotel_route=False),*(dict(hotel_loops=n) for n in (1,0,100,'3',True,None))):
                self.assertFalse(self.next(**changes)[0],changes)
            self.h.bill=object()
            self.assertFalse(self.next()[0])

    def test_pause_between_rounds_prevents_a_restart(self):
        self.verified()
        old=self.w.hotel_checkout
        def pause(seconds):
            self.w.live=False
            return False
        with patch.object(self.w.exit,'wait',side_effect=pause):
            self.assertFalse(self.next()[0])
        self.assertIs(self.w.hotel_checkout,old)
        self.assertFalse(self.w.exit.is_set())

    def test_actual_worker_dispatches_two_trips_with_fake_window(self):
        w=self.w
        labels=[]
        w.halted.connect(labels.append)
        win=Mock()
        win.GetForegroundWindow.return_value=37
        win.IsWindow.return_value=True
        win.IsIconic.return_value=False
        win.GetClientRect.return_value=(0,0,1280,720)
        win.GetCursorPos.return_value=(28,32)
        win.ClientToScreen.side_effect=lambda h,p:p
        frame=np.full((720,1280,3),25,np.uint8)
        events=[]
        def visit(route):
            events.append(('trip',w.hotel_rounds_done))
            c=w.run_hotel.checkout
            c.phase='result'
            c.last=('exit',(530,659))
            c.record(0.)
        def observe(hotel,*args):
            c=hotel.checkout
            if c.phase:
                events.append(('world',w.hotel_rounds_done))
                return c.confirm('world','大世界','',(0,0))
            return Seen('idle')
        with ExitStack() as stack:
            def fake(name,*args,**kwargs):
                return stack.enter_context(patch(name,*args,**kwargs))
            for name in ('worker.w','actions.w'):fake(name,win)
            camera=fake('worker.Capture').return_value
            camera.grab.return_value=frame
            fake('worker.Vision').return_value.words.return_value=[]
            fake('worker.locate',return_value=19)
            fake('worker.Guard.observe',return_value=None)
            fake('hotel_entry.dv.navigation',return_value='world')
            fake('hotel_entry.travel',side_effect=visit)
            fake('worker.Hotel.observe',new=observe)
            front=fake('worker.perform')
            back=fake('worker.background_input')
            send=fake('actions.send')
            fake('actions.win32api.SetCursorPos')
            def wait(delay):
                return not w.live or camera.grab.call_count>10 or w.exit.wait.call_count>110
            stack.enter_context(patch.object(w.exit,'wait',side_effect=wait))
            w.loop()
            front.assert_not_called()
            back.assert_not_called()
            send.assert_not_called()
        self.assertEqual(events,[('trip',0),('world',0),('world',0),
                                 ('trip',1),('world',1),('world',1)])
        self.assertIn('循环完成 2/2',labels[-1])
