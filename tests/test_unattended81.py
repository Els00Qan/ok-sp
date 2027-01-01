"""Unattended Daily preferences must not authorize another charge or forget progress."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from task_plan import Journal,command
from tests import test_task_plan


class EmptyDaily(unittest.TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))
        self.j=Journal(self.path)
        self.j.begin('daily',daily_budget=0,managed_free=True)

    def test_open_spending_or_stale_identity_does_not_get_cleared(self):
        j=self.j
        j.dispatch()
        j.record_daily_identity((42,77,100))
        j.accounts.open('daily',{'energy':180})
        j=Journal(self.path)
        self.assertFalse(j.empty_daily)
        with self.assertRaises(ValueError):j.restart_empty_daily()

    def test_records_for_other_tasks_and_spent_reserved_or_gifts_do_not_qualify(self):
        j=self.j
        j.dispatch()
        j.record_daily_identity((42,77,100))
        j.accounts.open('daily',{})
        j=Journal(self.path)
        self.assertTrue(j.empty_daily)
        for step in ('estate','telegraph','gift_pending','unknown'):
            j.accounts.rows['daily']['steps']=[step]
            self.assertFalse(j.empty_daily)
        j.accounts.rows['daily']['steps']=[]
        j.accounts.pending=('daily','energy',30)
        self.assertFalse(j.empty_daily)
        j.accounts.pending=None
        j.accounts.rows['daily']['spent']={'energy':30}
        self.assertFalse(j.empty_daily)
        j.accounts.rows['daily']['spent']={}
        j.pending.append('hotel')
        self.assertFalse(j.empty_daily)

    def test_never_loses_previous_journal_on_io_error(self):
        data=self.j.path.read_bytes()
        with patch('task_plan.atomic_write_text',side_effect=OSError('busy')):
            with self.assertRaises(OSError):self.j.restart_empty_daily(single=True,budget=90)
        self.assertEqual(self.j.path.read_bytes(),data)
        self.assertEqual(self.j.single_daily['budget'],0)

    def test_stale_on_disk_queue_rejected(self):
        other=Journal(self.path)
        other.dispatch()
        before=other.path.read_bytes()
        with self.assertRaises(ValueError):self.j.restart_empty_daily(single=True,budget=30)
        self.assertEqual(before,other.path.read_bytes())

    def test_unrecognised_fields_in_old_queue_are_not_discarded(self):
        data=json.loads(self.j.path.read_bytes())
        data['new_pending_action']={'value':True}
        self.j.path.write_text(json.dumps(data),encoding='utf8')
        with self.assertRaises(ValueError):self.j.restart_empty_daily(single=True)
        self.assertEqual(json.loads(self.j.path.read_bytes()),data)

    def test_unstarted_replaced_with_one_write(self):
        import task_plan
        with patch('task_plan.atomic_write_text',wraps=task_plan.atomic_write_text) as save:
            self.j.restart_empty_daily(single=True,budget=90)
        save.assert_called_once()
        self.assertEqual(self.j._data(),Journal(self.path)._data())
        self.assertEqual(self.j.pending,['daily'])
        self.assertEqual(self.j.single_daily['budget'],90)


class Preferences(unittest.TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp=test_task_plan.Dispatch.setUp

    def test_two_options_persist_independently_and_default_off(self):
        p=self.p
        self.assertFalse(p.daily_skip_review.isChecked() or p.daily_replace_empty.isChecked())
        for a,b in ((True,False),(False,True),(True,True)):
            p.daily_skip_review.setChecked(a)
            p.daily_replace_empty.setChecked(b)
            conf=json.loads(p.cfgpath.read_text('utf8'))
            self.assertEqual((conf['daily_skip_review'],conf['daily_replace_empty']),(a,b))

    def test_review_defers_paid_manager_and_enables_only_selected_free_work(self):
        p,q=self.p,self.q
        q.goals.needs_recheck=True
        q.goals.pending=60
        p.daily_estate.setChecked(True)
        p.daily_gift.setChecked(True)
        p.daily_coffee.setChecked(True)
        p.daily_food.setChecked(True)
        p.daily_telegraph.setChecked(True)
        args=command('-t 1 -e --budget 90'.split())
        self.assertIn('上次消耗待核对',q.command_problem(args))
        p.daily_skip_review.setChecked(True)
        q.command(args)
        plan=self.daily.call_args.args[0]
        self.assertTrue(plan.estate and plan.telegraph)
        self.assertFalse(plan.budget or plan.training or plan.coffee or plan.consumable or plan.companion_gift or plan.reserve)
        self.assertFalse(any(q.budgets['daily'].values()))
        self.assertEqual(q.j.single_daily['budget'],0)
        self.assertTrue(q.goals.needs_recheck)
        self.assertEqual(q.goals.pending,60)
        self.assertEqual(args.budget,90)

    def test_check_only_does_not_delete_manager_state(self):
        p,q=self.p,self.q
        q.j.begin('daily',daily_budget=90)
        data=q.j.path.read_bytes()
        p.daily_replace_empty.setChecked(True)
        self.assertFalse(q.command_problem(command('-t 1 --check-config --budget 60'.split())))
        self.assertEqual(data,q.j.path.read_bytes())
        self.assertTrue(q.command_problem(command('-t 1 -e --resume-no-spend'.split())))
        self.assertTrue(q.command_problem(command('-t 2 -e'.split())))
        self.assertEqual(data,q.j.path.read_bytes())
        q.command(command('-t 1 -e --budget 60'.split()))
        self.assertEqual(self.daily.call_args.args[0].budget,60)
        self.assertEqual(q.j.single_daily['budget'],60)

    def test_different_client_cannot_replace(self):
        p,q=self.p,self.q
        q.j.begin('daily',daily_budget=0)
        q.j.dispatch()
        q.j.record_daily_identity((42,77,100))
        self.locate.return_value=43
        p.daily_replace_empty.setChecked(True)
        before=q.j.path.read_bytes()
        q.command(command('-t 1 -e --budget 60'.split()))
        self.daily.assert_not_called()
        self.assertEqual(before,q.j.path.read_bytes())

    def test_schedule_solo_restarts_with_free_plan_and_leaves_inventory_intact(self):
        p,q=self.p,self.q
        q.j.paid=True
        q.j.begin()
        p.daily_replace_empty.setChecked(True)
        p.daily_skip_review.setChecked(True)
        p.daily_spend.setChecked(True)
        p.daily_gift.setChecked(True)
        q.goals.needs_recheck=True
        q.goals.pending=30
        self.assertTrue(q.start())
        plan=self.daily.call_args.args[0]
        self.assertFalse(plan.budget or plan.companion_gift or plan.coffee or plan.consumable)
        self.assertEqual(q.goals.pending,30)
        self.assertFalse(any(q.budgets['daily'].values()))
