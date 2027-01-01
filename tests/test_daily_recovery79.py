"""An interrupted single Daily must never be re-created with a fresh allowance."""
import unittest
from unittest.mock import patch

from task_plan import Journal, command
from tests import test_task_plan


class VerifiedRecovery(unittest.TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp=test_task_plan.Dispatch.setUp

    def interrupted(self,*,identity=True,step=True,charge='',budget=180):
        q,p=self.q,self.p
        p.daily_spend.setChecked(True)
        p.manager_daily_budget.setChecked(True)
        p.daily_by_balance.setChecked(False)
        p.daily_budget.setValue(180)
        p.daily_coffee.setChecked(True)
        p.daily_food.setChecked(True)
        self.locate.return_value=42
        q.j.order=['daily']
        q.j.paid=True
        q.j.begin('daily',daily_budget=budget)
        q.j.dispatch()
        if identity:q.j.record_daily_identity((42,77,100))
        ledger=q.j.accounts.open('daily',{'energy':180})
        if step:ledger.checkpoint('telegraph')
        if charge:
            ledger.reserve('energy',30)
            if charge=='paid':ledger.commit('energy',30)
        q.j=Journal(q.j.path.parent)
        return q.j.path.read_bytes()

    def assert_preserved(self,steps):
        q=self.q
        self.assertTrue(q.running,q.command_result)
        self.assertFalse(q.spending or any(q.budgets['daily'].values()))
        plan=self.daily.call_args.args[0]
        self.assertFalse(plan.budget or plan.coffee or plan.consumable)
        self.assertEqual(self.daily.call_args.kwargs['resume_identity'],(42,77,100))
        current=Journal(q.j.path.parent)
        self.assertEqual(current.accounts.rows['daily']['steps'],steps)
        self.assertEqual(current.accounts.rows['daily']['caps'],{'energy':180})
        with self.assertRaises(RuntimeError):q.ledger.reserve('energy',30)

    def test_manager_empty_retry_is_free(self):
        self.interrupted(step=False)
        self.q.command(command('-t 1 -e --headless'.split()))
        self.assert_preserved([])

    def test_manager_preserves_checkpoints_without_reauthorizing(self):
        before=self.interrupted()
        args=command('-t 1 -e --headless'.split())
        self.assertEqual(self.q.command_problem(args),'')
        self.assertEqual(self.q.j.path.read_bytes(),before)
        with patch.object(self.q.j,'begin',side_effect=AssertionError('discarded')):
            self.q.command(args)
        self.assert_preserved(['telegraph'])
        self.assertTrue(self.q.cli.automatic_resume)
        self.assertFalse(args.resume_no_spend)

    def test_run_saved_queue_cannot_erase_an_interrupted_daily(self):
        self.interrupted()
        self.assertTrue(self.q.start())
        self.assert_preserved(['telegraph'])

    def test_identity_change_at_dispatch_does_not_open_a_ledger(self):
        before=self.interrupted()
        self.identity.side_effect=[(42,77,100),(42,77,100),(42,77,101)]
        self.q.command(command('-t 1 -e --headless'.split()))
        self.assertFalse(self.q.running)
        self.daily.assert_not_called()
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_manager_never_replaces_a_pending_queue_with_explicit_spending(self):
        before=self.interrupted()
        self.q.command(command('-t 1 -e --budget 180'.split()))
        self.assertFalse(self.q.running)
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_changed_client_rejected_by_all_paths(self):
        before=self.interrupted()
        self.identity.side_effect=lambda h:(h,77,101)
        self.q.command(command('-t 1 -e --headless'.split()))
        self.assertIn('原身份',self.q.command_result)
        self.assertFalse(self.q.start())
        self.q.resume()
        self.assertFalse(self.q.running)
        self.daily.assert_not_called()
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_missing_identity_never_recreates_daily(self):
        before=self.interrupted(identity=False)
        self.assertFalse(self.q.start())
        self.q.command(command('-t 1 -e --headless'.split()))
        self.assertFalse(self.q.running)
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_mismatched_cap_blocks_recovery(self):
        before=self.interrupted(budget=120)
        self.assertFalse(self.q.start())
        self.q.command(command('-t 1 -e --headless'.split()))
        self.assertFalse(self.q.running)
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_old_authorization_cannot_survive_new_payment(self):
        self.interrupted()
        request=self.q.resolve_command(command('-t 1 -e --headless'.split()))
        ledger=self.q.j.accounts.rows['daily']
        ledger['spent']['energy']=30
        self.q.j.save()
        before=self.q.j.path.read_bytes()
        self.assertFalse(self.q.start(cli=request))
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def free_dispatch(self, *, step=True, identity=False, legacy=False):
        q=self.q
        self.locate.return_value=42
        q.j.begin('daily',managed_free=True,daily_budget=None if legacy else 0)
        q.j.dispatch()
        if identity:q.j.record_daily_identity((42,77,100))
        ledger=q.j.accounts.open('daily',{'energy':0})
        if step:ledger.checkpoint('estate')
        q.j=Journal(q.j.path.parent)
        return q.j.path.read_bytes()

    def test_free_manager_cannot_adopt_unidentified_progress(self):
        before=self.free_dispatch()
        args=command('-t 1 -e --budget 0'.split())
        self.assertFalse(self.q.j.can_resume_managed(args))
        self.assertIn('原游戏身份',self.q.command_problem(args))
        self.q.command(args)
        self.q.resume()
        self.daily.assert_not_called()
        self.assertFalse(self.q.running)
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_legacy_free_dispatch_with_steps_requires_review(self):
        before=self.free_dispatch(legacy=True)
        self.q.command(command('-t 1 -e --budget 0'.split()))
        self.daily.assert_not_called()
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_pristine_free_cold_start_can_still_bind_a_first_window(self):
        self.free_dispatch(step=False)
        self.q.command(command('-t 1 -e --budget 0'.split()))
        self.daily.assert_called_once()
        self.assertFalse(self.daily.call_args.args[0].budget)
        self.assertEqual(Journal(self.q.j.path.parent).single_daily['identity'],[42,77,100])

    def test_manual_resume_before_any_progress_pins_the_first_window(self):
        self.interrupted(identity=False,step=False)
        self.q.resume()
        self.daily.assert_called_once()
        self.assertFalse(self.daily.call_args.args[0].budget)
        self.assertEqual(Journal(self.q.j.path.parent).single_daily['identity'],[42,77,100])

    def test_manual_resume_rejects_missing_identity_with_anomalous_cap(self):
        before=self.interrupted(identity=False,step=False,budget=120)
        self.q.resume()
        self.daily.assert_not_called()
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_manual_resume_rejects_missing_identity_with_existing_spending(self):
        before=self.interrupted(identity=False,step=False,charge='paid')
        self.q.resume()
        self.daily.assert_not_called()
        self.assertEqual(self.q.j.path.read_bytes(),before)

    def test_no_spend_before_first_ledger_preserves_the_original_cap_on_disk_only(self):
        q=self.q
        self.locate.return_value=42
        q.j.begin('daily',daily_budget=180)
        q.j.record_daily_identity((42,77,100))
        q.j.dispatch()
        q.j=Journal(q.j.path.parent)
        q.command(command('-t 1 -e --headless'.split()))
        self.assertTrue(q.running,q.command_result)
        self.assertFalse(self.daily.call_args.args[0].budget)
        with self.assertRaises(RuntimeError):q.ledger.reserve('energy',30)
        saved=Journal(q.j.path.parent)
        self.assertEqual(saved.accounts.rows['daily']['caps']['energy'],180)
        self.assertEqual(saved.daily_no_spend_problem(),'')

    def test_free_manager_fallback_never_bypasses_timed_rotation(self):
        self.free_dispatch(identity=True)
        self.q.j.timed_rotation=[{'uid':'rotation'}]
        self.assertFalse(self.q.j.can_resume_managed(command('-t 1 -e --budget 0'.split())))

    def test_review_can_skip_only_remaining_gifts_and_preserve_the_other_tasks(self):
        from automation_ui import QMessageBox
        from queue_ledger import GIFT_SKIPPED

        q=self.q
        self.free_dispatch(identity=True)
        q.j.accounts.open('daily',{}).begin_gift()
        q.j=Journal(q.j.path.parent)
        q.show_plan()
        self.assertFalse(q.skip_gifts.isHidden())
        self.assertIn('同谋赠礼',q.recovery_hint())
        before=q.j.path.read_bytes()
        for arg in ('-t 1 -e','-t 1 -e --budget 0','-t 1 -e --resume-no-spend'):
            q.command(command(arg.split()))
            self.assertFalse(q.running)
        q.resume()
        self.daily.assert_not_called()
        with patch.object(QMessageBox,'question',return_value=QMessageBox.No):
            q.skip_gifts.click()
        self.assertEqual(q.j.path.read_bytes(),before)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):
            q.skip_gifts.click()
        self.assertTrue(q.skip_gifts.isHidden())
        saved=Journal(q.j.path.parent)
        self.assertEqual(saved.accounts.rows['daily']['steps'],['estate',GIFT_SKIPPED])
        self.assertFalse(saved.accounts.gift_review)
        self.daily.assert_not_called()
        q.resume()
        self.daily.assert_called_once()
        self.assertFalse(self.daily.call_args.args[0].budget)
