"""Budget and daily route tests. No game input."""
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from daily import Daily, Ledger, Route
from daily_vision import Plan, Bill, GROUPS, ALL_NAMES


class Budgets(unittest.TestCase):
    def test_group_validation(self):
        self.assertEqual([len(t) for t in GROUPS.values()],[3,7,8,6,2])
        self.assertEqual(len(set(ALL_NAMES)),26)
        self.assertEqual(Plan().budget,0)
        for p in (dict(name='燃烧实验'),dict(tier=7),dict(budget=-1),dict(budget=270),
                  dict(budget=40),dict(launch=False,rewards=False),
                  dict(group='重案回顾',name='永恒与瞬息',budget=30)):
            with self.assertRaises(ValueError):Plan(**p)

    def test_budget_remainder_and_extra_one_point(self):
        l=Ledger(Plan(budget=90))
        l.reserve(Bill(179,30,2,2))
        self.assertEqual(l.left,30)
        with self.assertRaises(RuntimeError):l.reserve(Bill(179,30,2,2))
        with self.assertRaises(RuntimeError):l.settle((30,1))
        self.assertEqual(l.pending,60)
        self.assertTrue(l.settle((30,2)))
        with self.assertRaises(RuntimeError):l.choice(Bill(179,30,2,2))
        with self.assertRaises(RuntimeError):l.reserve(Bill(119,30,2,2))
        l.reserve(Bill(120,30,1,2))
        self.assertFalse(l.settle((30,1)))
        self.assertEqual((l.left,l.pending,l.confirmed),(0,0,90))
        with self.assertRaises(RuntimeError):l.settle((30,1))

    def test_low_balance_wrong_price_no_double(self):
        l=Ledger(Plan(budget=120,double=False))
        self.assertEqual(l.choice(Bill(140,30,2,2)),1)
        self.assertEqual(l.choice(Bill(29,30,2,2)),0)
        with self.assertRaises(RuntimeError):l.reserve(Bill(29,30,1,2))
        with self.assertRaises(RuntimeError):l.choice(Bill(140,60,1,2))
        l=Ledger(Plan(group='重案回顾',name='永恒与瞬息',budget=120))
        self.assertEqual(l.choice(Bill(121,60,1,2)),2)
        self.assertEqual(l.choice(Bill(90,60,2,2)),1)
        self.assertEqual(Ledger(Plan()).choice(Bill(240,30,2,2)),0)

    def test_no_retry_after_timeout(self):
        r=Route.__new__(Route)
        r.reader=None
        r.note=Mock()
        r.book=Ledger(Plan(budget=120))
        r.click=Mock()
        b=Bill(119,30,2,2)
        r.stable=Mock(side_effect=[b,RuntimeError('timeout'),b])
        for _ in range(2):
            with self.assertRaises(RuntimeError):r.payout()
        r.click.assert_called_once_with(754,510)
        self.assertIn('60 点待核对',r.book.summary())

    def test_daily_auto_combat_default(self):
        r=Mock(plan=Plan(budget=60),h=1,shape=(720,1280))
        self.assertTrue(r.plan.auto_combat)
        with patch('daily.Guard') as guard,patch('daily.dv.prompt',return_value=True):
            guard.return_value.observe.side_effect=[
                ('战斗中',(),''),('战斗中',(),''),('黄光',(),'guard'),('红光',(),'dodge'),None,None]
            Route.battle(r)
        self.assertEqual(r.attack.update.call_count,2)
        r.attack.update.assert_called_with(r.h,False,r.valid,r.shape)
        self.assertEqual([c.args[0] for c in r.send.call_args_list],['guard','dodge','F'])
        self.assertTrue(r.attack.release.called)

    def test_daily_background_only_during_combat(self):
        self.assertFalse(Plan().combat_background)
        r=Mock(plan=Plan(budget=60,combat_background=True),h=1,shape=(720,1280),stamp=0)
        with patch('daily.Guard') as guard,patch('daily.dv.prompt',return_value=True) as prompt, \
             patch('daily.clock',return_value=0),patch('daily.w') as window,patch('daily.background_input') as bg:
            window.GetForegroundWindow.side_effect=[2,2,2,2,2,1,1,1]
            guard.return_value.observe.side_effect=[
                ('战斗中',(),''),('战斗中',(),''),('黄光',(),'guard'),None,None,None]
            Route.battle(r)
        self.assertEqual(prompt.call_count,2)
        self.assertEqual(r.attack.update.call_count,2)
        self.assertTrue(all(c.args[1] for c in r.attack.update.call_args_list))
        self.assertEqual(bg.call_args.args[1],'guard')
        r.send.assert_called_once_with('F')

    def test_manual_combat_skips_setup_and_inputs(self):
        plan=Plan(budget=60,auto_combat=False)
        r=Mock(plan=plan,free=0,book=Ledger(plan))
        r.payout.return_value=False
        r.battle.side_effect=lambda:Route.battle(r)
        with patch('daily.Guard') as guard,patch('daily.active',side_effect=[True,True,False,False]), \
             patch('daily.dv.prompt',return_value=True):
            Route.execute(r)
        guard.assert_not_called()
        r.setup.assert_not_called()
        r.attack.update.assert_not_called()
        r.send.assert_called_once_with('F')
        r.payout.assert_called_once()
        r.gifts.assert_called_once()

    def test_no_spend_default_route(self):
        r=Mock(plan=Plan(),free=0,book=Ledger(Plan()))
        Route.execute(r)
        r.events.assert_not_called()
        r.stages.assert_called_once()
        r.gifts.assert_called_once()
        r.battle_pass.assert_called_once()
        r.setup.assert_not_called()
        r.select.assert_not_called()
        r.battle.assert_not_called()
        r.payout.assert_not_called()
        r.attack.release.assert_called_once()
        r.cam.close.assert_called_once()

    def test_order_and_cleanup(self):
        r=Mock(plan=Plan(budget=90),free=0,book=Ledger(Plan(budget=90)))
        r.payout.side_effect=[True,False]
        Route.execute(r)
        self.assertEqual([c[0] for c in r.mock_calls if c[0] not in ('home','page','book.summary')],
                         ['gifts','setup','select','enter','battle','payout','battle','payout',
                          'battle_pass','stages','attack.release','cam.close'])
        r.payout.side_effect=[False]
        r.stages.side_effect=RuntimeError('unknown')
        with self.assertRaises(RuntimeError):Route.execute(r)
        self.assertEqual(r.attack.release.call_count,2)

    def test_launch_only(self):
        d=Daily()
        d.plan=Plan(rewards=False)
        self.assertTrue(d.plan.launch_only)
        with patch('entry.Entry.loop',return_value='已进入大世界 · 任务完成') as run,patch('daily.locate') as locate:
            self.assertIn('已进入大世界',d.loop('',None))
            run.assert_called_once()
            locate.assert_not_called()

    def test_rewards_only_and_spend_only(self):
        for claim in (True,False):
            plan=Plan(launch=False,rewards=claim,budget=0 if claim else 30)
            r=Mock(plan=plan,free=0,book=Ledger(plan))
            r.select.return_value=False
            Route.execute(r)
            self.assertEqual([c[0] for c in r.method_calls if c[0] in ('events','stages','gifts','battle_pass')],
                             ['gifts','battle_pass','stages'] if claim else [])
            self.assertEqual(r.select.called,not claim)

    def test_no_fallthrough_login(self):
        d=Daily()
        with patch('entry.Entry.loop',return_value='验证'),patch('daily.locate') as locate:
            self.assertEqual(d.loop('',None),'验证')
            locate.assert_not_called()
