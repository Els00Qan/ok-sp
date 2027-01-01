"""Cross-entry spending guards for companion inventory."""
import unittest

from task_plan import command
from tests import test_daily_recovery79 as recovery


class CompanionInventory(unittest.TestCase):
    setUpClass = classmethod(recovery.VerifiedRecovery.setUpClass.__func__)
    setUp = recovery.VerifiedRecovery.setUp
    interrupted = recovery.VerifiedRecovery.interrupted

    def assert_no_inventory(self):
        self.daily.assert_called_once()
        plan = self.daily.call_args.args[0]
        self.assertFalse(plan.budget or plan.coffee or plan.consumable)
        self.assertFalse(plan.companion_gift, 'zero-spend dispatched inventory gifts')

    def test_explicit_resume(self):
        self.p.daily_gift.setChecked(True)
        self.interrupted()
        self.q.command(command('-t 1 -e --resume-no-spend'.split()))
        self.assert_no_inventory()

    def test_restart_after_a_failed_manager_attempt(self):
        self.p.daily_gift.setChecked(True)
        self.interrupted()
        self.q.command(command('-t 1 -e --headless'.split()))
        self.assert_no_inventory()

    def test_manager_explicit_zero(self):
        self.p.daily_gift.setChecked(True)
        self.q.command(command('-t 1 -e --budget 0'.split()))
        self.assert_no_inventory()

    def test_free_saved_queue(self):
        self.p.daily_gift.setChecked(True)
        self.q.j.order = ['daily']
        self.q.j.paid = False
        self.assertTrue(self.q.start())
        self.assert_no_inventory()

    def test_explicit_manual_opt_in_is_unchanged(self):
        self.p.daily_gift.setChecked(True)
        self.p.start_daily()
        self.daily.assert_called_once()
        self.assertTrue(self.daily.call_args.args[0].companion_gift)

    def test_manual_resume_does_not_gift(self):
        self.p.daily_gift.setChecked(True)
        self.interrupted()
        self.q.resume()
        self.assert_no_inventory()

    def test_pending_review_free_policy_does_not_gift(self):
        q,p=self.q,self.p
        p.daily_gift.setChecked(True)
        p.daily_skip_review.setChecked(True)
        q.goals.needs_recheck=True
        p.start_daily()
        self.assert_no_inventory()

    def test_inserted_daily_does_not_gift(self):
        q,p=self.q,self.p
        q.j.order=['coffee','hotel']
        q.j.paid=True
        p.daily_gift.setChecked(True)
        self.assertTrue(q.start())
        q.choice.setCurrentIndex(q.choice.findData('daily'))
        q.insert_next()
        p.coffee_done('已完成 1 局')
        q.world(False)
        q.world(True)
        self.daily.assert_called_once()
        plan=self.daily.call_args.args[0]
        self.assertFalse(plan.budget or plan.coffee or plan.consumable)
        self.assertFalse(plan.companion_gift)

    def test_explicit_paid_saved_queue_respects_gift_switch(self):
        q,p=self.q,self.p
        q.j.order=['daily']
        q.j.paid=True
        p.daily_gift.setChecked(True)
        self.assertTrue(q.start())
        self.daily.assert_called_once()
        self.assertTrue(self.daily.call_args.args[0].companion_gift)

    def test_positive_budget_single_daily_respects_gift_switch(self):
        q,p=self.q,self.p
        p.daily_gift.setChecked(True)
        q.command(command('-t 1 -e --budget 90'.split()))
        self.assertTrue(self.daily.call_args.args[0].companion_gift)
        p.entry_done('日常结束 · 共领奖 0 次')
        p.daily_gift.setChecked(False)
        q.command(command('-t 1 -e --budget 90'.split()))
        self.assertFalse(self.daily.call_args.args[0].companion_gift)

    def test_frozen_old_plan_does_not_inherit_machine_gift(self):
        q,p=self.q,self.p
        machine=q.plans.snapshot()
        self.assertIn('daily_gift',machine['widgets'])
        p.daily_gift.setChecked(True)
        explicit=q.plans.snapshot()
        self.assertTrue(explicit['widgets']['daily_gift'])
        legacy=dict(machine,widgets={k:v for k,v in machine['widgets'].items() if k!='daily_gift'})
        checked=q.plans.check(legacy)
        self.assertFalse(checked['widgets']['daily_gift'])
        p.daily_gift.setChecked(True)
        q.plans.apply_task_settings(checked)
        self.assertFalse(p.daily_gift.isChecked())

    def test_plan_apply_only_keeps_gift_when_spending_is_restored(self):
        q,p=self.q,self.p
        data=q.plans.snapshot()
        data['widgets']['daily_gift']=True
        q.plans.activate(data,restore=False)
        self.assertFalse(p.daily_gift.isChecked())
        q.plans.activate(data,restore=True)
        self.assertTrue(p.daily_gift.isChecked())

    def test_only_gift_without_executable_step_leaves_no_blocking_queue(self):
        q,p=self.q,self.p
        p.daily_gift.setChecked(True)
        for option in (p.daily_launch,p.daily_estate,p.daily_rewards,p.daily_telegraph,p.daily_extra_rewards):
            option.setChecked(False)
        q.j.order=['daily']
        q.j.paid=False
        self.assertFalse(q.start())
        self.assertFalse(q.running or q.j.pending or q.j.active or q.j.path.exists())
        self.daily.assert_not_called()
        q.command(command('-t 1 -e --budget 0'.split()))
        self.assertIn('至少开启',q.command_result)
        self.assertFalse(q.j.pending or q.j.active or q.j.path.exists())
        self.daily.assert_not_called()

    def test_old_and_new_timers_cannot_borrow_a_later_manual_gift_switch(self):
        import json
        q, p = self.q, self.p
        p.daily_gift.setChecked(False)
        scheduled = q.plans.temporary()
        old = {k: v for k, v in scheduled.items() if k != 'daily_gift'}
        for snapshot in (old, {}, scheduled):
            p.daily_gift.setChecked(True)
            q.plans.restore_temporary(snapshot)
            self.assertFalse(p.daily_gift.isChecked())
            p.save_config()
            self.assertTrue(json.loads(p.cfgpath.read_text('utf8'))['daily_gift'])
            q.plans.finish_timed()
            self.assertTrue(p.daily_gift.isChecked())

    def test_timer_explicit_opt_in_is_temporary_and_still_needs_spending(self):
        import json
        q, p = self.q, self.p
        p.daily_gift.setChecked(True)
        scheduled = q.plans.temporary()
        p.daily_gift.setChecked(False)
        q.plans.restore_temporary(scheduled)
        self.assertTrue(p.daily_gift.isChecked())
        p.save_config()
        self.assertFalse(json.loads(p.cfgpath.read_text('utf8'))['daily_gift'])
        q.plans.finish_timed()
        self.assertFalse(p.daily_gift.isChecked())

    def test_invalid_timer_authorization_is_not_truthy(self):
        q, p = self.q, self.p
        p.daily_gift.setChecked(False)
        for value in (1, 'false', None):
            scheduled = dict(q.plans.temporary(), daily_gift=value)
            with self.assertRaises(ValueError):
                q.plans.restore_temporary(scheduled)
            self.assertFalse(p.daily_gift.isChecked())
            self.assertIsNone(q.plans.before_timed)
