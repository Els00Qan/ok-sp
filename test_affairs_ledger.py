"""Offline queue debit and interruption tests for coffee and Red Vine."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from affairs import Affairs,Bill,LeisureLedgerError,Plan
from coffee import Coffee
from queue_ledger import Accounts
from resilience import should_retry
from test_vine_takeover import Run,screen
from vine import VinePlan


class TestAffairsLedger(unittest.TestCase):
    def ledger(self,key,cap=0):
        self.journal=SimpleNamespace(active=key,blocked=False,save=Mock())
        self.book=Accounts(self.journal)
        return self.book.open(key,{'leisure':cap})

    def cafe(self,plan,cap=0):
        task=Affairs(Mock(),Mock(),Mock(),plan,Mock())
        task.ledger=self.ledger('daily' if plan.exact_ten else 'coffee',cap)
        task.read_bill=Mock(return_value=Bill(42,5,5,10,10000,True))
        return task

    def test_coffee_receipt_precedes_commit_and_exit(self):
        for exact in (True,False):
            with self.subTest(exact=exact):
                t=self.cafe(Plan('peak',1,10,exact_ten=exact),10)
                t.bridge.grab.return_value=screen()
                events=[]
                def click(_,x,y):
                    events.append((x,t.ledger.pending,t.ledger.spent('leisure'),t.ledger.rounds))
                with patch('affairs.click720',click),patch('affairs.screen_name',return_value='receipt'), \
                     patch('affairs.balance',return_value=32),patch('affairs.digits',return_value='10000'):
                    self.assertEqual(t.collect(),32)
                self.assertEqual(events,[(864,('leisure',10),0,0),(469,None,10,0 if exact else 1)])

    def test_old_coffee_claim_is_neither_paid_nor_discarded_on_queue_entry(self):
        for budget in (0,20):
            for stage in ('score','claim','skip_pending'):
                t=self.cafe(Plan('daily',2,budget),budget)
                t.wait=Mock(return_value=(stage,None))
                t.open_service=Mock()
                with self.assertRaises(LeisureLedgerError):t.run()
                t.open_service.assert_not_called()
                t.read_bill.assert_not_called()
                self.assertIsNone(t.ledger.pending)

    def test_no_click_when_queue_disallows_payment(self):
        t=self.cafe(Plan('peak',1,10))
        with patch('affairs.click720') as click,self.assertRaises(RuntimeError) as exc:
            t.collect()
        click.assert_not_called()
        self.assertFalse(should_retry(exc.exception))
        self.assertIsNone(t.ledger.pending)

    def test_daily_without_queue_does_not_repeat_unverified_exact_ten(self):
        t=self.cafe(Plan('peak',1,10,exact_ten=True))
        t.ledger=None
        t.pay_and_verify=Mock(side_effect=TimeoutError('receipt'))
        with self.assertRaises(RuntimeError) as exc:t.collect()
        self.assertFalse(should_retry(exc.exception))
        t.pay_and_verify.assert_called_once()

    def test_worker_passes_ledger_and_stops_immediately_on_uncertain_charge(self):
        for key,engine,plan in (('coffee','Affairs',Plan('daily',1,20)),
                                ('vine','Vine',VinePlan(rounds=1,claim=True,budget=5))):
            with self.subTest(key=key):
                job=Coffee()
                ledger=job.ledger=self.ledger(key,20)
                with patch('coffee.pythoncom'),patch('coffee.locate',return_value=123), \
                     patch('coffee.read_only',return_value=False),patch('coffee.Bridge'), \
                     patch('coffee.core.load_config'),patch('coffee.CafeBot'),patch('coffee.Vision'), \
                     patch('coffee.'+engine) as ctor,patch('coffee.resilience.wait_for_retry') as retry:
                    ctor.return_value.run.side_effect=LeisureLedgerError('receipt')
                    job.run(True,plan)
                    self.assertIs(ctor.return_value.ledger,ledger)
                    self.assertIsNone(job.ledger)
                    retry.assert_not_called()
                    ctor.return_value.run.assert_called_once()

    def test_coffee_receipt_unknown_or_commit_failed_keeps_pending(self):
        for failed_commit in (True,False):
            with self.subTest(commit=failed_commit):
                t=self.cafe(Plan('peak',1,10),10)
                if failed_commit:
                    self.journal.save.side_effect=[None,OSError('disk')]
                    t.pay_and_verify=Mock(return_value=32)
                else:t.pay_and_verify=Mock(side_effect=TimeoutError('receipt'))
                for _ in range(2):
                    with self.assertRaises(RuntimeError) as exc:t.collect()
                    self.assertFalse(should_retry(exc.exception))
                    self.assertEqual(t.ledger.pending,('leisure',10))
                    self.assertEqual((t.ledger.rounds,t.ledger.spent('leisure')),(0,0))
                t.pay_and_verify.assert_called_once()

    def test_unpaid_coffee_resumes_remaining_round_only(self):
        t=self.cafe(Plan('daily',3,0))
        t.ledger.checkpoint('完成第2局')
        t.enter=Mock(return_value='daily')
        t.finish_session=Mock(return_value=('claim',None))
        t.run()
        self.assertEqual((t.done,t.ledger.rounds,t.ledger.spent('leisure')),(3,3,0))
        t.run()
        t.enter.assert_called_once()
        t.finish_session.assert_called_once()
        t.read_bill.assert_not_called()

    def test_reopened_coffee_account_keeps_paid_rounds_but_adds_no_charge(self):
        t=self.cafe(Plan('peak',2,0),10)
        t.ledger.reserve('leisure',10)
        t.ledger.commit('leisure',10)
        t.ledger.checkpoint('完成第1局')
        t.ledger=self.book.open('coffee',{'leisure':0})
        t.enter=Mock(return_value='peak')
        t.finish_session=Mock(return_value=('claim',None))
        self.assertIn('累计消耗 10 点',t.run())
        self.assertEqual((t.ledger.rounds,t.ledger.spent('leisure')),(2,10))
        t.read_bill.assert_not_called()

    def test_coffee_failures_count_toward_limit(self):
        t=self.cafe(Plan('daily',1,0))
        t.enter=Mock(return_value='daily')
        t.wait=Mock(return_value=('failed',None))
        t.run()
        self.assertEqual((t.ledger.rounds,t.failures,t.ledger.pending),(1,1,None))

    def test_coffee_checkpoint_failure_does_not_begin_next_round(self):
        t=self.cafe(Plan('daily',2,0))
        t.enter=Mock(return_value='daily')
        t.finish_session=Mock(return_value=('claim',None))
        t.replay=Mock()
        self.journal.save.side_effect=OSError('disk')
        with self.assertRaises(RuntimeError) as exc:t.run()
        self.assertFalse(should_retry(exc.exception))
        t.replay.assert_not_called()

    def test_vine_wins_and_losses_reserve_actual_shares(self):
        for failed in (True,False):
            with self.subTest(failed=failed):
                page=(screen('loss','loss_again','loss_reward','chest') if failed else
                      screen('success','chest','claim','skip'))
                paid=screen('loss' if failed else 'success','received','retry','leave')
                t=Run(page,paid,screen(),claim=True,budget=10)
                t.ledger=self.ledger('vine',10)
                t.v.words.return_value=[('10000',0,0)]
                before=[]
                click=t.click
                def record(*args):
                    before.append(t.ledger.pending)
                    click(*args)
                t.click=record
                with patch('vine.bill',return_value=(2,6,30)),patch('vine.balance',return_value=20):
                    t.run()
                self.assertEqual(before[0],('leisure',10))
                self.assertEqual((t.ledger.pending,t.ledger.spent('leisure'),t.ledger.rounds),(None,10,1))

    def test_wrong_vine_balance_keeps_pending(self):
        t=Run(screen('success','chest','claim','skip'),screen('success','received','retry','leave'),
              claim=True,budget=5)
        t.ledger=self.ledger('vine',5)
        t.v.words.return_value=[('5000',0,0)]
        with patch('vine.bill',return_value=(1,6,30)),patch('vine.balance',return_value=30), \
             self.assertRaises(RuntimeError) as exc:t.run()
        self.assertFalse(should_retry(exc.exception))
        self.assertEqual((t.ledger.pending,t.ledger.rounds,t.ledger.spent('leisure')),(('leisure',5),0,0))
        self.assertEqual(t.clicks,[(808,659)])
        self.assertIsNone(t.b.payment_check)

    def test_vine_resumes_by_attempts_including_losses(self):
        t=Run(screen('loss','loss_info','loss_continue'),rounds=3)
        t.ledger=self.ledger('vine')
        t.ledger.checkpoint('完成第2局')
        t.run()
        self.assertEqual((t.ledger.rounds,t.started,t.done,t.spent),(3,3,0,0))
        t.wait=Mock()
        t.run()
        t.wait.assert_not_called()
        self.assertFalse(t.clicks)

    def test_vine_no_second_click_after_budget_spent(self):
        t=Run(screen('success','chest','claim','skip'),claim=True,budget=10)
        t.ledger=self.ledger('vine',10)
        t.ledger.reserve('leisure',10)
        t.ledger.commit('leisure',10)
        t.ledger.checkpoint('完成第1局')
        self.assertIn('已用完体力预算',t.run())
        self.assertEqual((t.started,t.spent,t.clicks),(1,10,[]))
