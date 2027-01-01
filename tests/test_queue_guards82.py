"""QA82 offline regressions for legacy vine caps, gift review guards and vine handoff."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from plan_tools import migrate_coffee
from queue_ledger import GIFT_SKIPPED
from task_plan import Journal
from tests import test_task_plan
from tests import test_vine_handoff


class LegacyVineMigration(TestCase):
    def test_capped_plan_with_zero_rounds_cannot_authorize_full_balance(self):
        for rounds in (0, 1, 2):
            with self.subTest(rounds=rounds):
                data=dict(vine_budget=30,vine_claim=True,vine_rounds=rounds,
                          vine_mode="repeat",vine_strategy="growth")
                migrated=migrate_coffee(data)
                self.assertIs(migrated["vine_claim"],False)
                self.assertNotIn("vine_budget",migrated)
                self.assertEqual(migrated["vine_rounds"],rounds)
                self.assertEqual(migrated["vine_mode"],"repeat")
                # Migration never mutates the caller's saved widget mapping.
                self.assertEqual(data["vine_budget"],30)
                self.assertIs(data["vine_claim"],True)

    def test_legacy_fixed_cap_still_rejects_invalid_values(self):
        for bad in (dict(vine_budget=4,vine_claim=True,vine_rounds=0),
                    dict(vine_budget=30,vine_claim=1,vine_rounds=0),
                    dict(vine_budget=True,vine_claim=True,vine_rounds=0)):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                migrate_coffee(bad)


class GiftAdvanceGuard(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))

    def pending_daily(self,name="queue"):
        j=Journal(self.root/name)
        j.order=["daily"]
        j.begin()
        j.dispatch()
        ledger=j.accounts.open("daily",{"energy":0})
        ledger.checkpoint("telegraph")
        ledger.begin_gift()
        return j,ledger

    def test_gift_review_blocks_automatic_and_skipped_advance(self):
        for skipped in (False,True):
            with self.subTest(skipped=skipped):
                j,_=self.pending_daily("skip" if skipped else "auto")
                self.assertTrue(j.accounts.gift_review)
                with self.assertRaisesRegex(ValueError,"跳过本轮剩余赠礼"):
                    j.advance(skipped=skipped)
                self.assertEqual((j.active,j.pending),("daily",["daily"]))
                self.assertTrue(j.accounts.gift_review)
                self.assertTrue(Journal(j.path.parent).accounts.gift_review)

    def test_explicit_gift_skip_preserves_progress_and_allows_later_advance(self):
        for skipped in (False,True):
            with self.subTest(skipped=skipped):
                j,_=self.pending_daily("explicit-skip" if skipped else "explicit-auto")
                j=Journal(j.path.parent)  # restart releases the active ledger
                j.accounts.skip_remaining_gifts()
                steps=j.accounts.rows["daily"]["steps"]
                self.assertIn(GIFT_SKIPPED,steps)
                self.assertIn("telegraph",steps)
                self.assertFalse(j.accounts.gift_review)
                j.advance(skipped=skipped)
                self.assertFalse(j.active or j.pending)
                self.assertEqual(Journal(j.path.parent).accounts.rows["daily"]["steps"],steps)


class SkipPromptGuard(TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp=test_task_plan.Dispatch.setUp

    def test_skip_prompts_before_recording_and_works_after_explicit_gift_skip(self):
        from PySide6.QtWidgets import QMessageBox
        q=self.q
        q.j.order=["daily"]
        q.j.begin()
        q.j.dispatch()
        ledger=q.j.accounts.open("daily",{"energy":0})
        ledger.checkpoint("telegraph")
        ledger.begin_gift()
        self.assertTrue(q.j.accounts.gift_review)
        q.j.accounts.current=None  # a stopped task releases its handle
        q.show_plan()
        self.assertFalse(q.skip_button.isEnabled() or q.clear_button.isEnabled())
        self.assertIn("跳过本轮剩余赠礼",q.recovery_text.text())
        q.clear()
        self.assertTrue(q.j.accounts.gift_review)
        q.skip()
        self.assertIn("跳过本轮剩余赠礼",q.state.text())
        self.assertEqual((q.j.active,q.j.pending),("daily",["daily"]))
        self.assertTrue(q.j.accounts.gift_review)
        self.assertFalse(any(entry[4]=="跳过" for entry in q.j.cycles.history))
        with patch("automation_ui.QMessageBox.question",return_value=QMessageBox.Yes):
            q.review_gifts()
        self.assertFalse(q.j.accounts.gift_review)
        self.assertIn(GIFT_SKIPPED,q.j.accounts.rows["daily"]["steps"])
        q.skip()
        self.assertFalse(q.j.active or q.j.pending)
        self.assertEqual(q.j.cycles.history[-1][4],"跳过")
        self.assertEqual(Journal(q.j.path.parent).accounts.rows["daily"]["steps"],
                         q.j.accounts.rows["daily"]["steps"])


class VineFailureHandoffGuard(TestCase):
    options = test_vine_handoff.VineHandoff.options
    play = test_vine_handoff.VineHandoff.play

    def setUp(self):
        test_vine_handoff.VineHandoff.setUp(self)
        self.route.job=SimpleNamespace(paused=False)

    def test_paused_handoff_never_discards_vine_failure_rewards(self):
        self.route.job.paused=True
        for img in (self.stats,self.options()):
            with self.assertRaisesRegex(RuntimeError,"保留红藤"):
                self.play(img,skip_vine_loss=True)
        self.route.click.assert_not_called()
        self.route.send.assert_not_called()

    def test_resumed_handoff_never_discards_vine_failure_rewards(self):
        for img in (self.stats,self.options()):
            with self.assertRaisesRegex(RuntimeError,"保留红藤"):
                self.play(img,skip_vine_loss=True,resume_transfer=True)
        self.route.click.assert_not_called()
        self.route.send.assert_not_called()

    def test_pause_revokes_both_observed_and_reviewed_failure_exits(self):
        page=self.options()
        self.assertEqual(self.play(self.stats,page,self.world,skip_vine_loss=True),"world")
        first,second=self.route.click.call_args_list
        self.route.job.paused=True
        self.assertIsNone(first.kwargs["nav_check"](self.stats))
        self.assertIsNone(second.kwargs["nav_check"](page))
        self.assertEqual(first.args[0],640)
        self.assertLess(first.args[1],620)
        self.assertEqual(second.args,(418,659))

    def test_received_receipt_requires_no_abandon_permission_but_rechecks_before_click(self):
        for outcome in ("loss","success"):
            with self.subTest(outcome=outcome):
                self.route.reset_mock()
                receipt=test_vine_handoff.screen(outcome,"received","retry","leave")
                self.assertEqual(self.play(receipt,self.world,resume_transfer=True),"world")
                self.route.click.assert_called_once()
                args=self.route.click.call_args
                self.assertEqual(args.args,(467,659))
                check=args.kwargs.get("nav_check")
                self.assertTrue(callable(check))
                self.assertEqual(check(receipt),args.args)
                self.assertIsNone(check(self.options()))
                self.assertIsNone(check(self.world))

    def test_receipt_replaced_with_unpaid_page_does_not_click(self):
        for outcome in ("loss","success"):
            with self.subTest(outcome=outcome):
                receipt=test_vine_handoff.screen(outcome,"received","retry","leave")
                self.route.frame.side_effect=lambda:self.options()
                with self.assertRaisesRegex(RuntimeError,'红藤.*变化'):
                    self.play(receipt,self.world,skip_vine_loss=True)
                self.route.click.assert_not_called()
                self.route.send.assert_not_called()

    def test_ordinary_handoff_with_explicit_consent_still_exits(self):
        page=self.options()
        self.assertEqual(self.play(self.stats,page,self.world,skip_vine_loss=True),"world")
        self.assertEqual([item.args for item in self.route.click.call_args_list],
                         [(640,594),(418,659)])
        self.route.send.assert_not_called()


if __name__=="__main__":
    import unittest
    unittest.main()
