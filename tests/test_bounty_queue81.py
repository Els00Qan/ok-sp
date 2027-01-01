"""A scheduled bounty is a separate, no-spend task on the original client."""
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import daily
import queue_ledger
from daily_extras import StepOutcome
from daily_vision import Plan
from task_plan import Journal, QUEUE_TASKS, TASKS, command, success
from tests import test_task_plan


class BountyLedger(TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        j=self.j=Journal(self.folder)
        j.order=['bounty','daily']
        j.paid=True
        j.begin()
        self.assertEqual(j.dispatch(),'bounty')
        self.ledger=j.accounts.open('bounty',{})

    def run_board(self,ledger,outcome):
        plan=Plan(launch=False,budget=0,rewards=False,coffee=False,consumable=False,bounty=True)
        job=SimpleNamespace(ledger=ledger,book=daily.Ledger(plan),stop=threading.Event(),attack=Mock(),
                            progress=Mock())
        with patch('daily.owner',return_value=453),patch('street_tasks.run_bounty',return_value=outcome) as go:
            route=daily.Route(job,22,reader=Mock(),camera=Mock())
            result=route.execute()
        return result,go

    def test_result_markers_reload_once_and_do_not_charge(self):
        for key in ('energy','leisure','item','refresh'):
            with self.assertRaises(ValueError):queue_ledger.amounts({key:1},'bounty',caps=True)
        result,go=self.run_board(self.ledger,StepOutcome('bounty',True,2))
        self.assertTrue(success('bounty',result))
        go.assert_called_once()
        j=Journal(self.folder)
        self.assertFalse(j.blocked)
        self.assertEqual(j.active,'bounty')
        self.assertEqual(j.accounts.rows['bounty']['spent'],{})
        self.assertEqual(j.accounts.rows['bounty']['steps'],['bounty'])
        same=j.accounts.open('bounty',{})
        again,go=self.run_board(same,None)
        go.assert_not_called()
        self.assertTrue(success('bounty',again))
        j.advance()
        self.assertEqual(j.pending,['daily'])
        self.assertEqual(j.exit_from,'bounty')
        self.assertFalse(Journal(self.folder).blocked)

    def test_confirmed_empty_board_finishes_and_checkpoints(self):
        result,_=self.run_board(self.ledger,StepOutcome('bounty',True,0,skipped=True))
        self.assertTrue(success('bounty',result))
        self.assertTrue(self.ledger.completed('bounty'))

    def test_failed_receipt_and_stop_are_not_success(self):
        with self.assertRaises(daily.roam.ReviewRequired):
            self.run_board(self.ledger,StepOutcome('bounty',False,0,detail='未核实领取回执'))
        self.assertFalse(self.ledger.completed('bounty'))
        for bad in ('日常结束 · 共领奖 0 次','悬赏缉录结束 · 共领奖 1 次 · 已停止','悬赏缉录 · 未核实领取回执，已暂停'):
            self.assertFalse(success('bounty',bad),bad)


class BountyPanel(TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp=test_task_plan.Dispatch.setUp

    def test_dispatch_and_finish_from_actual_queue(self):
        p,q=self.p,self.q
        self.locate.return_value=42
        self.assertGreaterEqual(q.choice.findData('bounty'),0)
        self.assertEqual(q.caps('bounty',True),{})
        q.j.order=['bounty']
        p.bounty_exit.setChecked(True)
        with patch('game_start.before_queue',return_value=False):
            self.assertTrue(q.start())
        self.daily.assert_called_once()
        plan=self.daily.call_args.args[0]
        self.assertTrue(plan.bounty)
        self.assertFalse(plan.exit_after or plan.coffee or plan.consumable or plan.total_budget)
        self.assertEqual(self.daily.call_args.kwargs['resume_identity'],(42,77,100))
        self.assertIs(p.daily.ledger,q.ledger)
        self.assertEqual(q.j.active,'bounty')
        p.entry_done('悬赏缉录结束 · 共领奖 1 次')
        self.assertFalse(q.running)
        self.assertFalse(q.j.pending)
        self.assertFalse(q.j.accounts.pending)
        self.assertTrue(p.bounty_exit.isChecked())
        self.assertEqual(q.j.cycles.history[-1][1],'bounty')
        self.assertEqual(q.j.cycles.history[-1][4],'完成')

    def test_missing_identity_does_not_defer_a_second_task(self):
        self.q.j.order=['bounty']
        with patch('game_start.before_queue',return_value=False),patch('game_start.defer') as defer:
            self.q.start()
            self.daily.assert_not_called()
            defer.assert_not_called()
        self.assertEqual(self.q.j.pending,['bounty'])
        self.assertFalse(self.q.running)

    def test_queue_interruption_preserves_the_item(self):
        q,p=self.q,self.p
        self.locate.return_value=73
        q.j.order=['bounty','coffee']
        with patch('game_start.before_queue',return_value=False):
            q.start()
        self.assertTrue(p.bounty_active)
        p.daily.stop.set()
        p.entry_done('悬赏缉录结束 · 共领奖 1 次')
        self.assertFalse(q.running)
        self.assertEqual(q.j.pending,['bounty','coffee'])
        self.coffee.assert_not_called()

    def test_manual_and_queue_combat_preferences_and_all_five_tasks(self):
        q,p=self.q,self.p
        q.j.order=['bounty']
        p.bounty_auto_combat.setChecked(False)
        self.assertIn('悬赏自动战斗',q.command_problem(command(['-t','queue','-e'])))
        p.bounty_auto_combat.setChecked(True)
        self.assertFalse(q.command_problem(command(['-t','queue','-e'])))
        data=q.plans.snapshot()
        self.assertNotIn('bounty',TASKS)
        self.assertEqual(set(QUEUE_TASKS),set(TASKS)|{'bounty'})
        with self.assertRaises(ValueError):command(['-t','bounty','-e'])
        data['order']=list(QUEUE_TASKS)
        self.assertIn('bounty',q.plans.check(data)['order'])
        data['order'].append('bounty')
        with self.assertRaises(ValueError):q.plans.check(data)

    def test_legacy_preset_keeps_choice_and_bounty_preset_must_provide_one(self):
        q,p=self.q,self.p
        data=q.plans.snapshot()
        data['order']=['daily']
        data['widgets'].pop('bounty_auto_combat')
        for value in (False,True):
            p.bounty_auto_combat.setChecked(value)
            self.assertEqual(q.plans.check(data)['widgets']['bounty_auto_combat'],value)
        data['order']=['bounty']
        with self.assertRaises(ValueError):q.plans.check(data)
