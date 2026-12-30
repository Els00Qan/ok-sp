"""Offline restart/regression checks using the real journal and the Qt dispatch path."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from affairs import Affairs, Bill, Plan
from daily import Ledger
from notifications import Notifications
from queue_ledger import BY_BALANCE
from task_plan import Journal, command, success
from tests import test_task_plan


class CoffeeResults(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.j = Journal(self.folder)
        self.j.begin('coffee', managed_free=True)
        self.j.dispatch()

    def batch(self, states, *, balance=False):
        count = None if balance else len(states)
        budget = BY_BALANCE if balance else 20 * count
        plan = Plan('daily', count, budget)
        task = Affairs(Mock(), Mock(), Mock(), plan, Mock())
        task.ledger = self.j.accounts.open('coffee', {'leisure': budget},
                                          dict(mode='daily', rounds=count, reserve=0))
        task.enter = Mock(return_value='daily')
        task.brew = Mock()
        pages = []
        for i, state in enumerate(states):
            pages.append((state, None))
            if state == 'claim' and i+1 < len(states):
                pages.append(('daily', None))
        task.wait_progress = Mock(side_effect=pages)
        task.read_bill = Mock(return_value=Bill(100, 1, 1, 20, 20000, False))
        task.pay_and_verify = Mock(return_value=80)
        with patch('affairs.click720'):
            result = task.run()
        self.assertEqual(task.pay_and_verify.call_count, states.count('claim'))
        return result

    def test_failure_after_paid_run_is_not_success(self):
        result = self.batch(['claim', 'failed', 'failed'])
        self.assertFalse(success('coffee', result))
        self.assertEqual(Notifications.classify(result), 'failure')
        self.assertFalse(success('coffee', '已核对 1 局 · 营业失败 2 局'))
        journal = Journal(self.folder)
        self.assertEqual(journal.pending, ['coffee'])
        self.assertEqual(journal.accounts.rows['coffee']['spent'], {'leisure': 20})
        self.assertIn('上局营业失败', journal.accounts.coffee_review)

    def test_balance_driven_failure_preserves_bill(self):
        result = self.batch(['claim', 'failed', 'failed'], balance=True)
        self.assertFalse(success('coffee', result))
        self.assertIn('末局未完成', result)
        self.assertIn('上局营业失败', Journal(self.folder).accounts.coffee_review)

    def test_recovered_run_counts_successes_separately(self):
        result = self.batch(['failed', 'claim'])
        self.assertTrue(result.startswith('已核对 1 局'))
        self.assertIn('此前有 1 局未成功', result)
        self.assertTrue(success('coffee', result))
        self.assertEqual(Notifications.classify(result), 'success')
        journal = Journal(self.folder)
        self.assertFalse(journal.accounts.coffee_review)
        self.assertEqual(journal.accounts.rows['coffee']['spent'], {'leisure': 20})

    def test_old_count_only_cannot_prove_last_result(self):
        self.j.accounts.open('coffee', {'leisure': 0}, dict(mode='daily', rounds=1)).checkpoint('完成第1局')
        saved = Journal(self.folder)
        self.assertIn('旧咖啡记录', saved.accounts.coffee_review)
        self.assertFalse(saved.can_resume_managed(command(['--coffee', '--headless'])))
        task = Affairs(Mock(), Mock(), Mock(), Plan('daily', 1, 0), Mock())
        task.ledger = saved.accounts.open('coffee', {})
        task.enter = Mock()
        self.assertFalse(success('coffee', task.run()))
        task.enter.assert_not_called()


class DispatchSafety(unittest.TestCase):
    setUpClass = classmethod(test_task_plan.Dispatch.setUpClass.__func__)

    def setUp(self):
        test_task_plan.Dispatch.setUp(self)
        self.locate.return_value = 42

    def test_failure_holds_queue_across_restart_and_manual_resume(self):
        request = command('--coffee --coffee-mode=daily --headless'.split())
        q = self.q
        q.command(request)
        task = Affairs(Mock(), Mock(), Mock(), self.coffee.call_args.args[1], Mock())
        task.ledger = q.ledger
        task.enter = Mock(return_value='playing')
        task.brew = Mock()
        task.wait_progress = Mock(return_value=('failed', None))
        self.p.coffee_done(task.run())
        self.assertIn('末局未完成', q.command_result)
        q.j = Journal(q.j.path.parent)
        q.command(request)
        self.assertIn('上局营业失败', q.command_result)
        q.resume()
        self.assertFalse(q.running)
        self.assertEqual(q.j.pending, ['coffee'])
        self.coffee.assert_called_once()

    def test_daily_budget_preflight_runs_before_journal_creation(self):
        def check(mode, cost):
            return command(['--coffee', '--coffee-mode='+mode, '--headless', '--budget', str(cost)])
        for n in range(2, 20):
            self.assertIn('至少 20 点', self.q.command_problem(check('daily', n)))
        self.q.command(check('daily', 15))
        self.assertFalse(self.q.j.pending)
        self.coffee.assert_not_called()
        self.assertFalse(self.q.command_problem(check('daily', 20)))
        self.assertFalse(self.q.command_problem(check('peak', 2)))

    def test_vine_zero_uses_the_same_bounded_limit_as_manual(self):
        self.p.vine_claim.setChecked(False)
        self.p.vine_rounds.setValue(0)
        self.q.command(command('-t 4 --headless --no-shop'.split()))
        plan = self.coffee.call_args.args[1]
        self.assertFalse(plan.claim or plan.budget or plan.shop)
        self.assertEqual(plan.max_starts, 99)
        self.assertEqual(self.q.ledger.settings['rounds'], 99)
        self.p.coffee_done('已停止')

    def check_watchdog(self, task):
        clock = SimpleNamespace(monotonic=Mock(return_value=100.))
        with patch('automation_ui.time', clock):
            self.q.j.order = [task]
            self.assertTrue(self.q.start())
            for i in range(1, 51):
                clock.monotonic.return_value = 100. + 4 * i
                self.p.coffee.event.emit(f'{task}暂时卡住 · 等待第 {i} 次')
            self.assertEqual(self.q.last_signal, 100.)
            self.p.coffee.report('已确认进入下一回合')
            self.assertEqual(self.q.last_signal, 300.)
            clock.monotonic.return_value = 599.
            self.p.coffee.report('已确认进入下一回合')
            self.q.progress('自动继续任务 · 第 8 次')
            self.q.watchdog(42)
            self.assertFalse(self.q.stopping)
            clock.monotonic.return_value = 600.
            self.p.coffee.event.emit('下一轮重试')
            self.q.watchdog(42)
            self.assertTrue(self.q.stopping)
            self.assertIn('五分钟', self.q.stop_reason)
            self.p.coffee_done('已停止')
            self.assertEqual(self.q.j.pending, [task])

    def test_coffee_retry_count_does_not_prevent_timeout(self):
        self.check_watchdog('coffee')

    def test_vine_retry_count_does_not_prevent_timeout(self):
        self.check_watchdog('vine')

    def start_goals(self):
        p = self.p
        p.daily_spend.setChecked(True)
        self.q.goals.enabled = self.q.goals.game_goals = True
        self.q.command(command('-t 1 --headless --budget 60 --close-game'.split()))
        plan = self.daily.call_args.args[0]
        self.assertTrue(p.goal_active and plan.training.game_goals and plan.exit_after)
        p.daily.plan = plan
        p.daily.book = Ledger(plan)
        p.daily.run_identity = (42, 77, 100)
        self.close = self.enterContext(patch('daily.game_exit.close_client', return_value=''))
        result = p.daily.finish(42, (42, 77), '日常结束 · 共领奖 0 次')
        self.close.assert_not_called()
        return result

    def check_goals_hold(self):
        self.assertTrue(self.p.daily_goals.needs_recheck)
        self.assertIn('培养目标需核对', self.q.command_result)
        self.assertEqual(Journal(self.q.j.path.parent).pending, ['daily'])
        self.assertFalse(self.p.daily.close_assistant)
        self.assertIsNone(self.p.daily.deferred_exit)
        self.close.assert_not_called()
        self.assertEqual(Notifications.classify('培养目标需核对 · 无法保存本次账单'), 'manual')

    def test_failed_goal_write_prevents_automatic_shutdown(self):
        result = self.start_goals()
        with patch.object(self.p.daily_goals, 'save', return_value=False):
            self.p.entry_done(result)
        self.check_goals_hold()

    def test_inconsistent_goal_bill_prevents_automatic_shutdown(self):
        result = self.start_goals()
        self.p.daily.book.confirmed = 60
        self.p.entry_done(result)
        self.check_goals_hold()

    def test_stopped_task_never_starts_deferred_exit(self):
        result = self.start_goals()
        self.p.daily.stop.set()
        self.p.entry_done(result)
        self.close.assert_not_called()
        self.assertFalse(self.p.entering)
        self.assertEqual(self.q.j.pending, ['daily'])

    def test_deferred_shutdown_runs_once_after_persisting_goals(self):
        result = self.start_goals()
        goals = self.p.daily_goals
        with patch.object(goals, 'finish', wraps=goals.finish) as finish:
            self.p.entry_done(result)
            self.p.daily.thread.join(3.)
            self.assertFalse(self.p.daily.thread.is_alive())
            self.qt.processEvents()
            finish.assert_called_once()
        self.close.assert_called_once()
        self.assertEqual(self.close.call_args.args[:3], (42, (42, 77), (42, 77, 100)))
        self.assertFalse(self.q.running or self.p.entering or self.q.j.pending)
        self.assertTrue(self.p.daily.close_assistant)

    def test_shutdown_start_error_leaves_panel_usable(self):
        result = self.start_goals()
        with patch('daily.threading.Thread.start', side_effect=RuntimeError('test')):
            self.p.entry_done(result)
        self.close.assert_not_called()
        self.assertFalse(self.p.entering or self.q.running or self.p.daily.close_assistant)
        self.assertIn('无法启动退出流程', self.p.daily_status.text())
