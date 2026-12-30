"""Offline contracts for the explicit single-daily no-spend CLI resume."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from queue_ledger import Accounts
from task_plan import Journal,command
from tests import test_task_plan


class Arguments(unittest.TestCase):
    def test_flag_is_explicit_and_limited_to_single_daily_cli(self):
        parsed=command('-t 1 -e --headless --close-game --resume-no-spend'.split())
        self.assertTrue(parsed.resume_no_spend)
        self.assertEqual((parsed.task,parsed.exit,parsed.headless),('daily',True,True))
        self.assertFalse(command('-t 1 -e'.split()).resume_no_spend)
        self.assertTrue(command('-t 1 -e --resume-no-spend --budget 0'.split()).resume_no_spend)
        for line in ('--resume-no-spend',
                     '-t 1 --resume-no-spend',
                     '-t 2 -e --resume-no-spend',
                     '-t 5 -e --resume-no-spend',
                     '-t 1 -e --resume-no-spend --budget 30'):
            with self.subTest(line=line),self.assertRaises(ValueError):
                command(line.split())


class State(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.j=Journal(self.folder)

    def test_missing_or_unrecorded_identity_is_refused(self):
        self.assertIn('没有未完成',self.j.daily_no_spend_problem())
        self.j.begin('daily',daily_budget=60)
        self.j.dispatch()
        self.j.accounts.open('daily',{'energy':60,'leisure':0,'item':0})
        self.assertIn('尚未记录原游戏身份',self.j.daily_no_spend_problem())
        self.j.record_daily_identity((42,77,100))
        self.assertEqual(self.j.daily_no_spend_problem(),'')
        with self.assertRaises(ValueError):
            self.j.record_daily_identity((42,77,101))

    def test_other_tasks_rotation_and_ledger_mismatch_are_refused(self):
        self.j.begin('daily',daily_budget=60)
        self.j.record_daily_identity((42,77,100))
        self.j.insert_next('coffee')
        self.assertIn('每日以外',self.j.daily_no_spend_problem())

        plan=dict(order=['daily'],cycles=dict(repeat=1,interval=0,cooldown=0))
        rotation=Journal(self.folder/'rotation')
        rotation.begin_rotation([dict(phone='123****4567',uid='1000000001',name='方案',plan=plan)])
        self.assertIn('轮换',rotation.daily_no_spend_problem())

        mismatch=Journal(self.folder/'mismatch')
        mismatch.begin('daily',daily_budget=60)
        mismatch.record_daily_identity((42,77,100))
        mismatch.dispatch()
        mismatch.accounts.open('daily',{'energy':30,'leisure':0,'item':0})
        self.assertIn('账本授权',mismatch.daily_no_spend_problem())

    def test_invalid_process_timestamp_never_becomes_a_saved_identity(self):
        self.j.begin('daily',daily_budget=60)
        for value in (0,False,float('inf'),float('nan')):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.j.record_daily_identity((42,77,value))
        self.assertIsNone(self.j.single_daily['identity'])

    def test_pending_charge_is_never_resumed(self):
        self.j.begin('daily',daily_budget=60)
        self.j.record_daily_identity((42,77,100))
        self.j.dispatch()
        ledger=self.j.accounts.open('daily',{'energy':60,'leisure':0,'item':0})
        ledger.reserve('energy',30)
        restored=Journal(self.folder)
        self.assertIn('未决扣费',restored.daily_no_spend_problem())
        self.assertEqual(restored.accounts.pending,('daily','energy',30))

    def test_legacy_queue_without_cli_marker_is_refused_with_guidance(self):
        self.j.begin('daily')
        self.j.dispatch()
        ledger=self.j.accounts.open('daily',{'energy':60,'leisure':0,'item':0})
        ledger.reserve('energy',30)
        ledger.commit('energy',30)
        restored=Journal(self.folder)
        problem=restored.daily_no_spend_problem()
        self.assertIn('原队列',problem)
        self.assertIn('身份',problem)
        self.assertIn('运行与恢复',problem)
        self.assertEqual(restored.accounts.rows['daily']['spent'],{'energy':30})


class WorkerPin(unittest.TestCase):
    """A new worker must keep the process checked by the queue."""
    identity=(42,77,100)

    def setUp(self):
        from daily import Daily
        from daily_vision import Plan
        self.job=Daily()
        self.plan=Plan(budget=0,coffee=False,consumable=False)
        self.enterContext(patch.object(self.job,'start'))

    def test_changed_client_after_preflight_never_reaches_capture_or_launch(self):
        messages=[]
        self.job.finished.connect(messages.append)
        with (patch('entry.w.IsIconic',return_value=False),patch('entry.down',return_value=False),
              patch('entry.Capture') as capture,patch('entry.game_pids') as probe,
              patch('entry.locate') as locate,patch('entry.game_identity') as identity):
            for h,client in [(0,None),(43,(43,77,100)),(42,(42,78,100)),(42,(42,77,101))]:
                with self.subTest(client=client),patch.object(self.job.stop,'wait',side_effect=[False,True]):
                    self.job.begin(self.plan,None,None,resume_identity=self.identity)
                    locate.return_value=h
                    identity.return_value=client
                    self.job.run(None,None)
                    self.assertIn('游戏窗口已变化',messages.pop())
                    probe.assert_not_called()
                    capture.return_value.grab.assert_not_called()

    def test_pin_survives_worker_start_but_not_next_manual_task(self):
        seen=[]
        def entry(*args):
            seen.append(self.job.run_identity)
            return '停在核验处'
        with patch('daily.Entry.loop',side_effect=entry):
            self.job.begin(self.plan,None,None,resume_identity=self.identity)
            self.job.run(None,None)
            self.job.begin(self.plan,None,None)
            self.job.run(None,None)
        self.assertEqual(seen,[self.identity,None])

    def test_pin_rejects_every_resource_before_thread_start(self):
        from dataclasses import replace
        for option in (dict(budget=30),dict(coffee=True),dict(consumable=True)):
            with self.subTest(option=option):
                self.assertFalse(self.job.begin(replace(self.plan,**option),None,None,
                                                resume_identity=self.identity))
        self.job.start.assert_not_called()


class Flow(unittest.TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp=test_task_plan.Dispatch.setUp

    def use_identity(self,identity=(42,77,100)):
        self.locate.return_value=identity[0]
        self.identity.side_effect=lambda h:tuple(identity) if h==identity[0] else None

    def test_identity_is_persisted_when_daily_launches_the_client(self):
        q=self.q
        self.locate.return_value=0
        q.command(command('-t 1 -e --headless --budget 60'.split()))
        self.assertTrue(q.running)
        self.assertEqual(q.j.pending,['daily'])
        self.assertEqual(q.j.single_daily,{'task':'daily','identity':None,'budget':60})
        self.locate.return_value=42
        self.identity.side_effect=lambda h:(h,77,100)
        q.watchdog(42)
        self.assertEqual(tuple(q.j.single_daily['identity']),(42,77,100))
        saved=Journal(q.j.path.parent)
        self.assertEqual(tuple(saved.single_daily['identity']),(42,77,100))
        self.assertEqual(saved.single_daily['budget'],60)

    def test_unwritable_identity_stops_dispatch_before_daily(self):
        self.use_identity()
        with patch.object(self.q.j,'record_daily_identity',side_effect=OSError('write failed')):
            self.q.command(command('-t 1 -e --headless --budget 60'.split()))
        self.assertTrue(self.q.j.blocked)
        self.assertFalse(self.q.running)
        self.daily.assert_not_called()

    def test_resume_drops_even_a_previously_resolved_budget(self):
        request=command('-t 1 -e --resume-no-spend'.split())
        request.budget_source='管家沿用助手设置'
        request.budget=210
        self.assertEqual(self.q.resolve_command(request).budget,0)

    def test_resume_no_spend_preserves_ledger_and_forbids_charging(self):
        q,p=self.q,self.p
        self.use_identity()
        p.daily_spend.setChecked(True)
        p.daily_budget.setValue(210)
        p.manager_daily_budget.setChecked(True)
        q.command(command('-t 1 -e --headless --close-game --budget 210'.split()))
        self.assertTrue(q.running)
        self.assertEqual(q.j.single_daily,{'task':'daily','identity':[42,77,100],'budget':210})
        self.assertEqual(q.ledger.caps['energy'],210)
        for _ in range(2):
            q.ledger.reserve('energy',30)
            q.ledger.commit('energy',30)
        folder=q.j.path.parent
        p.entry_done('历练找奖励点超时')
        q.j=Journal(folder)
        self.assertFalse(q.running)
        self.assertEqual((q.j.pending,q.j.active),(['daily'],'daily'))
        self.assertIsNone(q.j.accounts.pending)
        self.assertEqual(q.j.accounts.rows['daily']['spent'],{'energy':60})
        self.assertEqual(q.j.accounts.rows['daily']['caps'],
                         {'energy':210,'leisure':0,'item':0})
        history=list(q.j.cycles.history)
        self.assertTrue(history and history[-1][4]=='暂停')

        # Ordinary retry keeps its old refusal, without clearing anything.
        before=q.j.path.read_bytes()
        q.command(command('-t 1 -e --headless --close-game'.split()))
        self.assertFalse(q.running)
        self.assertIn('运行与恢复',q.command_result)
        self.assertEqual(q.j.path.read_bytes(),before)
        self.assertEqual(self.daily.call_count,1)

        request=command('-t 1 -e --headless --close-game --resume-no-spend'.split())
        self.assertEqual(q.command_problem(request),'')
        self.assertEqual(q.j.path.read_bytes(),before)
        with patch.object(Accounts,'reset',wraps=Accounts.reset) as reset:
            q.command(request)
            reset.assert_not_called()
        self.assertTrue(q.running)
        self.assertIsNone(q.command_result)
        plan=self.daily.call_args.args[0]
        self.assertEqual(plan.budget,0)
        self.assertFalse(plan.coffee or plan.consumable)
        self.assertIn('resume-no-spend',q.cli.budget_source)
        self.assertEqual(self.daily.call_args.kwargs.get('resume_identity'),(42,77,100))
        self.assertEqual(q.j.accounts.rows['daily']['spent'],{'energy':60})
        self.assertEqual(q.j.accounts.rows['daily']['caps'],
                         {'energy':210,'leisure':0,'item':0})
        self.assertEqual(q.j.cycles.history,history)
        self.assertEqual(self.daily.call_count,2)
        with self.assertRaises(RuntimeError):
            q.ledger.reserve('energy',30)
        self.assertEqual(q.j.accounts.rows['daily']['spent'],{'energy':60})
        self.assertFalse(q.j.accounts.pending)
        p.entry_done('日常结束 · 共领奖 1 次')
        saved=Journal(folder)
        self.assertFalse(saved.pending or saved.active)
        self.assertIsNone(saved.single_daily)
        self.assertEqual(saved.accounts.rows['daily']['spent'],{'energy':60})
        self.assertEqual(saved.accounts.rows['daily']['caps'],
                         {'energy':210,'leisure':0,'item':0})

    def test_resume_no_spend_refuses_changed_or_missing_window_identity(self):
        q=self.q
        q.j.begin('daily',daily_budget=60)
        q.j.record_daily_identity((42,77,100))
        q.j.dispatch()
        ledger=q.j.accounts.open('daily',{'energy':60,'leisure':0,'item':0})
        ledger.reserve('energy',30)
        ledger.commit('energy',30)
        q.j=Journal(q.j.path.parent)
        before=q.j.path.read_bytes()
        request=command('-t 1 -e --headless --resume-no-spend'.split())
        self.locate.return_value=0
        q.command(request)
        self.assertFalse(q.running)
        self.assertIn('未找到唯一游戏窗口',q.command_result)
        self.assertEqual(q.j.path.read_bytes(),before)
        self.locate.return_value=42
        self.identity.side_effect=lambda h:(h,77,101)
        q.command(request)
        self.assertFalse(q.running)
        self.assertIn('原身份',q.command_result)
        self.assertEqual(q.j.path.read_bytes(),before)
        self.daily.assert_not_called()

    def test_ui_resume_behavior_is_unchanged(self):
        q,p=self.q,self.p
        self.use_identity()
        q.command(command('-t 1 -e --headless --budget 60'.split()))
        q.ledger.reserve('energy',30)
        q.ledger.commit('energy',30)
        folder=q.j.path.parent
        p.entry_done('历练中断')
        q.j=Journal(folder)
        self.assertTrue(q.j.single_daily)
        q.resume()
        self.assertTrue(q.running)
        plan=self.daily.call_args.args[0]
        self.assertEqual(plan.budget,0)
        self.assertFalse(plan.coffee or plan.consumable)
        self.assertEqual(q.j.accounts.rows['daily']['spent'],{'energy':30})
        p.entry_done('日常结束 · 共领奖 0 次')
        saved=Journal(folder)
        self.assertFalse(saved.pending or saved.active)
        self.assertIsNone(saved.single_daily)
