"""Regression of a five-order exit followed by a missing confirmation."""
import unittest
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock,patch
import affairs
from affairs import Affairs,Plan,core,CafePageTimeout
from tests.test_coffee_entry import scene
from ui_guard import note_gesture,ui_operations

class VerifiedCoffeeExit(unittest.TestCase):
    def setUp(self):
        self.b=Mock()
        self.b.config.baseline=(1280,720)
        self.b.stop.wait.return_value=False
        self.frame=scene('beans','cups')
        self.b.grab.return_value=self.frame
        self.log=Mock()
        self.v=Mock()
        self.v.words.return_value=[]
        self.task=Affairs(self.b,Mock(),self.log,Plan('daily',1,0,quick_finish=True),self.v)
        self.exit=(126,657)
        self.confirm=(755,425)
        self.tags=[('结束经营',639,276),('是否结束当前的日常营业关卡？',640,353),
                   ('取消',526,426),('确认',755,425)]
    def quick(self):
        self.task.quick_click(affairs.coffee_pause_exit,'退出经营')
    def emulate(self,results):
        self.inputs=[]
        def gesture(point,**options):
            self.inputs.append(point)
            ok,pressed=results.pop(0)
            note_gesture(True,ok,SimpleNamespace(pressed=pressed))
            return None if ok else False
        self.b.click.side_effect=gesture
    def test_only_proven_prepress_rejection_allows_one_new_double_check(self):
        self.emulate([(False,False),(True,True)])
        with patch('affairs.coffee_pause_exit',return_value=self.exit) as menu:
            self.quick()
        self.assertEqual(self.inputs,[self.exit,self.exit])
        self.assertGreaterEqual(menu.call_count,4)
        self.assertTrue(self.b.click.call_args.kwargs['settlement'])
        rows=[op for op in ui_operations() if op['task']=='coffee' and op['step']=='quick_exit']
        self.assertEqual([r['reason'] for r in rows if r['phase']=='dispatch'][-2:],['not_sent','sent'])
        self.assertTrue(rows[-1]['retry_of']<rows[-1]['op_id'])
    def test_never_repeat_unknown_or_possible_down(self):
        for pressed in (True,None):
            with self.subTest(pressed=pressed),patch('affairs.coffee_pause_exit',return_value=self.exit):
                self.emulate([(False,pressed)])
                with self.assertRaisesRegex(core.AbortRequested,'未确认'):
                    self.quick()
                self.assertEqual(self.inputs,[self.exit])
    def test_second_refusal_is_terminal_without_confirm_or_payment(self):
        self.emulate([(False,False),(False,False)])
        with patch('affairs.coffee_pause_exit',return_value=self.exit), \
             patch('affairs.coffee_revenue',return_value=822), \
             patch('affairs.coffee_end_confirm') as confirm:
            with self.assertRaises(core.AbortRequested) as stopped:
                self.task.end_service(822)
        self.assertTrue(stopped.exception.final)
        confirm.assert_not_called()
        self.b.interact.assert_called_once_with('menu')
        self.assertEqual(self.inputs,[self.exit,self.exit])
        self.assertEqual(self.task.spent,0)
    def test_confirm_missing_and_still_in_menu_is_distinguishable(self):
        self.b.grab.return_value=scene()
        with patch('affairs.coffee_pause_exit',return_value=self.exit), \
             patch('affairs.coffee_end_confirm',return_value=None), \
             patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaisesRegex(core.AbortRequested,'仍在暂停'):
                self.task.quick_click(affairs.coffee_end_confirm,'结束经营 · 日常营业确认')
        self.b.click.assert_not_called()
    def test_unreadable_page_never_repeats_exit_or_waits_forever(self):
        self.b.grab.return_value=scene()
        delays=[]
        def stop(seconds):
            if seconds>=3:delays.append(seconds)
            return len(delays)>6
        self.b.stop.wait.side_effect=stop
        with patch('affairs.coffee_pause_exit',return_value=None), \
             patch('affairs.coffee_end_confirm',return_value=None), \
             patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaisesRegex(core.AbortRequested,'仍未识别'):
                self.task.quick_click(affairs.coffee_end_confirm,'结束经营 · 日常营业确认')
        self.assertEqual(delays,[3,5,8])
        self.b.click.assert_not_called()
    def test_untrusted_confirmation_variants_refused(self):
        for question in ('是否结束当前的峰值营业关卡？','是否结束当前的日常营业关卡并放弃奖励？','是否消耗20点？'):
            self.v.words.return_value=[self.tags[0],(question,640,350),*self.tags[2:]]
            self.assertIsNone(affairs.coffee_end_confirm(self.v,self.frame))
        self.v.words.return_value=[*self.tags,('消耗20点',620,385)]
        self.assertIsNone(affairs.coffee_end_confirm(self.v,self.frame))
    def test_split_question_keeps_exact_daily_and_both_actions(self):
        self.v.words.return_value=[self.tags[0],('日常营业关卡',700,350),('？',752,352),
                                   ('是否结束当前的',560,353),*self.tags[2:]]
        self.assertEqual(affairs.coffee_end_confirm(self.v,self.frame),self.confirm)
    def test_rejected_target_must_not_follow_to_changed_dialog(self):
        self.emulate([(False,False)])
        with patch('affairs.coffee_pause_exit',side_effect=[self.exit,self.exit,None,None]), \
             patch('affairs.service_screen',side_effect=lambda *_:'claim' if self.inputs else ''):
            with self.assertRaises(affairs._SettlementVisible):
                self.quick()
        self.assertEqual(self.inputs,[self.exit])
    def test_no_stalled_order_rearm_or_22_rechecks(self):
        delays=[]
        def stop(seconds):
            if seconds>=3:delays.append(seconds)
            return len(delays)>10
        self.b.stop.wait.side_effect=stop
        with patch.object(self.task,'wait',side_effect=CafePageTimeout('未确认订单')):
            with self.assertRaisesRegex(core.AbortRequested,'订单'):
                self.task.wait_progress({'playing','score'},4,'未确认订单',True,stalled=object())
        self.assertEqual(delays,[3,5,8])
        self.b.click.assert_not_called()
        self.b.press.assert_not_called()

    def test_same_bean_different_cup_allows_only_selection_in_new_order(self):
        def order(pair,selected):
            return SimpleNamespace(step=SimpleNamespace(name='step1'),
                target_matches=[SimpleNamespace(slot_index=i,candidate_index=c) for i,c in enumerate(pair)],
                marker_states=tuple(i in selected for i in range(6)))
        old=order((0,4),(0,))
        self.assertTrue(affairs.order_progressed(old,order((0,5),(0,))))
        self.assertFalse(affairs.order_progressed(old,order((1,5),(0,))))
        self.assertFalse(affairs.order_progressed(old,order((0,5),(0,4))))
        self.assertFalse(affairs.order_progressed(old,old))
        self.assertFalse(affairs.order_progressed(old,order((0,),(0,))))

    def test_changed_location_cannot_inherit_a_retry(self):
        self.emulate([(False,False)])
        with patch('affairs.coffee_pause_exit',side_effect=[self.exit,self.exit,(139,658),(139,658)]):
            with self.assertRaisesRegex(core.AbortRequested,'位置'):
                self.quick()
        self.assertEqual(self.inputs,[self.exit])
    def test_front_and_background_bridge_check_the_target_again(self):
        import coffee
        for bg in (False,True):
            with self.subTest(bg=bg),patch('coffee.win32process.GetWindowThreadProcessId',return_value=(21,22)), \
                 patch('coffee.is_game',return_value=(8,22,61.)):
                bridge=coffee.Bridge(8,self.b.config,self.b.stop,bg,Mock(),capture=Mock())
                bridge.coffee_click=True
                bridge.check=Mock(return_value=bg)
                bridge.grab=Mock(return_value=self.frame)
                task=Affairs(bridge,Mock(),Mock(),self.task.plan,self.v)
                pressed=[]
                def perform(h,action,seen,opts,valid,dims):
                    if bg and not opts['refresh']():return False
                    pressed.append(seen.point)
                    opts['attempt'].pressed=True
                    return True
                with patch('coffee.perform',side_effect=perform),patch('coffee.background_input',side_effect=perform), \
                     patch('affairs.coffee_pause_exit',side_effect=[self.exit,self.exit,None,self.exit,self.exit,self.exit]) as menu:
                    task.quick_click(affairs.coffee_pause_exit,'退出经营')
                    self.assertEqual(menu.call_count,6)
                self.assertEqual(len(pressed),1)
                self.assertEqual(task.spent,0)
    def test_confirm_pressed_without_ack_never_triggers_second_press(self):
        self.emulate([(False,True)])
        with patch('affairs.coffee_end_confirm',return_value=self.confirm):
            with self.assertRaises(core.AbortRequested):
                self.task.quick_click(affairs.coffee_end_confirm,'结束经营 · 日常营业确认')
        self.assertEqual(self.inputs,[self.confirm])
        self.assertEqual(self.task.spent,0)

    def run_five(self,seen):
        self.emulate([(True,True),(True,True)])
        self.task.quick_verified=True
        def brew():
            observer=self.task.bot.analyzer.order_observer
            for value in (60,180,378,666,822):
                self.v.words.return_value=[(str(value),1219,40)]
                observer('step2',self.frame)
                observer('step1',self.frame)
            self.fail('A sixth order was requested')
        self.task.bot._run_session.side_effect=brew
        self.task.wait=Mock(side_effect=seen)
        self.task.settlement_diagnostics=Mock()
        with patch('affairs.coffee_pause_exit',return_value=self.exit), \
             patch('affairs.coffee_end_confirm',return_value=self.confirm):
            return self.task.finish_session()

    def test_fifth_delivery_exits_and_feedback_requires_verified_destinations(self):
        state,_=self.run_five([('claim',self.frame)])
        self.assertEqual(state,'claim')
        self.assertEqual(self.inputs,[self.exit,self.confirm])
        self.b.interact.assert_called_once_with('menu')
        feedback=[(r['step'],r['reason']) for r in ui_operations()
                  if r['task']=='coffee' and r['phase']=='feedback']
        self.assertEqual(feedback[-2:],[('quick_exit','dialog_verified'),('quick_confirm','settlement_verified')])
        self.assertIsNone(self.task.bot.analyzer.order_observer)
        self.assertEqual(self.task.spent,0)

    def test_lost_confirmation_never_sends_again_or_waits_indefinitely(self):
        with self.assertRaisesRegex(core.AbortRequested,'未见营业结算'):
            self.run_five(CafePageTimeout('未确认'))
        self.assertEqual(self.task.wait.call_count,4)
        self.assertEqual(self.inputs,[self.exit,self.confirm])
        self.assertEqual(self.task.spent,0)
        results=[r['reason'] for r in ui_operations()
                 if r['step']=='quick_confirm' and r['phase']=='feedback']
        self.assertEqual(results[-1],'unconfirmed')

    def test_unchanged_menu_after_dispatch_never_reopens_or_sends_again(self):
        # The pause label alone is insufficient when brewing is also visible.
        self.emulate([(True,True)])
        with patch('affairs.coffee_pause_exit',return_value=self.exit),patch('affairs.coffee_revenue',return_value=822),\
             patch('affairs.coffee_end_confirm',return_value=None),patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaisesRegex(core.AbortRequested,'仍在暂停'):
                self.task.end_service(822)
        self.b.interact.assert_called_once_with('menu')
        self.assertEqual(self.inputs,[self.exit])
        self.assertEqual(self.task.spent,0)

    def simulate_pause(self,orders=5,dialog_after=1,results=None):
        """Show a pause page only after Menu. Transition on actual input, not OCR calls."""
        self.task=Affairs(self.b,Mock(),self.log,Plan('daily',1,0,quick_finish=True,quick_orders=orders),self.v)
        self.task.quick_verified=True
        self.score=378 if orders==3 else 822
        self.emulate(results or [(True,True)]*3)
        self.paused=scene()
        self.b.grab.side_effect=lambda:self.paused if self.b.interact.called else self.frame
        self.overlay=[]
        def words(img,x,*args):
            if not self.b.interact.called:
                return [(str(self.score),1219,40)] if x==1184 else []
            if x==385:
                return self.tags if len(self.inputs)>=dialog_after else self.overlay
            # Even if a dialog is covering the menu, its labels can still be read.
            if x==24:return [('暂停中',117,64)]
            if x==79:return [('继续制作',127,597),('退出经营',*self.exit)]
            return []
        self.v.words.side_effect=words

    def test_transient_order_panel_and_score_require_two_consecutive_matches(self):
        from screen import StaleFrame
        for orders in (3,5):
            with self.subTest(orders=orders):
                self.setUp()
                self.simulate_pause(orders)
                before=Mock(side_effect=[scene(),self.frame,self.frame,StaleFrame(),self.frame,self.frame])
                self.b.grab.side_effect=lambda:self.paused if self.b.interact.called else before()
                with patch('affairs.coffee_revenue',side_effect=[None,self.score,self.score,self.score]):
                    self.task.end_service(self.score).finish('unconfirmed')
                self.assertEqual(before.call_count,6)
                self.b.interact.assert_called_once_with('menu')
                self.assertEqual(self.inputs,[self.exit,self.confirm])
                self.assertEqual(self.task.spent,0)

    def test_unstable_final_revenue_does_not_open_menu(self):
        self.simulate_pause()
        with patch('affairs.coffee_revenue',side_effect=[822,821]*3), \
             self.assertRaisesRegex(core.AbortRequested,'制作画面已变化'):
            self.task.end_service(self.score)
        self.b.interact.assert_not_called()
        self.assertEqual(self.inputs,[])

    def test_missing_score_wrong_mode_or_disabled_quick_exit_never_opens_menu(self):
        for plan,score in ((Plan('daily',1,0,quick_finish=True),None),
                           (Plan('peak',1,0,quick_finish=True),822),
                           (Plan('daily',1,0),822)):
            with self.subTest(plan=plan,score=score):
                self.task.plan=plan
                with self.assertRaises(core.AbortRequested):
                    self.task.end_service(score)
        self.b.interact.assert_not_called()
        self.b.click.assert_not_called()

    def test_settled_while_checking_total_never_opens_menu(self):
        self.simulate_pause()
        self.b.grab.side_effect=[self.frame,scene('complete','claim','chest')]
        with self.assertRaises(affairs._SettlementVisible):
            self.task.end_service(self.score)
        self.b.interact.assert_not_called()
        self.assertEqual(self.inputs,[])

    def test_lost_exit_is_retried_once_after_confirming_same_pause(self):
        for orders in (3,5):
            with self.subTest(orders=orders):
                self.setUp()
                self.simulate_pause(orders,dialog_after=2)
                self.task.end_service(self.score).finish('unconfirmed')
                self.b.interact.assert_called_once_with('menu')
                self.assertEqual(self.inputs,[self.exit,self.exit,self.confirm])
                rows=[r for r in ui_operations() if r['step']=='quick_exit' and r['phase']=='feedback']
                self.assertEqual([r['reason'] for r in rows[-2:]],['same_page','dialog_verified'])
                self.assertEqual(rows[-1]['retry_of'],rows[-2]['op_id'])
                self.assertEqual(self.task.spent,0)

    def test_repost_and_prepress_refusal_share_one_exit_retry(self):
        for first in ((False,False),(True,True)):
            with self.subTest(first=first):
                self.setUp()
                self.simulate_pause(dialog_after=99,results=[first,(True,True)])
                with patch('affairs.time.monotonic',side_effect=count(0,1)), \
                     self.assertRaisesRegex(core.AbortRequested,'仍在暂停'):
                    self.task.end_service(self.score)
                self.b.interact.assert_called_once_with('menu')
                self.assertEqual(self.inputs,[self.exit,self.exit])
                self.assertEqual(self.task.spent,0)

    def test_stale_pause_frame_requires_two_fresh_reads_before_repost(self):
        from screen import StaleFrame
        self.simulate_pause(dialog_after=2)
        after=Mock(side_effect=[self.paused,StaleFrame(),self.paused,self.paused])
        def grab():
            if not self.b.interact.called:return self.frame
            return after() if len(self.inputs)==1 else self.paused
        self.b.grab.side_effect=grab
        self.task.end_service(self.score).finish('unconfirmed')
        self.assertEqual(after.call_count,4)
        self.assertEqual(self.inputs,[self.exit,self.exit,self.confirm])

    def test_a_changed_exit_location_does_not_inherit_the_repost(self):
        self.simulate_pause(dialog_after=99)
        with patch('affairs.time.monotonic',side_effect=count(0,1)), \
             patch('affairs.coffee_pause_exit',side_effect=lambda *_:(143,656) if self.inputs else self.exit), \
             self.assertRaisesRegex(core.AbortRequested,'仍在暂停'):
            self.task.end_service(self.score)
        self.assertEqual(self.inputs,[self.exit])

    def test_uncertain_dispatch_and_invalid_or_partial_dialog_cannot_repost(self):
        for overlay in ([],[('取消',526,426)],[('消耗20点',615,360)],self.tags[:2],
                        [self.tags[0],('是否结束当前的峰值营业关卡？',640,350),*self.tags[2:]]):
            with self.subTest(overlay=overlay):
                self.setUp()
                self.simulate_pause(dialog_after=99)
                self.overlay=overlay
                if not overlay:
                    # A bridge that returns without a positive send receipt.
                    self.b.click.side_effect=lambda point,**kwargs:self.inputs.append(point)
                with patch('affairs.time.monotonic',side_effect=count(0,1)), \
                     self.assertRaisesRegex(core.AbortRequested,'仍在暂停'):
                    self.task.end_service(self.score)
                self.assertEqual(self.inputs,[self.exit])
                self.assertEqual(self.task.spent,0)

    def test_repost_checks_for_a_dialog_at_the_last_instant(self):
        self.simulate_pause(dialog_after=99)
        def gesture(point,entry_check,**opts):
            if self.inputs==[self.exit] and point==self.exit:
                self.overlay=self.tags
                self.assertFalse(entry_check())
                note_gesture(True,False,SimpleNamespace(pressed=False))
                return False
            self.assertTrue(entry_check())
            self.inputs.append(point)
            note_gesture(True,True,SimpleNamespace(pressed=True))
        self.b.click.side_effect=gesture
        self.task.end_service(self.score).finish('unconfirmed')
        self.assertEqual(self.b.click.call_count,3)
        self.assertEqual(self.inputs,[self.exit,self.confirm])

    def test_stop_or_settlement_during_repost_ends_input(self):
        for stop in (False,True):
            with self.subTest(stop=stop):
                self.setUp()
                self.simulate_pause(dialog_after=99)
                def wait(delay):
                    if self.inputs and delay==.18:
                        if stop:return True
                        self.paused=scene('complete','claim','chest')
                    return False
                self.b.stop.wait.side_effect=wait
                with self.assertRaises(core.AbortRequested if stop else affairs._SettlementVisible):
                    self.task.end_service(self.score)
                self.assertEqual(self.inputs,[self.exit])

    def test_even_explicit_refusal_never_reissues_the_final_confirmation(self):
        self.simulate_pause(results=[(True,True),(False,False)])
        with self.assertRaisesRegex(core.AbortRequested,'未确认'):
            self.task.end_service(self.score)
        self.assertEqual(self.inputs,[self.exit,self.confirm])
        self.assertEqual(self.task.spent,0)

    def test_timer_expiring_during_last_confirmation_check_returns_to_settlement(self):
        self.simulate_pause()
        def gesture(point,entry_check,**opts):
            if point==self.confirm:self.paused=scene('complete','claim','chest')
            self.assertTrue(entry_check())
            self.inputs.append(point)
            note_gesture(True,True,SimpleNamespace(pressed=True))
        self.b.click.side_effect=gesture
        with self.assertRaises(affairs._SettlementVisible):
            self.task.end_service(self.score)
        self.assertEqual(self.inputs,[self.exit])
        self.assertEqual(self.task.spent,0)

    def test_confirmation_tolerates_one_typo_or_omission_and_isolated_dot_at_another_scale(self):
        for body in ('是否结束当前的日常营亚关卡？','是否结束当前日常营业关卡？'):
            with self.subTest(body=body):
                tags=[self.tags[0],(body,636,352),*self.tags[2:],('·',460,295)]
                self.v.words.side_effect=lambda *args:tags if args[-1]==1.5 else []
                self.assertEqual(affairs.coffee_end_confirm(self.v,self.frame),self.confirm)

    def test_no_scale_splicing_no_mixed_confirmation_or_ambiguous_controls(self):
        for left,right in ((self.tags[:2],self.tags[2:]),(self.tags,self.tags+[('消耗20点',640,380)]),
                           (self.tags[:3],self.tags[:3]),(self.tags[1:],self.tags[1:]),
                           (self.tags+[self.tags[-1]],[]),
                           ([self.tags[0],('是否结束当前非日常营业关卡？',640,352),*self.tags[2:]],[]),
                           ([self.tags[0],('是否结束当前的日常营业关卡？',640,380),*self.tags[2:]],[])):
            with self.subTest(left=left,right=right):
                self.v.words.side_effect=lambda *args:left if args[-1]==2 else right
                self.assertIsNone(affairs.coffee_end_confirm(self.v,self.frame))

    def test_danger_read_only_at_the_last_scale_vetoes_earlier_matches(self):
        self.v.words.side_effect=lambda *args:self.tags+([('消耗空闲行程',640,380)] if args[-1]==3 else [])
        self.assertIsNone(affairs.coffee_end_confirm(self.v,self.frame))
