"""Daily target selection, settings migration and offline queue dispatch."""
import gc
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QScrollArea
import app
import i18n
from queue_ledger import BY_BALANCE
from task_plan import Journal, command
from training_goals import TrainingGoals


class InlineTraining(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=app.QApplication.instance() or app.QApplication([])

    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.settings=self.folder/'settings-standard.json'
        self.enterContext(patch('app.CONFIG',self.folder))
        self.enterContext(patch('app.Worker.loop'))
        self.enterContext(patch('app.locate',return_value=0))
        self.enterContext(patch('automation_ui.locate',return_value=0))
        self.addCleanup(i18n.set_language,'zh_CN')
        self.panel=None
        self.addCleanup(self.dispose)

    def dispose(self):
        if self.panel is not None:
            self.panel.close()
            self.panel.deleteLater()
            QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
            self.panel=None

    def open(self,settings=None):
        self.dispose()
        gc.collect()
        if settings is not None:self.settings.write_text(json.dumps(settings),encoding='utf8')
        self.panel=p=app.Panel()
        p.timer.stop()
        p.window_monitor.stop()
        self.start=self.enterContext(patch.object(p.daily,'begin',return_value=True))
        p.tasks.select('daily')
        return p,p.suite.goals

    def test_goals_open_inline_and_restore_fixed_target_across_restart(self):
        p,g=self.open()
        page=p.tasks.pages['daily']
        self.assertNotIn('training',p.pages)
        self.assertEqual(len(page.findChildren(QScrollArea)),1)
        self.assertFalse(p.daily_spend.isChecked())
        self.assertEqual(p.daily_limit(),0)
        self.assertTrue(p.daily_by_balance.isChecked())
        self.assertEqual(p.daily_reserve.value(),0)
        p.daily_group.setCurrentIndex(p.daily_group.findData('行装整顿'))
        p.daily_name.setCurrentIndex(p.daily_name.findData('滚石的炮火'))
        p.daily_group.setCurrentIndex(p.daily_group.findData('培养目标'))
        self.assertEqual(g.source,'game')
        self.assertTrue(g.read_game.isVisibleTo(page))
        self.assertFalse(g.manual.isVisibleTo(page) or p.daily_name.isVisibleTo(page))
        self.assertFalse(p.daily_fallback.isVisibleTo(page))
        self.assertEqual(p.daily_limit(),0)
        g.read_game.click()
        self.assertEqual(p.worker.probe,'game_goals')
        self.start.assert_not_called()
        p.worker.inventory_scanning=p.worker.goal_scanning=False
        p.worker.probe=''
        p.daily_spend.setChecked(True)
        p.daily_reserve.setValue(40)
        p,g=self.open()
        self.assertEqual((p.daily_group.currentData(),g.source),('培养目标','game'))
        self.assertEqual(p.fixed_daily_target(),('行装整顿','滚石的炮火'))
        self.assertEqual((p.daily_limit(),p.daily_reserve.value()),(BY_BALANCE,40))
        p.start_daily()
        plan=self.start.call_args.args[0]
        self.assertEqual((plan.budget,plan.reserve),(BY_BALANCE,40))
        self.assertTrue(plan.training.game_goals)
        self.assertFalse(plan.training.fallback)
        self.assertFalse(g.page.isEnabled() or p.daily_group.isEnabled())
        self.assertNotIn('990',p.daily_fee.text())

    def test_manual_targets_and_stock_survive_selection_and_language_changes(self):
        p,g=self.open()
        page=p.tasks.pages['daily']
        g.add_goal('告别与焚毁',target=36,actual=3,remaining=3)
        p.daily_group.setCurrentIndex(p.daily_group.findData('培养目标'))
        self.assertEqual(g.source,'manual')
        self.assertTrue(g.manual.isVisibleTo(page) and p.daily_fallback.isVisibleTo(page))
        p.daily_fallback.setCurrentIndex(p.daily_fallback.findData('资金筹集'))
        self.assertEqual(p.fixed_daily_target(),('日常筹备','资金筹集'))
        g.game_toggle.setChecked(True)
        p.daily_spend.setChecked(True)
        for code in ('en_US','zh_CN'):
            p.language_selector.setCurrentIndex(p.language_selector.keys.index(code))
            self.assertEqual(p.daily_group.currentData(),'培养目标')
            self.assertEqual(g.source,'game')
            if code=='en_US':
                self.assertNotRegex(p.daily_fee.text(),r'[\u4e00-\u9fff]')
                self.assertEqual(p.daily_group.currentText(),'Training Goals')
        p.daily_group.setCurrentIndex(p.daily_group.findData('日常筹备'))
        self.assertTrue(p.daily_name.isVisibleTo(page))
        self.assertFalse(g.page.isVisibleTo(page))
        self.assertEqual((g.source,p.daily_name.currentData()),('fixed','资金筹集'))
        p.daily_group.setCurrentIndex(p.daily_group.findData('培养目标'))
        self.assertEqual(g.source,'game')
        g.game_toggle.setChecked(False)
        saved=TrainingGoals(None,g.folder)
        self.assertEqual(saved.source,'manual')
        self.assertEqual((saved.goals[0].target,saved.goals[0].actual,saved.goals[0].remaining),(36,3,3))
        p.tasks.reset['daily'].click()
        self.assertFalse(g.enabled or p.daily_spend.isChecked())
        self.assertEqual(p.daily_reserve.value(),0)
        self.assertTrue(p.daily_by_balance.isChecked())
        self.assertEqual(len(TrainingGoals(None,g.folder).goals),1)

    def test_failed_goal_write_reverts_selector_even_with_spending_enabled(self):
        p,g=self.open()
        p.daily_spend.setChecked(True)
        with patch('training_goals.atomic_write_text',side_effect=OSError):
            p.daily_group.setCurrentIndex(p.daily_group.findData('培养目标'))
        self.assertEqual(p.daily_group.currentData(),'日常筹备')
        self.assertFalse(g.enabled or g.game_goals)
        self.start.assert_not_called()

    def test_mode_and_reserve_round_trip_without_copying_inventory_or_granting_spend(self):
        p,g=self.open()
        tools=p.suite.plans
        p.daily_spend.setChecked(True)
        p.daily_reserve.setValue(42)
        fixed=tools.snapshot()
        p.daily_group.setCurrentIndex(p.daily_group.findData('培养目标'))
        g.add_goal('凝结实验',target=89,actual=24)
        game=tools.snapshot()
        self.assertEqual(game['daily_source'],'game')
        self.assertNotIn('goals',game)
        self.assertNotIn('actual',json.dumps(game))
        g.game_toggle.setChecked(False)
        manual=tools.snapshot()
        p.daily_reserve.setValue(0)
        for data,source in ((fixed,'fixed'),(game,'game'),(manual,'manual')):
            tools.activate(data)
            self.assertEqual(g.source,source)
            self.assertFalse(p.daily_spend.isChecked())
            self.assertEqual((p.daily_reserve.value(),g.goals[0].actual),(42,24))
        with self.assertRaises(ValueError):tools.check(dict(manual,daily_source='unknown'))
        legacy=tools.snapshot()
        del legacy['daily_source']
        for key in ('daily_by_balance','daily_reserve'):del legacy['widgets'][key]
        legacy['budget']=90
        legacy['widgets']['daily_spend']=True
        tools.activate(legacy,restore=True)
        self.assertEqual(g.source,'manual')
        self.assertEqual(p.daily_limit(),90)
        self.assertNotIn('daily_by_balance',legacy['widgets'])

    def test_manager_freezes_reserve_and_explicit_budget_including_zero_wins(self):
        p,g=self.open()
        p.daily_spend.setChecked(True)
        p.daily_reserve.setValue(41)
        p.manager_daily_budget.setChecked(True)
        q=p.suite
        args=q.resolve_command(command('-t 1 -e'.split()))
        p.daily_reserve.setValue(0)
        self.assertEqual((args.budget,args.daily_reserve),(BY_BALANCE,41))
        q.command(args)
        plan=self.start.call_args.args[0]
        self.assertEqual((plan.budget,plan.reserve,q.ledger.caps['energy']),(BY_BALANCE,41,BY_BALANCE))
        self.assertFalse(plan.coffee or plan.consumable)
        disk=Journal(q.j.path.parent)
        self.assertFalse(disk.blocked)
        self.assertTrue(disk.has_spending)
        self.assertIn('预算授权',q.recovery_hint())
        p.entry_done('日常结束 · 共领奖 0 次')
        p.daily_reserve.setValue(90)
        for budget in (60,0):
            q.command(command(f'-t 1 -e --budget {budget}'.split()))
            plan=self.start.call_args.args[0]
            self.assertEqual((plan.budget,plan.reserve),(budget,0))
            p.entry_done('日常结束 · 共领奖 0 次')

    def test_legacy_settings_and_invalid_reserve_never_increase_manager_authority(self):
        p,_=self.open(dict(daily_spend=True,manager_daily_budget=True,daily_budget=210))
        self.assertFalse(p.daily_by_balance.isChecked())
        self.assertEqual(p.suite.resolve_command(command('-t 1 -e'.split())).budget,210)
        for value in (-1,1000,False,'10'):
            p,_=self.open(dict(daily_by_balance=True,daily_spend=True,manager_daily_budget=True,daily_reserve=value))
            self.assertFalse(p.daily_spend.isChecked() or p.manager_daily_budget.isChecked())
            self.assertEqual(p.suite.resolve_command(command('-t 1 -e'.split())).budget,0)

    def pending_daily(self):
        # Legacy receipt from an interrupted double claim on a fixed stage.
        p,g=self.open()
        p.daily_group.setCurrentIndex(p.daily_group.findData('潜质探索'))
        p.daily_name.setCurrentIndex(p.daily_name.findData('燃烧实验'))
        p.daily_launch.setChecked(True)
        p.daily_rewards.setChecked(True)
        p.daily_spend.setChecked(True)
        p.daily_by_balance.setChecked(False)
        p.daily_budget.setValue(210)
        p.manager_daily_budget.setChecked(True)
        g.path.parent.mkdir(parents=True,exist_ok=True)
        g.path.write_text(json.dumps(dict(enabled=False,last_spent=120,pending=60,
                                          breakdown='固定副本 燃烧实验 120 点')),encoding='utf8')
        g.load()
        return p,g

    def test_pending_fixed_claim_visible_after_restart_and_restores_original_cap(self):
        self.pending_daily()
        p,g=self.open()
        page=p.tasks.pages['daily']
        self.assertEqual((g.source,p.fixed_daily_target()),('fixed',('潜质探索','燃烧实验')))
        self.assertFalse(g.page.isVisibleTo(page))
        self.assertTrue(g.needs_button.isVisibleTo(page) and g.needs_button.isEnabled())
        self.assertIn('上次领奖结果未确认',g.review_title.text())
        self.assertIn('60 点体力待核对',g.review_amount.text())
        self.assertIn('已确认消耗 120 点',g.review_amount.text())
        self.assertNotIn('210',g.review_amount.text())
        p.daily_spend.setChecked(False)
        self.assertTrue(g.needs_button.isVisibleTo(page))
        p.daily_spend.setChecked(True)
        g.needs_button.click()
        self.start.assert_not_called()
        self.assertFalse(g.review_card.isVisibleTo(page))
        saved=TrainingGoals(None,g.folder)
        self.assertEqual((saved.pending,saved.needs_recheck,saved.last_spent),(0,False,120))
        self.assertEqual(p.daily_limit(),210)
        p.start_daily()
        plan=self.start.call_args.args[0]
        self.assertEqual((plan.budget,plan.name,plan.training),(210,'燃烧实验',None))
        p.entry_done('模拟结束')

    def test_review_blocks_manual_run_until_confirmed_and_stays_during_run(self):
        p,g=self.pending_daily()
        with patch.object(p,'entry_note') as note:p.start_daily()
        self.assertEqual(self.start.call_args.args[0].budget,0)
        self.assertTrue(any('60 点体力待核对' in c.args[0] and '已核对库存' in c.args[0]
                            for c in note.call_args_list))
        self.assertTrue(g.needs_button.isVisibleTo(p.tasks.pages['daily']))
        self.assertFalse(g.needs_button.isEnabled())
        g.needs_button.click()
        self.assertEqual(TrainingGoals(None,g.folder).pending,60)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertTrue(g.needs_button.isEnabled())
        self.assertTrue(g.needs_recheck)

    def test_switching_sources_does_not_clear_review_or_change_balance_reserve(self):
        p,g=self.pending_daily()
        p.daily_by_balance.setChecked(True)
        p.daily_reserve.setValue(37)
        page=p.tasks.pages['daily']
        for target in ('培养目标','潜质探索','培养目标'):
            p.daily_group.setCurrentIndex(p.daily_group.findData(target))
            if target=='培养目标':g.game_toggle.setChecked(not g.game_goals)
            self.assertTrue(g.needs_button.isVisibleTo(page))
            self.assertEqual([b for b in page.findChildren(type(g.needs_button))
                              if b.text()=='已核对库存' and b.isVisibleTo(page)],[g.needs_button])
            self.assertEqual((g.pending,g.last_spent),(60,120))
        p.daily_group.setCurrentIndex(p.daily_group.findData('潜质探索'))
        g.needs_button.click()
        self.start.assert_not_called()
        p.start_daily()
        plan=self.start.call_args.args[0]
        self.assertEqual((plan.budget,plan.reserve),(BY_BALANCE,37))
        p.entry_done('模拟结束')

    def test_failed_review_save_keeps_warning_and_cost_and_allows_retry(self):
        p,g=self.pending_daily()
        with patch('training_goals.atomic_write_text',side_effect=OSError):
            g.needs_button.click()
        self.assertTrue(g.review_error.isVisibleTo(p.tasks.pages['daily']))
        self.assertTrue(g.review_card.isAncestorOf(g.review_error))
        self.assertEqual((g.pending,TrainingGoals(None,g.folder).pending),(60,60))
        self.assertIn('60 点体力待核对',g.review_amount.text())
        self.assertTrue(g.needs_button.isEnabled() and g.needs_recheck)
        g.needs_button.click()
        self.assertFalse(g.needs_recheck or g.review_error.isVisibleTo(p.tasks.pages['daily']))
        self.start.assert_not_called()

    def test_pending_manager_and_training_only_keep_reason_and_amount(self):
        p,g=self.pending_daily()
        q=p.suite
        for control in (p.daily_launch,p.daily_rewards,p.daily_estate):control.setChecked(False)
        with patch.object(p,'entry_note') as note:p.start_daily()
        self.start.assert_not_called()
        self.assertIn('60 点体力待核对',note.call_args.args[0])
        args=q.resolve_command(command('-t 1 -e'.split()))
        self.assertEqual(args.budget,210)
        self.assertIn('60 点体力待核对',q.command_problem(args))
        p.daily_rewards.setChecked(True)
        with patch.object(p,'entry_note') as note:q.command(args)
        self.assertEqual(self.start.call_args.args[0].budget,0)
        self.assertTrue(any('上次领奖结果未确认' in c.args[0] for c in note.call_args_list))
        self.assertEqual(TrainingGoals(None,g.folder).pending,60)
        p.entry_done('日常结束 · 共领奖 0 次')

    def test_review_amount_unknown_does_not_invent_a_charge_and_translates_live(self):
        p,g=self.pending_daily()
        i18n.set_language('en_US')
        self.assertIn('60 Energy pending review',g.review_amount.text())
        self.assertIn('120 Energy spent',g.review_amount.text())
        self.assertIn('Stock Verified',g.needs_button.text())
        self.assertNotRegex(i18n.translate_event(g.review_notice()),r'[\u4e00-\u9fff]')
        g.path.write_text('{"needs_recheck":true}',encoding='utf8')
        g.load()
        self.assertTrue(g.needs_button.isVisibleTo(p.tasks.pages['daily']))
        self.assertNotRegex(g.review_amount.text(),r'\d')
        i18n.set_language('zh_CN')
        self.assertIn('账单未核实',g.review_title.text())
        self.assertEqual(g.review_amount.text(),'待核对金额未知')
        self.assertNotIn('0 点',g.review_notice())

    def test_stock_only_review_uses_verified_spend_without_pending_charge(self):
        p,g=self.open()
        g.add_goal('实战锻炼',target=4,actual=0,drop=1)
        p.daily_group.setCurrentIndex(p.daily_group.findData('培养目标'))
        p.daily_spend.setChecked(True)
        p.daily_by_balance.setChecked(False)
        p.start_daily()
        p.daily.book.confirmed=30
        p.entry_done('日常结束 · 共领奖 1 次')
        self.assertTrue(g.review_card.isVisibleTo(p.tasks.pages['daily']))
        self.assertIn('库存未核实',g.review_title.text())
        self.assertEqual(g.review_amount.text(),'已确认消耗 30 点')
        self.assertNotIn('点体力待核对',g.review_notice())
        saved=TrainingGoals(None,g.folder)
        self.assertEqual(saved.review_details(),g.review_details())
