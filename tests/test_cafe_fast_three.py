"""Offline guards for the opt-in three-cup daily coffee shortcut. No game input."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,call,patch

import numpy as np

from affairs import (Affairs,Bill,CafeBot,CoffeeOrders,LeisureLedgerError,Plan,
                     _QuickFinishReady,bill,core)
from cafe_fast import THREE_COST,is_three_lesson,lesson_view
from tests.test_coffee_entry import scene


class PlanAndGate(TestCase):
    def test_quick_orders_defaults_to_five_and_only_accepts_int_three_or_five(self):
        self.assertEqual(Plan('daily',1,0,quick_finish=True).quick_orders,5)
        for value in (3,5):
            self.assertEqual(Plan('daily',1,0,quick_finish=True,quick_orders=value).quick_orders,value)
        self.assertEqual(Plan('daily',1,0,False,False,0,True,3).quick_orders,3)
        for value in (True,False,0,2,4,6,3.0,'3',None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    Plan('daily',1,0,quick_finish=True,quick_orders=value)

    def test_three_cup_only_applies_to_fresh_manual_daily_quick_finish(self):
        task=Affairs(Mock(),Mock(),Mock(),Plan('daily',1,0,quick_finish=True,quick_orders=3),Mock())
        self.assertTrue(task.wants_three_cup)
        self.assertEqual(task.quick_order_target,3)
        self.assertEqual(task.minimum,15)
        self.assertEqual(task.start_cost,15)
        self.assertFalse(task.three_cup_claim)
        task.quick_verified=True
        self.assertTrue(task.three_cup_claim)
        disabled=(
            Plan('daily',1,0,quick_finish=True),
            Plan('daily',1,0,quick_finish=False,quick_orders=3),
            Plan('peak',1,0,quick_finish=True,quick_orders=3),
            Plan('peak',1,10,daily_activity=True,quick_finish=True,quick_orders=3),
        )
        for plan in disabled:
            with self.subTest(plan=plan):
                task.plan=plan
                self.assertFalse(task.wants_three_cup)
                self.assertEqual(task.quick_order_target,5)
                self.assertFalse(task.three_cup_claim)

    def test_saved_five_order_estimates_and_peak_budget_are_unchanged(self):
        task=Affairs(Mock(),Mock(),Mock(),Plan('daily',1,0,quick_finish=True),Mock())
        self.assertEqual((task.minimum,task.start_cost),(20,20))
        task.plan=Plan('daily',None,0,quick_finish=True)
        self.assertEqual(task.start_cost,20)
        task.plan=Plan('peak',None,0,quick_orders=3)
        self.assertEqual(task.start_cost,20)
        task.plan=Plan('peak',1,10,daily_activity=True,quick_orders=3)
        self.assertEqual((task.minimum,task.start_cost),(10,10))

    def test_mid_order_handoff_never_arms_three_cup_mode(self):
        b=Mock()
        b.stop.wait.return_value=False
        bot=Mock()
        task=Affairs(b,bot,Mock(),Plan('daily',1,0,quick_finish=True,quick_orders=3),Mock())
        task.quick_verified=True
        bot.quick_orders=3
        self.assertEqual(task.start_menu('playing',None),'playing')
        self.assertFalse(task.quick_verified)
        self.assertEqual(bot.quick_orders,5)


class LessonOcr(TestCase):
    def setUp(self):
        self.b=Mock()
        self.b.stop.wait.return_value=False
        self.b.config.baseline=(1280,720)
        self.v=Mock()
        self.task=Affairs(self.b,Mock(),Mock(),Plan('daily',1,0,quick_finish=True,quick_orders=3),self.v)
        self.frame=scene('cafe','daily','start')
        self.b.grab.return_value=self.frame

    def test_name_outside_the_fifth_row_or_header_is_not_a_selection(self):
        for x,y in ((110,292),(105,580),(441,310),(589,546)):
            self.v.words.return_value=[('大胆的新尝试',x,y),('大胆的新尝试',131,454)]
            self.assertFalse(lesson_view(self.v,self.frame).selected)
        self.v.words.return_value=[('大胆的新尝试',131,454),('大胆的新尝试',451,170)]
        with patch('affairs.click720') as sent,self.assertRaises(core.BotError):
            self.task.select_three_lesson(scene('cafe','peak','start'))
        sent.assert_not_called()

    def test_alias_title_and_unique_positions(self):
        for title in ('大胆的新尝试','大胆新尝试','大 胆 的 新 尝 试'):
            self.assertTrue(is_three_lesson(title))
        self.assertFalse(is_three_lesson('理论与实践'))
        self.v.words.return_value=[('大胆新尝试',131,454),('大胆新尝试',640,160)]
        view=lesson_view(self.v,self.frame)
        self.assertTrue(view.selected)
        self.assertEqual((view.listed,view.titled),((131,454),(640,160)))
        self.v.words.return_value=[('大胆的新尝试',131,454),('大胆的新尝试',190,470)]
        self.assertFalse(lesson_view(self.v,self.frame).selected)

    def test_unconfirmed_list_or_title_never_clicks(self):
        with patch('affairs.click720') as click:
            for words in ([],[('理论与实践',640,160)],
                          [('大胆的新尝试',131,454),('大胆的新尝试',131,454)],
                          [('大胆的新尝试',640,160)]):
                with self.subTest(words=words):
                    self.v.words.return_value=words
                    with self.assertRaises(core.BotError):
                        self.task.select_three_lesson(self.frame)
            click.assert_not_called()

    def test_changed_row_between_reads_never_clicks(self):
        second=np.ones((720,1280,3),np.uint8)
        def words(img,*_):
            point=(131,454) if img is self.frame else (150,454)
            return [('大胆的新尝试',*point),('理论与实践',640,160)]
        self.v.words.side_effect=words
        self.b.grab.side_effect=[second]
        with patch('affairs.click720') as click:
            with self.assertRaises(core.BotError):
                self.task.select_three_lesson(self.frame)
            click.assert_not_called()

    def test_verified_click_then_two_frame_title_confirmation(self):
        selected=[('大胆的新尝试',131,454),('大胆的新尝试',640,160)
                  ]
        unselected=[('大胆的新尝试',131,454),('理论与实践',640,160)]
        self.v.words.return_value=unselected
        def click(*args,**kwargs):
            self.v.words.return_value=selected
        with patch('affairs.click720',side_effect=click) as sent:
            self.assertIs(self.task.select_three_lesson(self.frame),self.frame)
            sent.assert_called_once()
            self.assertEqual(sent.call_args.args[1:],(131,454))
            guard=sent.call_args.kwargs['entry_check']
            self.assertFalse(guard())
        self.assertFalse(self.task.quick_verified)

    def test_entry_target_daily_requires_the_selected_three_cup_title(self):
        menu=scene('cafe','daily','start')
        self.b.grab.return_value=menu
        self.task.bot=Mock()
        self.task.bot.analyzer.detect_entry.return_value.is_menu=True
        self.v.words.return_value=[('大胆的新尝试',131,454),('理论与实践',640,160)]
        self.assertFalse(self.task.entry_target('daily'))
        self.v.words.return_value=[('大胆的新尝试',131,454),('大胆的新尝试',640,160)]
        self.assertTrue(self.task.entry_target('daily'))


class ThreeCupOrders(TestCase):
    def setUp(self):
        self.b=Mock()
        self.b.stop.wait.return_value=False
        self.b.config.baseline=(1280,720)
        self.v=Mock()
        self.task=Affairs(self.b,Mock(),Mock(),
                          Plan('daily',1,0,quick_finish=True,quick_orders=3),self.v)
        self.orders=CoffeeOrders(self.task)
        self.frame=scene('beans','cups')
        self.b.grab.return_value=self.frame

    def delivery(self,score):
        self.v.words.return_value=[('0',1196,42),(str(score),1219,40)]
        self.orders.observe('step2',self.frame)
        self.orders.observe('step1',self.frame)

    def test_fifth_lesson_does_not_inherit_seventh_lesson_goal(self):
        self.delivery(120)
        self.delivery(360)
        with self.assertRaises(_QuickFinishReady):
            self.delivery(720)
        self.assertEqual(self.orders.delivered,3)

    def test_third_verified_delivery_finishes_at_378_even_with_cached_goal(self):
        self.task.quick_goal=600
        self.orders=CoffeeOrders(self.task)
        self.delivery(60)
        self.delivery(180)
        self.orders.observe('step1',self.frame)
        self.delivery(180)
        self.assertEqual(self.orders.delivered,2)
        with self.assertRaises(_QuickFinishReady) as ready:
            self.delivery(378)
        self.assertEqual(ready.exception.args,(378,))
        self.assertEqual(self.orders.delivered,3)
        self.b.interact.assert_not_called()

    def test_early_high_score_cannot_replace_third_verified_order(self):
        self.delivery(360)
        self.delivery(760)
        self.orders.observe('step1',self.frame)
        self.assertEqual(self.orders.delivered,2)
        with self.assertRaises(_QuickFinishReady):
            self.delivery(800)

    def test_revenue_reached_on_third_delivery_triggers_ready(self):
        for score in (200,500,1050):
            if score==1050:
                with self.assertRaises(_QuickFinishReady):
                    self.delivery(score)
            else:
                self.delivery(score)
        self.assertEqual(self.orders.delivered,3)

    def test_finale_exits_at_five_even_with_a_cached_score_goal(self):
        self.task.plan=Plan('daily',1,0,quick_finish=True)
        for goal,last in ((None,738),(1000,822),(850,822)):
            with self.subTest(goal=goal,last=last):
                self.task.quick_goal=goal
                self.orders=CoffeeOrders(self.task)
                self.assertEqual(self.orders.target,5)
                for score in (60,180,378,666):
                    self.delivery(score)
                self.delivery(666)
                self.assertEqual(self.orders.delivered,4)
                with self.assertRaises(_QuickFinishReady) as ready:
                    self.delivery(last)
                self.assertEqual(ready.exception.args,(last,))
                self.assertEqual(self.orders.delivered,5)
                self.b.interact.assert_not_called()


class ThreeCupHeating(TestCase):
    def step(self,name,action):
        return SimpleNamespace(name=name,title=name,action=action,advance_key='space',
                               wait_for='step1' if name=='step3' else 'step3',
                               transition_timeout_seconds=1.0,next_row_target_slots=None,
                               target_slots=None,candidates=(),required_categories=(),
                               signature=None,fire_control=None,timing_control=None)

    def observation(self,step):
        return core.Observation(step,{},0,False,(),())

    def test_one_short_press_and_no_repeat_on_page_transition_frames(self):
        step1,step3=self.step('step1','advance_only'),self.step('step3','hold_to_target')
        bot=CafeBot.__new__(CafeBot)
        bot.config=SimpleNamespace(steps=(step1,step3),end=SimpleNamespace(signature=None),
                                   wait_for_first_step_seconds=1.0)
        bot.quick_orders=3
        bot._quick_heat_armed=True
        bot.screen=bot.input=Mock()
        bot.screen.grab.return_value=np.zeros((720,1280,3),np.uint8)
        bot.analyzer=Mock()
        bot.analyzer.analyze.side_effect=[self.observation(step3),self.observation(step3),
                                          core.Observation(None,{},100,True)]
        with patch.object(core,'esc_pressed',return_value=False):
            self.assertEqual(bot._run_session(),0)
        bot.input.press.assert_called_once_with('space')
        bot.input.key_down.assert_not_called()
        bot.input.key_up.assert_not_called()

    def test_rearms_only_after_another_page_advances(self):
        step1,step3=self.step('step1','advance_only'),self.step('step3','hold_to_target')
        bot=CafeBot.__new__(CafeBot)
        bot.config=SimpleNamespace(steps=(step1,step3),end=SimpleNamespace(signature=None),
                                   wait_for_first_step_seconds=1.0)
        bot.quick_orders=3
        bot._quick_heat_armed=True
        bot.screen=bot.input=Mock()
        bot.screen.grab.return_value=np.zeros((720,1280,3),np.uint8)
        bot.analyzer=Mock()
        bot.analyzer.analyze.side_effect=[self.observation(step3),self.observation(step3),
                                          self.observation(step1),self.observation(step3),
                                          core.Observation(None,{},100,True)]
        with patch.object(core,'esc_pressed',return_value=False):
            self.assertEqual(bot._run_session(),0)
        self.assertEqual(bot.input.press.call_args_list,[call('space'),call('space'),call('space')])
        bot.input.key_down.assert_not_called()
        bot.input.key_up.assert_not_called()

    def test_normal_five_order_bot_keeps_hold_path(self):
        bot=CafeBot.__new__(CafeBot)
        bot.quick_orders=5
        bot.input=Mock()
        step=SimpleNamespace(advance_key='space',fire_control=None,action='hold_to_target')
        with patch.object(core.CoffeeBot,'_run_hold_step',return_value=True) as hold:
            self.assertTrue(bot._run_hold_step(step,None))
        hold.assert_called_once_with(step,None)
        bot.input.press.assert_not_called()


class ThreeCupBillAndClaim(TestCase):
    def make_bill(self,cost='15',coins='15000',parts='1/1',expected=15,mode='daily'):
        with patch('affairs.gray720',return_value=object()), \
             patch('affairs.screen_name',return_value='claim'), \
             patch('affairs.visible',return_value=True), \
             patch('affairs.ticket_cost',return_value=cost), \
             patch('affairs.balance',return_value=50), \
             patch('affairs.digits',side_effect=
                   lambda v,img,rect: parts if rect==(585,388,692,415) else coins):
            return bill(Mock(),Mock(),mode,expected)

    def test_takeover_only_accepts_known_prices_and_matching_amounts(self):
        for cost,coins,parts in (('15','15000','1/1'),('20','20000','1/1'),
                                 ('22','22000','11/11'),('4','4000','2/11')):
            with self.subTest(cost=cost,coins=coins,parts=parts):
                current=self.make_bill(cost,coins,parts,None,'takeover')
                self.assertEqual((current.cost,current.coins),(int(cost),int(coins)))
        for cost,coins,parts in (('16','16000','1/1'),('20','15000','1/1'),
                                 ('20','20000','2/2'),('15','15000','1/2'),
                                 ('22','22000','11/10'),('2','2000','0/1')):
            with self.subTest(cost=cost,coins=coins,parts=parts):
                self.assertIsNone(self.make_bill(cost,coins,parts,None,'takeover'))

    def test_daily_bill_default_twenty_is_preserved_and_three_cup_rejects_twenty(self):
        old=self.make_bill(cost='20',coins='20000',expected=20)
        self.assertEqual((old.cost,old.coins,old.count,old.maximum),(20,20000,1,1))
        self.assertIsNone(self.make_bill(cost='15',coins='15000',expected=20))
        self.assertIsNone(self.make_bill(cost='20',coins='20000',expected=15))
        valid=self.make_bill()
        self.assertEqual((valid.cost,valid.coins,valid.balance),(15,15000,50))
        for cost,coins,parts in (('15','20000','1/1'),('15','15000','2/2'),
                                 ('16','16000','1/1'),('0','0','1/1')):
            with self.subTest(cost=cost,coins=coins,parts=parts):
                self.assertIsNone(self.make_bill(cost=cost,coins=coins,parts=parts))

    def task(self,reserve=0,verified=True):
        task=Affairs(Mock(),Mock(),Mock(),
                     Plan('daily',1,15,quick_finish=True,quick_orders=3,reserve=reserve),Mock())
        task.bridge.stop.wait.return_value=False
        task.quick_verified=verified
        return task

    def test_unknown_three_cup_receipt_stops_after_two_read_only_retries(self):
        from itertools import count
        task=self.task()
        task.rescan_after_pause=Mock()
        task.hud_frame=Mock(return_value=np.zeros((720,1280,3),np.uint8))
        task.pause=Mock()
        task.pay_and_verify=Mock()
        with patch('affairs.time.monotonic',side_effect=count(0,1)), \
                patch('affairs.screen_name',return_value='claim'), \
                patch('affairs.bill',return_value=None), patch('affairs.click720') as click:
            with self.assertRaisesRegex(LeisureLedgerError,'保留结算页'):
                task.read_bill()
            click.assert_not_called()
        self.assertEqual(task.rescan_after_pause.call_count,2)
        self.assertGreater(task.hud_frame.call_count,2)
        task.pay_and_verify.assert_not_called()
        self.assertEqual(task.spent,0)

    def test_three_cup_collect_only_pays_verified_fifteen_point_bill(self):
        task=self.task()
        task.read_bill=Mock(return_value=Bill(50,1,1,15,15000,False))
        task.pay_and_verify=Mock(return_value=35)
        with patch('affairs.click720'):
            self.assertEqual(task.collect(),35)
        task.pay_and_verify.assert_called_once()
        self.assertEqual((task.spent,task.done,task.coins),(15,1,15000))

    def test_twenty_point_or_over_reserve_bill_never_pays(self):
        for bill_value,reserve in (
                (Bill(80,1,1,20,20000,False),0),
                (Bill(50,1,1,15,15000,False),40),
                (Bill(None,1,1,15,15000,False),0)):
            with self.subTest(bill=bill_value,reserve=reserve):
                task=self.task(reserve=reserve)
                task.read_bill=Mock(return_value=bill_value)
                task.pay_and_verify=Mock()
                with patch('affairs.click720') as click:
                    with self.assertRaises(LeisureLedgerError):
                        task.collect()
                task.pay_and_verify.assert_not_called()
                click.assert_not_called()

    def test_mid_order_takeover_keeps_normal_daily_bill(self):
        task=self.task(verified=False)
        with patch('affairs.bill',return_value='normal') as read:
            self.assertEqual(task._current_bill('frame'),'normal')
        self.assertEqual(read.call_args.args,(task.v,'frame','daily'))
        task.quick_verified=True
        with patch('affairs.bill',return_value='three') as read:
            self.assertEqual(task._current_bill('frame'),'three')
        self.assertEqual(read.call_args.args,(task.v,'frame','daily',THREE_COST))
