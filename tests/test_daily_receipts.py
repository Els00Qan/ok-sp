"""Offline regressions for daily extras. Both real input backends are patched."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

SRC = str(Path(__file__).resolve().parents[1] / 'src')
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import actions
import daily
import daily_extras as extras
import daily_roam as roam
import street_tasks as street
from task_plan import Journal


CLAIM = ('领取奖励', 987, 652)
MAIL = ('邮件', 82, 42)
PAID = ('确认购买', 640, 356)
WOLF = [('骨骼粗壮', 510, 300), ('揭发', 647, 602)]
VICTORY = [('战斗胜利', 640, 180)]
COUNT = ('街头狩猎 0/3', 125, 140)
NEXT = ('街头狩猎 1/3', 125, 140)


class Replay:
    """Successive captures with stable OCR and an optional late replacement."""
    def __init__(self, *frames):
        self.frames = iter(frames)
        self.current = []
        self.replacement = None
        self.clicks = []
        self.reader = self
        self.stop = Event()
        self.send = Mock()
        self.home = Mock()
        self.wait = Mock()
        self.note = Mock()

    def frame(self):
        self.current = next(self.frames, self.current)
        return self.current

    @staticmethod
    def words(img, *rect):
        return img

    def click(self, x, y, *, nav_check, page_check, **opts):
        fresh = self.current if self.replacement is None else self.replacement
        if page_check(fresh) != (x, y) or nav_check(fresh) != (x, y):
            raise RuntimeError('点击目标已变化')
        self.clicks.append((x, y))


def new_route(**features):
    route = object.__new__(daily.Route)
    route.book = SimpleNamespace(completed_steps=set(), free_claims=0, weekly_trial=False,
                                 rematch_pending=False, pending=False)
    route.plan = SimpleNamespace(extra_rewards=False, telegraph=False, companion_gift=False,
                                 bounty=False, street_hunt=False, auto_combat=False, background=True,
                                 group='', cursor_sync=False, mouse_guard=True,
                                 combat_background=False, guard=True, dodge=True)
    vars(route.plan).update(features)
    route.job = SimpleNamespace(ledger=Mock())
    route.stop = Event()
    route.home, route.wait, route.note = Mock(), Mock(), Mock()
    route.valid = lambda *args: True
    route.reader = SimpleNamespace(words=Replay.words)
    route.epoch, route.h, route.shape = 0, 1, (720, 1280)
    route.stamp = daily.clock()
    route.attack = Mock()
    return route


@patch.object(daily, 'trace_ui', Mock())
class CheckpointTests(unittest.TestCase):
    def test_no_false_progress_after_restart(self):
        for case in ('failed', 'review', 'cancel', 'error', 'success', 'skipped'):
            with self.subTest(case=case), TemporaryDirectory() as temp:
                path = Path(temp)
                q = Journal(path)
                q.order = ['daily']
                q.begin()
                q.dispatch()
                r = new_route(telegraph=True, companion_gift=True)
                r.job.ledger = q.accounts.open('daily', dict(energy=0))

                def issue(_):
                    if case == 'review':
                        raise roam.ReviewRequired('待核对')
                    if case == 'error':
                        raise RuntimeError('按下后焦点变化')
                    if case == 'cancel':
                        r.stop.set()
                    return extras.StepOutcome('telegraph', case != 'failed', int(case == 'success'),
                                              skipped=case == 'skipped')

                gift = extras.StepOutcome('companion_gift', True, 1)
                with patch.object(extras, 'run_telegraph', issue), \
                        patch.object(extras, 'run_companion_gifts', return_value=gift) as second:
                    if case in ('success', 'skipped'):
                        r._run_daily_extras(lambda _: False)
                        second.assert_called_once_with(r)
                        expected = {'companion_gift'} | ({'telegraph'} if case == 'success' else set())
                    else:
                        error = RuntimeError if case == 'cancel' else roam.ReviewRequired
                        with self.assertRaises(error):
                            r._run_daily_extras(lambda _: False)
                        second.assert_not_called()
                        expected = set()
                self.assertEqual(set(Journal(path).accounts.rows['daily']['steps']), expected)
                self.assertEqual(r.book.completed_steps, expected)
                self.assertEqual(r.free, len(expected))

    def test_partial_bundle_stops_before_later_tasks(self):
        r = new_route(extra_rewards=True, telegraph=True)
        result = [extras.StepOutcome('mail', True, 1), extras.StepOutcome('reputation', False)]
        with patch.object(extras, 'run_extra_rewards', return_value=result), \
                patch.object(extras, 'run_telegraph') as later, self.assertRaises(roam.ReviewRequired):
            r._run_daily_extras(lambda _: False)
        self.assertEqual(r.free, 1)
        later.assert_not_called()
        r.job.ledger.checkpoint.assert_not_called()

    def test_ledger_write_failure_never_advances_memory(self):
        r = new_route(telegraph=True, companion_gift=True)
        r.job.ledger.checkpoint.side_effect = RuntimeError('保存失败')
        result = extras.StepOutcome('telegraph', True, 1)
        with patch.object(extras, 'run_telegraph', return_value=result), \
                patch.object(extras, 'run_companion_gifts') as later, self.assertRaises(roam.ReviewRequired):
            r._run_daily_extras(lambda _: False)
        later.assert_not_called()
        self.assertFalse(r.book.completed_steps)

    def test_kills_do_not_inflate_reward_total(self):
        r = new_route(street_hunt=True)
        result = extras.StepOutcome('street_hunt', True, 3)
        with patch.object(street, 'run_street_hunt', return_value=result):
            r._run_daily_extras(lambda _: False)
        r.job.ledger.checkpoint.assert_called_once_with('street_hunt')
        self.assertEqual(r.free, 0)

    def test_stuck_hunt_never_completes_a_checkpoint(self):
        r = Replay(WOLF)
        state = new_route(street_hunt=True)
        r.plan, r.book, r.job, r.free = state.plan, state.book, state.job, 0
        r.battle = Mock(return_value=None)
        with self.assertRaises(roam.ReviewRequired):
            daily.Route._run_daily_extras(r, lambda _: False)
        r.battle.assert_called_once()
        self.assertEqual(r.clicks, [(647, 602)])
        self.assertFalse(r.book.completed_steps)
        r.job.ledger.checkpoint.assert_not_called()


class ClaimsTests(unittest.TestCase):
    def test_unrelated_or_missing_receipts_do_not_count(self):
        for after in ([], [CLAIM], [('继续', 640, 660)], [('已领取', 935, 340)],
                      [('确认', 740, 412)], [PAID], [('获得', 650, 190)],
                      [('活动', 82, 42), ('已领取', 987, 652)]):
            with self.subTest(after=after):
                r = Replay([MAIL, CLAIM], after)
                count, error = extras._claim_visible_rewards(r, max_clicks=4)
                self.assertEqual(count, 0)
                self.assertTrue(error)
                self.assertEqual(r.clicks, [(987, 652)])

    def test_receipt_after_animation_and_unchanged_duplicate(self):
        r = Replay([MAIL, CLAIM], [], [CLAIM], [MAIL, ('已领取', 980, 650)])
        self.assertEqual(extras._claim_visible_rewards(r), (1, ''))
        self.assertEqual(r.clicks, [(987, 652)])
        r = Replay([CLAIM], [('恭喜获得', 640, 225)], [CLAIM])
        self.assertEqual(extras._claim_visible_rewards(r), (1, ''))
        self.assertEqual(r.clicks, [(987, 652), (640, 661)])

    def test_late_replacement_blocks_coordinate_reuse(self):
        for changed in ([], [MAIL], [CLAIM, PAID], [('声望', 82, 42), CLAIM],
                        [MAIL, ('领取奖励', 927, 650)], [MAIL, ('确认', 987, 652)]):
            with self.subTest(changed=changed):
                r = Replay([MAIL, CLAIM])
                r.replacement = changed
                with self.assertRaises(RuntimeError):
                    extras._claim_visible_rewards(r)
                self.assertEqual(r.clicks, [])

    def test_unknown_click_guard_cannot_return_old_coordinates(self):
        r = SimpleNamespace(click=Mock(), wait=Mock())
        extras._click_point(r, 988, 642)
        guard = r.click.call_args.kwargs['nav_check']
        self.assertIsNone(guard(None))
        self.assertIsNone(guard('unrelated screen'))

    def test_unsafe_menu_stops_entire_bundle_without_esc_or_home(self):
        r = Replay([('邮箱', 900, 600), PAID])
        with patch.object(extras, 'claim_menu_rewards') as later, self.assertRaises(roam.ReviewRequired):
            extras.run_extra_rewards(r)
        later.assert_not_called()
        r.home.assert_not_called()
        self.assertEqual(r.send.call_args_list, [call('menu')])
        self.assertEqual(r.clicks, [])

    def test_events_navigation_does_not_toggle_twice(self):
        r = Replay([('开幕签到', 175, 200)], [CLAIM], [('已领取', 987, 652)])
        r.menu = Mock(return_value=None)
        out = extras.claim_event_checkins(r)
        self.assertEqual((out.ok, out.claimed), (True, 1))
        r.menu.assert_called_once_with('events')
        r.send.assert_not_called()

    def test_empty_mail_transition_is_retried_before_deciding(self):
        r = Replay([], [], [CLAIM], [('已领取', 987, 652)])
        self.assertEqual(extras._claim_visible_rewards(r), (1, ''))
        r = Replay([])
        count, error = extras._claim_visible_rewards(r)
        self.assertEqual(count, 0)
        self.assertTrue(error)
        self.assertEqual(r.clicks, [])

    def test_foreign_submit_or_purchase_confirmation_cannot_start_a_task(self):
        ready = [('发报', 80, 40), ('收益预估', 80, 100)]
        r = Replay(ready, [('领取', 987, 650)])
        self.assertFalse(extras.run_telegraph(r).ok)
        self.assertEqual(r.clicks, [])
        for runner in (extras.run_telegraph, extras.run_companion_gifts):
            with self.subTest(runner=runner):
                r = Replay([PAID, ('确认', 650, 437)])
                self.assertFalse(runner(r).ok)
                self.assertEqual(r.clicks, [])
                r.send.assert_not_called()
                r.home.assert_not_called()

    def test_stalled_print_and_unrelated_completed_task(self):
        prompt = [('是否确认交付印版？', 640, 355), ('取消', 525, 427), ('确认', 750, 427)]
        send = [('发报', 80, 40), ('交付印版', 1107, 664)]
        for after in (prompt, send, [('今日任务已完成', 300, 300)]):
            with self.subTest(after=after):
                r = Replay(send, send, after)
                out = extras.run_telegraph(r)
                self.assertEqual((out.ok, out.claimed), (False, 0))
                self.assertEqual(r.clicks.count((1107, 664)), 1)
                self.assertEqual(r.clicks.count((750, 427)), int(after == prompt))
                r.home.assert_not_called()

    def test_already_issued_has_no_new_claim(self):
        r = Replay([('发报', 80, 40), ('已完成', 680, 330)])
        out = extras.run_telegraph(r)
        self.assertEqual((out.ok, out.skipped, out.claimed), (True, True, 0))
        r.send.assert_not_called()
        self.assertEqual(r.clicks, [])

    def test_single_zero_flash_or_unrelated_allowance_jump_is_not_a_gift(self):
        title=('赠送礼物',90,42)
        page=[title, ('今日可赠送:5',1100,520), ('3/3',1160,500)]
        send=page+[('赠送',1120,660)]
        for flash in ([title, ('0/3',1160,500)], [title, ('今日可赠送:0',1100,520)]):
            with self.subTest(flash=flash):
                r=Replay(page,page,page,send,[],flash,page)
                out=extras.run_companion_gifts(r,max_gifts=1,heart_detector=lambda _: (74,593))
                self.assertEqual((out.ok,out.claimed),(False,0))
                self.assertEqual(r.clicks,[(74,593),(1120,660)])

    def test_gift_counter_must_change(self):
        page = [('赠送礼物', 90, 42), ('今日可赠送:5', 1100, 520), ('3/3', 1160, 500)]
        send = page + [('赠送', 1120, 660)]
        for after, ok in ((send, False), ([], False), ([PAID], False),
                          ([page[0], ('2/30', 1160, 500)], False),
                          ([*page[:2], ('2/3', 1160, 500)], False),
                          ([page[0], ('2/3', 1160, 500)], True)):
            with self.subTest(after=after):
                r = Replay(page, page, page, send, [], after)
                out = extras.run_companion_gifts(r, max_gifts=1, heart_detector=lambda _: (74, 593))
                self.assertEqual((out.ok, out.claimed), (ok, int(ok)))
                self.assertEqual(r.clicks, [(74, 593), (1120, 660)])


class GiftJournalTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.j=Journal(self.root)
        self.j.begin('daily',managed_free=True,daily_budget=0)
        self.j.record_daily_identity((42,77,100))
        self.j.dispatch()
        self.ledger=self.j.accounts.open('daily',{'energy':0})
        self.ledger.checkpoint('telegraph')
        self.page=[('赠送礼物',90,42),('今日可赠送:5',1100,520),('3/3',1160,500)]
        self.after=[self.page[0],('今日可赠送:4',1100,520),('2/3',1160,500)]

    def replay(self,*receipt):
        r=Replay(*([self.page]*3),self.page+[('赠送',1120,660)],[],*receipt)
        r.job=SimpleNamespace(ledger=self.ledger)
        return r

    @staticmethod
    def send(r):
        return extras.run_companion_gifts(r,max_gifts=1,heart_detector=lambda _: (74,593))

    def test_uncertain_click_survives_restart_without_repeating_or_completing(self):
        r=self.replay(self.page)
        self.assertFalse(self.send(r).ok)
        self.assertEqual(r.clicks,[(74,593),(1120,660)])
        saved=Journal(self.root)
        self.assertTrue(saved.accounts.gift_review)
        self.assertNotIn('companion_gift',saved.accounts.rows['daily']['steps'])
        self.assertFalse(saved.can_restart_failed_daily or saved.resumable_managed_task)
        with self.assertRaises(ValueError):saved.accounts.open('daily',{})
        saved.accounts.skip_remaining_gifts()
        restored=Journal(self.root)
        self.ledger=restored.accounts.open('daily',{})
        self.assertTrue(self.ledger.completed('telegraph'))
        retry=self.replay(self.after)
        self.assertTrue(self.send(retry).skipped)
        self.assertEqual(retry.clicks,[])
        self.assertEqual(self.ledger.confirmed_gifts,0)

    def test_confirmed_counters_survive_restart_and_keep_the_run_limit(self):
        out=self.send(self.replay(self.after))
        self.assertEqual((out.ok,out.claimed),(True,1))
        saved=Journal(self.root)
        self.assertFalse(saved.accounts.gift_review)
        self.ledger=saved.accounts.open('daily',{})
        self.assertEqual(self.ledger.confirmed_gifts,1)
        retry=self.replay(self.after)
        self.assertTrue(self.send(retry).skipped)
        self.assertEqual(retry.clicks,[])

    def test_cannot_submit_if_intent_write_fails(self):
        r=self.replay(self.after)
        with patch.object(self.j,'save',side_effect=OSError('disk')),self.assertRaises(RuntimeError):
            self.send(r)
        self.assertEqual(r.clicks,[(74,593)])
        self.assertTrue(self.j.blocked)

    def test_receipt_write_failure_and_review_write_failure_preserve_pending_state(self):
        self.ledger.begin_gift()
        with patch.object(self.j,'save',side_effect=OSError('disk')),self.assertRaises(RuntimeError):
            self.ledger.confirm_gift()
        self.assertTrue(self.j.blocked and self.j.accounts.gift_review)
        saved=Journal(self.root)
        with patch.object(saved,'save',side_effect=OSError('disk')),self.assertRaises(OSError):
            saved.accounts.skip_remaining_gifts()
        self.assertTrue(saved.accounts.gift_review and Journal(self.root).accounts.gift_review)

    def test_ambiguous_press_is_not_retried(self):
        r=self.replay(self.after)
        r.click=Mock(side_effect=RuntimeError('已按下，未按下状态无法确定'))
        with self.assertRaises(RuntimeError):extras._click_button(r,CLAIM)
        r.click.assert_called_once()


class StreetHuntTests(unittest.TestCase):
    def test_no_kill_without_confirmed_battle(self):
        for result in (None, True, 'failed', 'timeout', 'redline', 'unknown', 'world'):
            with self.subTest(result=result):
                r = Replay(WOLF)
                r.battle = Mock(return_value=result)
                out = street.run_street_hunt(r)
                self.assertEqual((out.ok, out.claimed), (False, 0))
                self.assertEqual(r.clicks, [(647, 602)])
                r.battle.assert_called_once()

    def test_only_positive_battle_receipts_end_observation(self):
        r = Replay()
        for title in ('继续', '确认', '恭喜获得', '成功', '狩猎完成度', '已完成每日训练'):
            self.assertIsNone(street.street_hunt_combat_settled(r, [(title, 640, 240)]))
        self.assertIsNone(street.street_hunt_combat_settled(r, VICTORY + WOLF))
        self.assertIsNone(street.street_hunt_combat_settled(
            r, [('挑战成功', 640, 170), ('悬赏目标已发现', 640, 205)]))
        self.assertEqual(street.street_hunt_combat_settled(r, VICTORY + [PAID]), 'redline')
        self.assertEqual(street.street_hunt_combat_settled(r, VICTORY), 'victory')

    def test_hunt_counter_requires_two_distinct_clean_frames(self):
        r = Replay([COUNT, *WOLF])

        def observe(*, exit_check):
            self.assertIsNone(exit_check([NEXT, *WOLF]))
            fresh = [NEXT]
            self.assertIsNone(exit_check(fresh))
            self.assertIsNone(exit_check(fresh))
            self.assertIsNone(exit_check([]))
            self.assertIsNone(exit_check([NEXT]))
            return exit_check([NEXT])

        r.battle = observe
        out = street.run_street_hunt(r, target_kills=1)
        self.assertEqual((out.ok, out.claimed), (True, 1))
        self.assertEqual(r.clicks, [(647, 602)])

    def test_world_with_unchanged_objective_is_not_a_kill(self):
        r = Replay([COUNT, *WOLF], [COUNT])

        def observe(*, exit_check):
            self.assertIsNone(exit_check([COUNT]))
            return 'world'

        r.battle = observe
        out = street.run_street_hunt(r, target_kills=1)
        self.assertEqual((out.ok, out.claimed), (False, 0))

    def test_static_victory_cannot_be_recounted(self):
        r = Replay(WOLF, VICTORY + [('继续', 640, 600)])
        r.battle = Mock(return_value='victory')
        out = street.run_street_hunt(r, max_cycles=5)
        self.assertEqual((out.ok, out.claimed), (False, 1))
        self.assertEqual(r.clicks, [(647, 602), (640, 600)])

    def test_persistent_npc_does_not_repeat_inspection_or_exclusion(self):
        ask = [('F', 632, 375), ('盘问', 740, 375)]
        leave = [('普通市民', 500, 340), ('排除', 645, 610)]
        r = Replay(ask, ask, leave, leave)
        out = street.run_street_hunt(r, max_cycles=5)
        self.assertEqual((out.ok, out.claimed), (False, 0))
        self.assertEqual([c.args[0] for c in r.send.call_args_list], ['F'])
        self.assertEqual(r.clicks, [(645, 610)])

    def test_engage_revalidated_against_new_clue(self):
        r = Replay(WOLF)
        r.replacement = [('普通市民', 510, 300), WOLF[1]]
        r.battle = Mock()
        with self.assertRaises(RuntimeError):
            street.run_street_hunt(r)
        r.battle.assert_not_called()
        self.assertEqual(r.clicks, [])

    def test_manual_observer_uses_real_battle_loop_without_attacking(self):
        r = new_route(street_hunt=True)
        r.frame = Mock(side_effect=[WOLF, WOLF, WOLF, VICTORY, VICTORY])
        with patch.object(daily, 'w') as windows, patch.object(daily, 'perform') as fg, \
                patch.object(daily, 'background_input') as bg, patch.object(daily, 'trace_ui'), \
                patch.object(daily.assist_prompt, 'panel', return_value=False), \
                patch.object(daily, 'clock', side_effect=lambda: r.stamp), \
                patch.object(daily, 'active', return_value=False):
            windows.GetForegroundWindow.return_value = r.h

            def advance(_):
                r.stamp += .6

            r.wait = Mock(side_effect=advance)
            out = street.run_street_hunt(r, target_kills=1)
            self.assertEqual((out.ok, out.claimed), (True, 1))
            self.assertEqual([c.args[1] for c in fg.call_args_list], ['click'])
            bg.assert_not_called()
            r.attack.update.assert_not_called()

    def test_real_route_dispatch_uses_ws_without_mouse_hold(self):
        for background in (True, False):
            with self.subTest(background=background), patch.object(daily, 'w') as windows, \
                    patch.object(daily, 'perform') as fg, patch.object(daily, 'background_input') as bg:
                r = new_route()
                windows.GetForegroundWindow.return_value = 2 if background else r.h
                runner = street.StreetHuntRunner(r)
                for index in range(4):
                    runner._patrol_step(index)
                calls = (bg if background else fg).call_args_list
                (fg if background else bg).assert_not_called()
                self.assertEqual([chr(actions.VIRTUAL[c.args[1]]) for c in calls], list('WSWS'))
                self.assertTrue(all(c.args[2].point == () for c in calls))
                self.assertEqual(r.wait.call_args_list, [call(runner.patrol_leg_s)] * 4)

    def test_real_click_revalidates_even_when_capture_is_fresh(self):
        with patch.object(daily, 'w') as windows, patch.object(daily, 'perform') as fg, \
                patch.object(daily, 'background_input') as bg:
            r = new_route()
            windows.GetForegroundWindow.return_value = 2
            r.frame = Mock(side_effect=[[MAIL, CLAIM], [MAIL, CLAIM, PAID]])
            with self.assertRaisesRegex(RuntimeError, '已变化'):
                extras._claim_visible_rewards(r)
            fg.assert_not_called()
            bg.assert_not_called()


if __name__ == '__main__':
    unittest.main()
