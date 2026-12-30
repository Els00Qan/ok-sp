"""Stamina spending is bounded by observations, never by a synthetic HUD cap."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from daily import Ledger, Route
from daily_vision import Bill, Plan
from queue_ledger import BY_BALANCE, amounts
from task_plan import Journal, command
from training_goals import TrainingGoals


class DailyBalance(TestCase):
    def test_whole_claims_and_reserve_at_and_above_normal_capacity(self):
        for available,keep,amount,multipliers in (
                (0,0,0,[]),(29,0,0,[]),(30,0,30,[1]),(59,0,30,[1]),
                (60,0,60,[2]),(90,0,90,[2,1]),(240,0,240,[2]*4),
                (300,0,300,[2]*5),(365,0,360,[2]*6),(999,0,990,[2]*16+[1]),
                (240,40,180,[2]*3),(240,180,60,[2]),(240,211,0,[]),
                (275,300,0,[]),(999,999,0,[])):
            with self.subTest(available=available,keep=keep):
                book=Ledger(Plan(budget=BY_BALANCE,reserve=keep,double=True))
                book.cap_to_balance(available)
                self.assertEqual((book.limit,book.left),(amount,amount))
                for i,mult in enumerate(multipliers):
                    bill=Bill(available,30,mult,2)
                    self.assertEqual(book.choice(bill),mult)
                    book.reserve(bill)
                    self.assertEqual(book.settle((30,mult)),i+1<len(multipliers))
                    available-=30*mult
                self.assertEqual((book.confirmed,book.left,book.pending),(amount,0,0))
                self.assertEqual(book.choice(Bill(available,30,1,2)),0)

    def test_no_double_or_extra_claim_on_regeneration(self):
        book=Ledger(Plan(budget=BY_BALANCE,double=False))
        book.cap_to_balance(89)
        book.reserve(Bill(89,30,1,2))
        self.assertTrue(book.settle((30,1)))
        book.cap_to_balance(61)
        self.assertEqual(book.limit,60)
        book.reserve(Bill(61,30,1,2))
        self.assertFalse(book.settle((30,1)))
        self.assertEqual(book.left,0)

    def test_takeover_rechecks_reserve_and_requires_confirmed_receipt(self):
        book=Ledger(Plan(budget=BY_BALANCE,reserve=45))
        for available,mult in ((70,1),(89,2)):
            with self.assertRaises(RuntimeError):book.reserve(Bill(available,30,mult,2))
            self.assertFalse(book.pending)
        book.reserve(Bill(90,30,1,2))
        self.assertEqual((book.limit,book.remaining),(30,60))
        with self.assertRaises(RuntimeError):book.reserve(Bill(90,30,1,2))
        with self.assertRaises(RuntimeError):book.settle((30,2))
        self.assertEqual((book.pending,book.confirmed),(30,0))
        self.assertFalse(book.settle((30,1)))

    def test_unaffordable_list_or_detail_stops_before_travel_or_entry(self):
        route=Route.__new__(Route)
        route.plan=Plan(budget=BY_BALANCE,reserve=30)
        route.book=Ledger(route.plan)
        route.note,route.todo,route.home,route.click,route.leave_detail=(Mock() for _ in range(5))
        route.switching=True
        with patch('daily.nav_target',return_value=((22,40),59)):
            self.assertFalse(route.select())
        route.home.assert_called_once()
        route.at_detail=True
        self.assertFalse(route.enter((route.plan.name,1,30,59)))
        route.leave_detail.assert_called_once()
        route.click.assert_not_called()
        self.assertEqual(route.book.confirmed,0)

    def test_weekly_then_regular_uses_all_whole_claims_and_shared_reserve(self):
        for balance,keep,bosses,regular in ((240,0,3,2),(300,0,3,4),(240,30,3,1),
                                            (106,0,1,1),(59,0,0,1),(60,31,0,0)):
            with self.subTest(balance=balance,keep=keep):
                goals=TrainingGoals(None,None)
                goals.enabled=True
                goals.add_goal('实战锻炼',target=60)
                goals.add_goal('告别与焚毁',target=33,remaining=3)
                plan=goals.apply(Plan(budget=BY_BALANCE,reserve=keep),fallback=('日常筹备','资金筹集'))
                book=Ledger(plan)
                self.assertEqual(plan.name,'告别与焚毁')
                book.cap_to_balance(balance)
                book.check_weekly(3)
                self.assertEqual(book.left,60*bosses)
                for _ in range(bosses):
                    book.reserve(Bill(balance-book.confirmed,60,1,1))
                    book.settle((60,1))
                self.assertEqual(book.advance(),bool(regular))
                if regular:
                    self.assertEqual((book.plan.name,book.left),('实战锻炼',30*regular))
                    self.assertEqual((book.plan.budget,book.plan.reserve),(BY_BALANCE,keep))

    def test_invalid_settings_and_unknown_balances_are_never_permissions(self):
        for value in (False,True,1.0,None,-1,1000,'90'):
            with self.assertRaises(ValueError):Plan(budget=BY_BALANCE,reserve=value)
            with self.assertRaises(RuntimeError):Ledger(Plan(budget=BY_BALANCE)).cap_to_balance(value)
        for value in (0,90,210):
            with self.assertRaises(ValueError):Plan(budget=value,reserve=10)
        for value in ('balance','240','300','-1'):
            with self.assertRaises(ValueError):command(['-t','1','--budget',value])
        for task,res in [('daily','leisure'),('daily','item'),('hotel','energy')]:
            with self.assertRaises(ValueError):amounts({res:BY_BALANCE},task,caps=True)
        with self.assertRaises(ValueError):amounts({'energy':BY_BALANCE},'daily')
        book=Ledger(Plan(budget=210))
        book.cap_to_balance(365)
        self.assertEqual(book.left,210)

    def test_queue_round_trip_keeps_real_debits_and_blocks_replay(self):
        folder=Path(self.enterContext(TemporaryDirectory()))
        journal=Journal(folder)
        journal.begin('daily',daily_budget=BY_BALANCE)
        self.assertEqual(journal.dispatch(),'daily')
        caps={'energy':BY_BALANCE}
        ledger=journal.accounts.open('daily',caps)
        for _ in range(5):
            ledger.reserve('energy',60)
            ledger.commit('energy',60)
        ledger.reserve('energy',30)
        restored=Journal(folder)
        self.assertFalse(restored.blocked)
        self.assertEqual(restored.single_daily['budget'],BY_BALANCE)
        self.assertEqual(restored.accounts.pending,('daily','energy',30))
        self.assertEqual(restored.accounts.rows['daily']['spent']['energy'],300)
        self.assertTrue(restored.has_spending)
        self.assertIn('按余额',restored.accounts.report({'daily':'每日任务'}))
        with self.assertRaisesRegex(ValueError,'请先核对上次消费'):
            restored.accounts.open('daily',caps)
        restored.accounts.settle(True)
        resumed=restored.accounts.open('daily',caps)
        self.assertEqual(resumed.spent('energy'),330)
        with self.assertRaises(RuntimeError):resumed.reserve('energy',30)
