"""Regression coverage for a stalled rematch after a confirmed settlement."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import daily_roam as roam
import resilience
from daily import Daily, Ledger, Route
from daily_vision import Bill, Plan


class RematchStall(TestCase):
    def route(self, plan=None, book=None):
        r=Route.__new__(Route)
        r.plan=plan or Plan(budget=120,rewards=False)
        r.book=book if book is not None else Ledger(r.plan)
        r.job=SimpleNamespace(ledger=None)
        r.free=0
        r.reader=None
        r.h=1
        r.epoch=r.stamp=0
        r.shape=(1280,720)
        for name in ('note','page','home','send','click','stable','attack','cam','battle',
                     'select','setup','enter','estate','gifts','battle_pass','stages',
                     'wait','leave_detail','leave_weekly_trial','open_gate','weekly_party',
                     'confirm_pin'):
            setattr(r,name,Mock())
        r.select.return_value=False
        return r

    def battle_route(self):
        r=self.route(Plan(budget=120,rewards=False,auto_combat=False,background=False))
        r.frame=Mock(return_value=object())
        r.valid=Mock(return_value=True)
        return r

    def settle(self,r,frames=(None,)):
        r.stable.side_effect=[Bill(221,30,2,2),(30,2)]
        with patch('daily.dv.receipt',side_effect=frames):
            self.assertTrue(r.payout())
        self.assertEqual((r.book.confirmed,r.book.pending,r.book.left),(60,0,60))
        self.assertTrue(r.book.rematch_pending)

    def replay(self,r,frames):
        # No combat HUD for the whole transition. Each tuple is a capture and
        # its independent receipt reading. Only advance clocks between frames.
        r.frame.side_effect=[t for t,_ in frames]
        times=dict(frames)
        with patch('daily.clock',side_effect=[0]+[v for t,_ in frames for v in (t,t)]), \
             patch('daily.background_combat',return_value=False),patch('daily.active',return_value=False), \
             patch('daily.dv.receipt',side_effect=lambda reader,img:times[img]):
            with self.assertRaises(roam.ReviewRequired) as caught:
                Route._battle(r,'',None)
        self.assertFalse(resilience.should_retry(caught.exception))
        self.assertIn('未进入战斗',str(caught.exception))
        self.assertEqual((r.book.confirmed,r.book.pending,r.book.left),(60,0,60))
        r.send.assert_not_called()

    def test_empty_or_changed_result_after_settlement_never_restarts(self):
        for value in (None,(30,1)):
            r=self.battle_route()
            self.settle(r)
            self.replay(r,[(1,value),(2,value),(46,None)])
            self.assertEqual([c.args for c in r.click.call_args_list],[(754,510),(810,660)])
            other=self.route(r.plan,r.book)
            with self.assertRaises(roam.ReviewRequired):other.execute()
            for method in ('page','home','send','click','select','enter','battle'):
                getattr(other,method).assert_not_called()

    def test_late_stable_result_can_use_only_the_unused_rematch_click(self):
        for immediate in ((None,),((30,2),(30,2),None)):
            r=self.battle_route()
            self.settle(r,immediate)
            self.replay(r,[(1,(30,2)),(2,(30,2)),(3,(30,2)),(4,(30,2)),(46,None)])
            self.assertEqual([c.args for c in r.click.call_args_list],[(754,510),(810,660),(810,660)])
            check=r.click.call_args.kwargs['nav_check']
            with patch('daily.dv.receipt',return_value=(30,2)):
                self.assertEqual(check(None),(810,660))
                r.epoch+=1
                self.assertIsNone(check(None))

    def test_flicker_or_geometry_change_does_not_repeat(self):
        for change,frames in ((False,[(2,(30,2)),(3,None),(4,(30,2)),(46,None)]),
                              (True,[(2,(30,2)),(3,(30,2)),(46,None)])):
            r=self.battle_route()
            self.settle(r)
            if change:r.shape=(1920,1080)
            self.replay(r,frames)
            self.assertEqual(r.click.call_count,2)

    def test_two_combat_frames_release_guard_for_next_run(self):
        for count in (1,2):
            r=self.battle_route()
            self.settle(r)
            r.frame.side_effect=[object()]*count+[RuntimeError('clip end')]
            with patch('daily.clock',return_value=1),patch('daily.active',return_value=True), \
                 patch('daily.background_combat',return_value=False):
                with self.assertRaisesRegex(RuntimeError,'clip end'):Route._battle(r,'',None)
            self.assertEqual(r.book.rematch_pending,count<2)
            self.assertEqual(r.book.confirmed,60)

    def test_brief_defense_prompt_cancels_delayed_rematch_check(self):
        r=self.route(Plan(budget=120,rewards=False,auto_combat=True,assume_combat=True,background=False))
        r.valid=Mock(return_value=True)
        r.frame=Mock(return_value=object())
        self.settle(r)
        now=0
        ticks=iter((1,2,3,46))
        def capture(*args):
            nonlocal now
            now=r.stamp=next(ticks)
            return object()
        r.frame.side_effect=capture
        with patch('daily.clock',side_effect=lambda:now),patch('daily.background_combat',return_value=False), \
             patch('daily.Guard') as guard,patch('daily.perform',return_value=True), \
             patch('daily.dv.receipt',return_value=(30,2)) as receipt:
            guard.return_value.observe.side_effect=[('格挡',(1,2),'guard'),None,None,None]
            guard.return_value.retry_label.return_value=' · 已补按'
            with self.assertRaises(roam.ReviewRequired):Route._battle(r,'',None)
        guard.return_value.retry_label.assert_called_once()
        receipt.assert_not_called()
        self.assertEqual(r.click.call_count,2)
        self.assertTrue(r.book.rematch_pending)
        self.assertEqual(r.book.confirmed,60)

    def test_restart_cannot_enter_game_while_rematch_is_unconfirmed(self):
        r=self.battle_route()
        self.settle(r)
        task=SimpleNamespace(book=r.book,stop=Mock(),ledger=None)
        task.stop.is_set.return_value=False
        with patch('daily.Entry.loop') as enter:
            with self.assertRaises(roam.ReviewRequired) as caught:Daily.loop(task,None,None)
        enter.assert_not_called()
        self.assertFalse(resilience.should_retry(caught.exception))

    def test_first_battle_entry_timeout_keeps_old_retry_semantics(self):
        r=self.battle_route()
        with patch('daily.clock',side_effect=[0,0,46.1]), \
             patch('daily.background_combat',return_value=False),patch('daily.active',return_value=False):
            with self.assertRaises(RuntimeError) as caught:Route._battle(r,'',None)
        self.assertTrue(resilience.should_retry(caught.exception))
        r.send.assert_not_called()
        r.click.assert_not_called()

    def test_manual_start_with_a_new_book_can_still_leave_a_result_page(self):
        r=self.route(Plan(rewards=False,budget=0))
        r.page.side_effect=['result','world']
        r.execute()
        r.click.assert_called_once_with(470,660)
        self.assertFalse(r.book.rematch_pending)
        r.select.assert_not_called()
