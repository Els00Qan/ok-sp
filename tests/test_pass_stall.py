"""Regression tests for the post-claim Truthfinder's Warrant stall.

Offline only: synthetic OCR rows and mocked route state, no game input.
"""
from unittest import TestCase
from unittest.mock import ANY, Mock, patch

import daily_roam as roam
import daily_vision as dv
from daily import Ledger, ObservationTimeout, Route
from daily_vision import Plan


class PassReceiptRecognition(TestCase):
    def read(self, header, body, buttons):
        reader=Mock()
        reader.words.side_effect=[header,body,buttons]
        return dv.pass_reward_dialog(None,reader)

    def test_split_companion_banner_does_not_block_a_free_receipt(self):
        result=self.read(
            [('获得道具',640,156)],
            [('体力',620,395),('解锁',524,650),('「真理的信标」',560,650)],
            [('解锁',524,650),('「真理的信标」',560,650),('确认',751,651)])
        self.assertEqual(result,(751,651))

    def test_other_or_duplicate_controls_are_still_vetoed(self):
        header=[('获得道具',640,156)]
        self.assertEqual(self.read(
            header,[('解锁',524,650),('高级行录',560,650)],[('确认',751,651)]),())
        self.assertEqual(self.read(header,[],[('确认',751,651),('确认',800,650)]),())
        self.assertEqual(self.read(header,[('付款30',640,395)],[('确认',751,651)]),())
        self.assertEqual(self.read(header,[],[('解锁「真理的信标」',750,650),('确认',751,651)]),())

    def test_traditional_receipt_is_recognized_only_with_one_exact_confirm(self):
        header=[('獲得道具',640,156)]
        self.assertEqual(self.read(header,[('體力 ×30',620,395)],[('確認',751,651)]),(751,651))
        self.assertEqual(self.read(header,[('選 擇',620,395)],[('確認',751,651)]),())

    def test_left_confirm_needs_corroboration_and_positive_item_count(self):
        head=[('获得道具',640,155)]
        confirm=[('确认',484,646)]
        gain=[('金币 ×20',626,380)]
        full=gain+[('确认',482,647)]
        self.assertEqual(self.read(head,full,confirm),(484,646))
        self.assertEqual(self.read(head,full,[('认',495,646),('确',473,646)]),(484,646))
        for body in ([],gain,confirm,confirm+[('消耗20',621,400)],
                     full+[('解锁「真理的信标」',525,647)],full+[('购买',762,648)],
                     gain+[('确认',752,646)],gain+[('确定',484,646)],full+confirm):
            with self.subTest(body=body):
                self.assertEqual(self.read(head,body,confirm),())
        for extra in ('解锁','确认购买','确认','取消','解锁「真理的信标」'):
            self.assertEqual(self.read(head,full,confirm+[(extra,732,650)]),())
        self.assertEqual(self.read(head,full,[('确',473,634),('认',495,646)]),())
        self.assertEqual(self.read(head,full,[('确认',484,525)]),())

    def test_split_right_control_and_banner_must_be_on_their_own_lines(self):
        head=[('获得道具',640,155)]
        right=[('确',740,650),('认',762,652)]
        self.assertEqual(self.read(head,[],right),(751,651))
        self.assertEqual(self.read(head,[],right+[('解锁',492,642),('「真理的信标」',553,660)]),())
        self.assertEqual(self.read(head,[],right+[('解锁',492,650),('「其他商品」',553,650)]),())


class PassStallExit(TestCase):
    def route(self):
        r=Route.__new__(Route)
        r.plan=Plan()
        r.book=Ledger(r.plan)
        r.free=0
        r.h=1
        r.identity='window-owner'
        r.run_identity=None
        r.stop=Mock(is_set=lambda:False)
        for name in ('note','page','click','home','wait','frame','reader','menu','attack','cam'):
            setattr(r,name,Mock())
        r.stable=Mock()
        return r

    def test_unrecognized_page_after_claim_stops_final_without_another_click(self):
        r=self.route()
        r.page=Mock(side_effect=ObservationTimeout('未识别到预期页面'))
        with self.assertRaises(roam.ReviewRequired) as caught:
            r.pass_finish('pass_track')
        self.assertTrue(caught.exception.final)
        r.click.assert_not_called()
        self.assertEqual(r.free,0)

    def test_uncertain_claim_dispatch_is_not_replayed(self):
        for problem in (RuntimeError('已按下，结果待核对'),OSError('window changed')):
            r=self.route()
            r.pass_page=Mock(return_value=(936,659))
            r.click.side_effect=problem
            with self.assertRaises(roam.ReviewRequired) as caught:r.battle_pass()
            self.assertTrue(caught.exception.final)
            self.assertIs(caught.exception.__cause__,problem)
            r.click.assert_called_once_with(936,659,page_check=ANY)
            r.home.assert_not_called()
            self.assertEqual(r.free,0)

    def test_stop_during_claim_is_not_reported_as_unverified_reward(self):
        r=self.route()
        r.stop.is_set=lambda:True
        r.pass_page=Mock(return_value=(936,659))
        stopped=RuntimeError('F8')
        r.click.side_effect=stopped
        with self.assertRaises(RuntimeError) as caught:r.battle_pass()
        self.assertIs(caught.exception,stopped)
        r.home.assert_not_called()

    def test_slow_receipt_after_one_timeout_confirms_once_then_reads_tab(self):
        r=self.route()
        r.page=Route.page.__get__(r,Route)
        r.shape=(1280,720)
        r.epoch=3
        r.stable.side_effect=[ObservationTimeout('slow'),('pass_receipt',(482,647)),'pass_track',()]
        with patch('daily.locate',return_value=r.h),patch('daily.owner',return_value=r.identity), \
             patch('daily.read_only',return_value=False),patch('daily.dv.pass_reward_dialog',return_value=(484,646)):
            r.pass_finish('pass_track')
        self.assertEqual(r.click.call_count,1)
        self.assertEqual(r.click.call_args.args,(484,646))
        self.assertEqual(r.free,1)

    def test_tab_not_found_before_claim_never_enters_unbounded_page_wait(self):
        r=self.route()
        r.page.side_effect=ObservationTimeout('missing')
        with self.assertRaises(roam.ReviewRequired):r.pass_page('pass_track')
        self.assertEqual(r.page.call_args.kwargs['retries'],1)
        r.click.assert_not_called()

    def test_tasks_to_track_without_a_receipt_never_counts(self):
        r=self.route()
        r.page=Mock(return_value='pass_track')
        with self.assertRaises(roam.ReviewRequired):r.pass_finish('pass_tasks')
        r.click.assert_not_called()
        self.assertEqual(r.free,0)

    def test_tasks_to_track_after_a_real_overlay_counts_once(self):
        r=self.route()
        r.page=Mock(side_effect=['got','pass_track'])
        r.pass_finish('pass_tasks')
        r.click.assert_called_once_with(640,661)
        self.assertEqual(r.free,1)

    def test_unexpected_track_page_after_claim_stops_final_without_claim_count(self):
        r=self.route()
        r.page=Mock(return_value='pass_tasks')
        with self.assertRaises(roam.ReviewRequired) as caught:
            r.pass_finish('pass_track')
        self.assertTrue(caught.exception.final)
        r.click.assert_not_called()
        self.assertEqual(r.free,0)

    def test_unsettled_track_status_stops_final_without_repeating_claim(self):
        r=self.route()
        r.page=Mock(return_value='pass_track')
        r.stable=Mock(side_effect=ObservationTimeout('领取状态未刷新'))
        with self.assertRaises(roam.ReviewRequired) as caught:
            r.pass_finish('pass_track')
        self.assertTrue(caught.exception.final)
        r.click.assert_not_called()
        self.assertEqual(r.free,0)

    def test_page_observation_retries_are_bounded_and_reach_final_review(self):
        r=self.route()
        r.page=Route.page.__get__(r,Route)
        def stable(read,reason,timeout=0,**kwargs):
            raise ObservationTimeout(reason)
        r.stable=stable
        with patch('daily.locate',return_value=r.h), \
             patch('daily.owner',return_value=r.identity), \
             patch('daily.read_only',return_value=False), \
             patch('daily.hotel_handoff',return_value=None):
            with self.assertRaises(roam.ReviewRequired) as caught:
                r.pass_finish('pass_track')
        self.assertTrue(caught.exception.final)
        r.click.assert_not_called()
        self.assertEqual(r.free,0)
        # One initial observation and one retry, never an endless 19-second loop.
        self.assertEqual(r.wait.call_count,3*5)
