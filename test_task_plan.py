from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import app
import update_ui
from task_plan import Journal,command,due,success


class Schedule(unittest.TestCase):
    def test_windows_and_restarts(self):
        at=datetime(2026,12,20,18,30)
        with TemporaryDirectory() as folder:
            j=Journal(Path(folder))
            j.mode='每周'
            j.anchor=at
            self.assertFalse(j.scheduled(at-timedelta(minutes=1)))
            self.assertTrue(j.scheduled(at))
            restored=Journal(Path(folder))
            self.assertFalse(restored.scheduled(at+timedelta(seconds=10)))
            self.assertFalse(restored.scheduled(at+timedelta(days=1)))
            self.assertFalse(restored.scheduled(at+timedelta(days=7,minutes=1)))
            self.assertTrue(restored.scheduled(at+timedelta(days=14)))
            self.assertFalse(restored.scheduled(at+timedelta(days=7)))
            self.assertTrue(due('每天',at,at+timedelta(days=2),''))
            self.assertFalse(due('仅一次',at,at+timedelta(days=2),''))

    def test_no_replay_on_relaunch_or_corrupt_file(self):
        with TemporaryDirectory() as folder:
            j=Journal(Path(folder))
            j.order=['daily','vine']
            j.begin()
            self.assertEqual(j.dispatch(),'daily')
            restored=Journal(Path(folder))
            self.assertEqual(restored.active,'daily')
            with self.assertRaises(ValueError):restored.dispatch()
            with self.assertRaises(ValueError):restored.begin()
            restored.advance()
            self.assertEqual(Journal(Path(folder)).dispatch(),'vine')
            j.path.write_text('{',encoding='utf8')
            self.assertTrue(Journal(Path(folder)).blocked)

    def test_commands(self):
        for task in ('daily','coffee','vine','hotel','queue'):
            self.assertEqual(command(['--task',task]).budget,0)
        for args in ('--task=x','--daily --coffee','--task hotel --budget 10','--coffee --coffee-claim',
                     '--task queue --budget 120','--daily --coffee-mode daily','--task vine --budget 7',
                     '--coffee --coffee-rounds=0','--daily --budget=300','--daily --oops'):
            with self.assertRaises(ValueError):command(args.split())
        self.assertEqual(command(['--coffee','--coffee-budget=10','--coffee-claim']).budget,10)
        self.assertFalse(success('vine','竞秘失败 · 已开局 1 次 · 通关 0 次'))
        self.assertFalse(success('daily','已停止'))

    def test_update_channels(self):
        entries=[dict(version=x) for x in ('v0.2.8','v0.2.11','v0.2.12','v0.2.13-beta.1','broken')]
        with patch.object(update_ui.pyappify,'app_version','v0.2.11'):
            self.assertEqual(update_ui.newer_entries(entries),entries[2:3])
            self.assertEqual(update_ui.newer_entries(entries,True),[entries[3],entries[2]])


class Dispatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=app.QApplication.instance() or app.QApplication([])

    def setUp(self):
        folder=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('app.CONFIG',folder))
        self.enterContext(patch('app.Worker.loop'))
        self.enterContext(patch('app.locate',return_value=0))
        self.p=p=app.Panel()
        self.addCleanup(p.close)
        p.timer.stop()
        p.window_monitor.stop()
        self.q=p.suite
        self.daily=self.enterContext(patch.object(p.daily,'begin',return_value=True))
        self.coffee=self.enterContext(patch.object(p.coffee,'start'))

    def test_queue_order_world_and_zero_budget(self):
        q,p=self.q,self.p
        q.choice.setCurrentIndex(q.choice.findData('coffee'))
        q.change('add')
        q.change(-1)
        q.save()
        self.assertEqual(q.j.order,['coffee','daily'])
        q.change(1)
        q.save()
        p.daily_spend.setChecked(True)
        p.cafe_claim.setChecked(True)
        self.assertTrue(q.start())
        plan=self.daily.call_args.args[0]
        self.assertEqual(plan.budget,0)
        self.assertFalse(plan.coffee or plan.consumable or plan.exit_after)
        p.entry_done('日常结束 · 共领奖 0 次')
        q.world(False)
        self.coffee.assert_not_called()
        q.world(True)
        self.assertEqual(self.coffee.call_args.args[1].budget,0)
        p.coffee_done('已完成 1 局')
        self.assertFalse(q.running or q.j.pending)
        self.assertTrue(p.daily_spend.isChecked())

    def test_no_replay_after_failed_paid_task(self):
        q,p=self.q,self.p
        q.start(cli=command(['--task=daily','--budget=60']))
        self.assertEqual(self.daily.call_args.args[0].budget,60)
        p.entry_done('账单未核对')
        self.assertFalse(q.running)
        self.assertEqual(q.j.active,'daily')
        p.start_daily()
        self.daily.assert_called_once()
        q.resume()
        self.assertEqual(self.daily.call_args.args[0].budget,0)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertFalse(q.j.pending)

    def test_hotel_to_vine(self):
        q,p=self.q,self.p
        q.j.order=['hotel','vine']
        p.buttons['hotel_claim'].setChecked(True)
        p.vine_claim.setChecked(True)
        q.start()
        self.assertTrue(p.hotel_active)
        self.assertFalse(p.worker.cfg['hotel_claim'])
        p.halt('已退房并返回大世界')
        self.assertTrue(q.running)
        self.assertFalse(p.hotel_active)
        q.world(True)
        self.assertTrue(p.vine_active)
        self.assertFalse(self.coffee.call_args.args[1].claim)
        p.coffee_done('已达到开局次数 · 已开局 1 次 · 通关 1 次')
        self.assertFalse(q.j.pending)

    def test_pause_at_task_boundary(self):
        q,p=self.q,self.p
        q.j.order=['daily','coffee','hotel']
        q.start()
        q.choice.setCurrentIndex(q.choice.findData('hotel'))
        q.prioritize()
        q.pause()
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertFalse(q.running)
        self.assertEqual(q.j.pending,['hotel','coffee'])
        q.resume()
        p.power()
        q.world(True)
        self.assertFalse(p.hotel_active)

    def test_goal_confirmation_and_deduction(self):
        q,p=self.q,self.p
        p.daily_spend.setChecked(True)
        q.goals.enabled=True
        q.goals.add_goal('行装整顿','狼王的狩猎',target=100,actual=60,drop=10,remaining=2)
        p.start_daily()
        self.assertEqual(self.daily.call_args.args[0].budget,60)
        p.daily.book.confirmed=30
        p.entry_done('日常结束 · 共领奖 1 次')
        self.assertTrue(q.goals.needs_recheck)
        self.assertEqual(q.goals.goals[0].remaining,1)
        p.start_daily()
        self.assertEqual(self.daily.call_args.args[0].budget,0)
        p.entry_done('日常结束 · 共领奖 0 次')
