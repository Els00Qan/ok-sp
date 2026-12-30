"""Synthetic, offline checks for the in-game training list and budget boundary."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from daily import Ledger
import daily_vision as dv
import training_goal_scan as gs
from training_batch import TrainingProgress
from training_goals import TrainingGoals

MATERIAL=gs.GoalRow('凝结实验',(('11740002',17),))
TIERS=gs.GoalRow('护卫的刚韧',(('11402001',21),('11402003',25),('11402004',66)))
WEEKLY=gs.GoalRow('告别与焚毁',(('11300001',33),),3)
GOALS=gs.GoalScan('1502',False,(MATERIAL,TIERS,WEEKLY))
TOP=gs.GoalPage('1502',False,(MATERIAL,),((257,342),(353,438),(449,524)))
MIDDLE=gs.GoalPage('1502',False,(TIERS,),((243,327),(374,459),(470,524)))
BOTTOM=gs.GoalPage('1502',False,(TIERS,WEEKLY),((226,283),(330,414),(425,510)))


class Wheel:
    reader=None

    def __init__(self,pages,start=0):
        self.pages=pages
        self.index=start
        self.sent=[]

    def stable(self,read,reason,timeout=7):
        frame=self.pages[self.index]
        result=read(frame)
        if result is None or result!=read(frame):raise gs.GoalScanError(reason)
        return result

    def send(self,move,point,*,nav_check,nav_label,goal_list):
        assert goal_list is True
        assert move in ('scroll_down','scroll_up')
        assert nav_check(self.pages[self.index])==point==gs.SCROLL_POINT
        self.sent.append(move)
        step=1 if move=='scroll_down' else -1
        self.index=min(len(self.pages)-1,max(0,self.index+step))
        return True


def read(route,**options):
    return gs.scan_goals(route,read=lambda reader,page:page,**options)


class Scan(TestCase):
    def test_rewinds_from_each_start_and_merges_overlapping_rows(self):
        for index in (0,1,2):
            with self.subTest(index=index):
                wheel=Wheel((TOP,MIDDLE,BOTTOM),index)
                self.assertEqual(read(wheel),GOALS)
                self.assertEqual(wheel.index,2)
                self.assertLessEqual(len(wheel.sent),8)

    def test_vertical_goal_scan_never_inherits_horizontal_wheel_multiplier(self):
        from daily import Route
        from actions import wheel_delta
        plan=dv.Plan(group='行装整顿',name='滚石的炮火',budget=90)
        route=SimpleNamespace(plan=plan,h=9,stamp=0,shape=(720,1280),epoch=1,valid=lambda:True)
        with (patch('daily.clock',return_value=.1),patch('daily.w.GetForegroundWindow',return_value=3),
              patch('daily.background_input',return_value=True) as send):
            for direction,amount in (('scroll_up',120),('scroll_down',-120)):
                for opts,notches in (({},1),({'training_strip':True},10),({'goal_list':True},4)):
                    loc=(935,411) if opts.get('training_strip') else gs.SCROLL_POINT
                    Route.send(route,direction,loc,0,nav_check=lambda img:loc,**opts)
                    cfg=send.call_args.args[3]
                    self.assertEqual(wheel_delta(direction,cfg),amount*notches)

    def test_small_wheel_steps_reach_the_weekly_row_from_both_ends(self):
        # 1440p can take > 10 distinct positions even with only five cards.
        middle=tuple(replace(MIDDLE,rows=(),signature=((350-i*5,435-i*5),))
                     for i in range(19))
        pages=(TOP,*middle,BOTTOM)
        for index in (0,10,20):
            wheel=Wheel(pages,index)
            self.assertEqual(read(wheel),GOALS)
            self.assertEqual(wheel.index,20)

    def test_read_button_uses_a_zero_budget_probe_and_discards_stale_reads(self):
        from threading import Event
        from training_inventory import probe
        worker=SimpleNamespace(exit=Event(),live=False,preparing=False,inventory_scanning=True,
                               version=2,cfg=dict(background=True,cursor_sync=True),event=Mock())
        with (patch('screen.locate',return_value=9),patch('screen.read_only',return_value=False),
              patch('daily.owner',return_value=5),patch('daily.Vision'),patch('daily.Capture') as cam,
              patch.object(gs,'collect_game_goals',return_value=GOALS) as scan):
            self.assertIs(probe(worker,9,(),2,game_goals=True),GOALS)
            route=scan.call_args.args[0]
            scan.assert_called_once_with(route,preview=True)
            self.assertFalse(route.plan.rewards or route.plan.coffee or route.plan.consumable)
            self.assertEqual(route.book.left,0)
            cam.return_value.close.assert_called_once()
            worker.version+=1
            self.assertTrue(route.stop.is_set())
            self.assertIsNone(probe(worker,9,(),2,game_goals=True))
            scan.assert_called_once()

    def test_skipped_page_is_not_the_end(self):
        wheel=Wheel((TOP,replace(MIDDLE,rows=()),BOTTOM))
        self.assertEqual(read(wheel),GOALS)
        self.assertEqual(wheel.sent.count('scroll_down'),4)
        for text in ('于采集区获取','区域采集','大世界击败【街头青年】类敌人后获取'):
            reader=Mock()
            reader.words.return_value=[(text,439,320)]
            self.assertIs(gs._row(reader,None,'1502',320),False)
            reader.words.assert_called_once()

    def test_no_reusing_previous_character_filter_or_counts(self):
        for page in (None,replace(BOTTOM,role='1501'),replace(BOTTOM,filtered=True),
                     replace(BOTTOM,rows=(replace(MATERIAL,amounts=(('11740002',15),)),)),
                     replace(BOTTOM,rows=(replace(WEEKLY,weekly=1),))):
            with self.subTest(page=page),self.assertRaises(gs.GoalScanError):
                read(Wheel((replace(TOP,rows=(WEEKLY,MATERIAL)),page)))
        with self.assertRaises(gs.GoalScanError):
            read(Wheel((TOP,BOTTOM)),expected=replace(GOALS,role='1501'))

    def test_stalled_or_failed_wheel_and_repeating_or_long_lists_fail_closed(self):
        for pages in ((TOP,),(MIDDLE,),(BOTTOM,),(TOP,MIDDLE,TOP),
                      tuple(replace(TOP,signature=((250+i,335+i),)) for i in range(gs.MAX_PAGES+1))):
            wheel=Wheel(pages)
            with self.assertRaises(gs.GoalScanError):read(wheel)
            self.assertLessEqual(len(wheel.sent),gs.MAX_PAGES+4)
        wheel=Wheel((TOP,BOTTOM))
        wheel.send=Mock(return_value=False)
        with self.assertRaises(gs.GoalScanError):read(wheel)

    def test_complete_uid_is_mandatory_and_an_explicit_mismatch_cannot_be_replaced(self):
        uid='1000000000'
        with patch('account_switch.read_uid',return_value='2000000000'):
            wheel=Wheel((TOP,BOTTOM))
            with self.assertRaises(gs.GoalScanError):read(wheel,uid=uid)
            self.assertFalse(wheel.sent)
        reader=Mock()
        full=[('UID:'+uid,85,705)]
        with patch('account_switch.read_uid',return_value=''):
            for other in ([],[('UID:'+uid+'1',85,705)],[(uid,85,705)],full):
                reader.words.side_effect=[full,other]
                self.assertEqual(gs._same_account(None,reader,uid) is True,other==full)

    def test_uid_gap_requires_two_new_matching_pages_before_scrolling(self):
        from daily import Route
        uid='1000000000'
        wheel=Wheel((TOP,MIDDLE,BOTTOM))
        samples=iter([uid,'',uid,uid])
        wheel.reader=Mock()
        wheel.reader.words.return_value=[]
        wheel.epoch=0
        wheel.shape=(720,1280)
        wheel.valid=lambda:True
        wheel.wait=Mock()
        wheel.frame=Mock(side_effect=lambda:wheel.pages[wheel.index])
        wheel.stamp=0
        wheel._read_stable=Route._read_stable.__get__(wheel)
        wheel.stable=Route.stable.__get__(wheel)
        first_scroll=[]
        send=wheel.send
        def guarded(*args,**kwargs):
            first_scroll.append(wheel.frame.call_count)
            return send(*args,**kwargs)
        wheel.send=guarded
        with (patch('account_switch.read_uid',side_effect=lambda *a,**kw:next(samples,uid)),
              patch('daily.clock',return_value=.1)):
            self.assertEqual(read(wheel,uid=uid),GOALS)
        self.assertEqual(first_scroll[0],4)

    def test_uid_conflict_on_clipped_or_incomplete_page_stops_before_wheel(self):
        uid='1000000000'
        with patch('account_switch.read_uid',return_value=''):
            for other in ([[],[('UID:2000000000',85,705)]],
                          [[('UID:2000000000',85,705)],[]]):
                wheel=Wheel((None,))
                wheel.reader=Mock()
                wheel.reader.words.side_effect=other
                with self.assertRaisesRegex(gs.GoalScanError,'账号已变化'):
                    read(wheel,uid=uid)
                self.assertFalse(wheel.sent)

    def test_sidebar_never_opens_for_another_account_or_replays_after_change(self):
        uid='1000000000'
        route=Mock()
        route.stable.side_effect=lambda read,*a,**kw:read(None)
        with (patch('account_switch.read_uid',side_effect=[uid,'2000000000']),
              patch.object(gs,'_sidebar',return_value=((230,216),'1502'))):
            with self.assertRaisesRegex(gs.GoalScanError,'账号已变化'):
                gs.collect_game_goals(route,uid)
        route.todo.assert_called_once_with('training')
        route.send.assert_not_called()
        route.home.assert_not_called()

    def test_missing_digits_can_be_rechecked_but_disagreement_is_final(self):
        reader=Mock()
        ok=[('17',857,315)]
        for replies,result in (([[],ok,ok],17),([ok,[],ok],17),([ok,[],[]],None),
                               ([ok,[('13',857,315)],ok],None),
                               ([ok,[('-17',857,315)]],None),([ok,[('17',827,315)]],None)):
            reader.words.side_effect=replies
            self.assertEqual(gs._gap(reader,None,841,300),result)

    def test_weekly_badges_material_cost_and_quota_are_separate(self):
        for cost,count,valid in [('60','3/3',True),('30','3/3',False),('60','4/3',False),
                                 ('60','3/2',False),('60','3/3 33',False),('60','',False)]:
            reader=Mock()
            reader.words.side_effect=[[('告别与焚毁',445,468)],[(cost,925,468)],
                                      [('本周剩余收取奖励次数：'+count,483,436)]]
            with patch.object(gs,'_tier',side_effect=[3,None,None,None]),patch.object(gs,'_gap',return_value=33):
                self.assertEqual(gs._row(reader,None,'1502',468),WEEKLY if valid else None)
        self.assertEqual(gs.describe(GOALS).splitlines()[1],'告别与焚毁 · 本周可领 3/3 次 · 每次 60 点 · 不灭的淬火链剑 × 33')

    def test_missing_blue_tier_does_not_shift_purple_or_gold(self):
        frame=np.zeros((720,1280,3),np.uint8)
        for x,color in ((841,(50,191,235)),(778,(245,121,188)),(715,(86,190,49))):
            frame[397, x-16:x+16]=color
        reader=Mock()
        reader.words.side_effect=[[('护卫的刚韧',448,372)],[('30',925,372)]]
        with patch.object(gs,'_gap',side_effect=[66,25,21]):
            self.assertEqual(gs._row(reader,frame,'1502',372),TIERS)


class Plan(TestCase):
    def setUp(self):
        folder=Path(self.enterContext(TemporaryDirectory()))
        self.goals=TrainingGoals(None,folder)
        self.goals.enabled=True
        self.goals.game_goals=True
        self.plan=dv.Plan(budget=210)

    def test_preview_is_not_authority_and_manual_batch_is_unchanged(self):
        self.goals.add_goal('资金筹集',target=7)
        self.goals.game_report=gs.describe(GOALS)
        self.assertIn('优先周本',self.goals.preview(210))
        bound=self.goals.apply(self.plan)
        self.assertTrue(bound.training.game_goals)
        self.assertEqual(bound.training.needs,())
        self.assertEqual(Ledger(bound).left,0)
        self.goals.finish(0)
        self.goals._set_game_goals(False)
        self.assertEqual(self.goals.apply(self.plan).name,'资金筹集')

    def test_budget_and_zero_weekly_quota(self):
        for budget,quota,expected in ((0,3,()),(30,3,('凝结实验','护卫的刚韧')),
                                      (210,0,('凝结实验','护卫的刚韧')),
                                      (210,1,('告别与焚毁','凝结实验','护卫的刚韧'))):
            rows=(MATERIAL,TIERS,replace(WEEKLY,weekly=quota))
            batch=gs.game_batch(replace(GOALS,rows=rows),budget)
            self.assertEqual(batch.names,expected)
            self.assertIsNone(batch.fallback)
            if quota==1:self.assertEqual(TrainingProgress(batch).allowance('告别与焚毁',210),60)

    def test_invalid_role_item_duplicate_or_bad_count_cannot_create_a_batch(self):
        for rows in ((WEEKLY,WEEKLY),(replace(WEEKLY,weekly=True),),(replace(WEEKLY,weekly=4),),
                     (replace(MATERIAL,weekly=0),),(replace(MATERIAL,name='虚构'),),
                     (replace(MATERIAL,amounts=TIERS.amounts),),(replace(MATERIAL,amounts=(('11740002',0),)),)):
            with self.assertRaises(ValueError):gs.game_batch(replace(GOALS,rows=rows),210)

    def test_pending_or_takeover_never_navigates_to_the_list(self):
        for page,amount in (('map',0),('detail',0),('world',30)):
            r=SimpleNamespace(book=Ledger(self.goals.apply(self.plan)))
            r.book.pending=amount
            with self.assertRaises(gs.GoalScanError):gs.prepare_game_goals(r,page)
            self.goals.finish(0)

    def test_changed_account_or_wrong_receipt_is_not_charged_to_manual_goals(self):
        self.goals.add_goal('资金筹集',target=10,actual=5)
        self.goals.apply(self.plan)
        p=TrainingProgress(gs.game_batch(GOALS,210))
        p.game_scan=GOALS
        p.record('告别与焚毁',1,{},True)
        p.quota_checked=True
        with self.assertRaises(ValueError):self.goals.finish(30,progress=p)
        self.assertTrue(self.goals.needs_recheck)
        self.assertEqual(self.goals.goals[0].actual,5)

    def test_changed_account_or_extra_weekly_cannot_reuse_the_batch(self):
        self.goals.account_uid='1000000000'
        self.goals.apply(self.plan)
        with self.assertRaisesRegex(ValueError,'重复启动'):
            self.goals.apply(self.plan)
        self.goals.account_uid='1000000001'
        with self.assertRaisesRegex(ValueError,'账号已变化'):
            self.goals.finish(0)
        self.assertTrue(self.goals.needs_recheck)

    def test_refresh_cannot_expand_stamina_or_reuse_a_changed_filter(self):
        p=TrainingProgress(gs.game_batch(GOALS,210))
        p.game_scan=GOALS
        for update in (replace(GOALS,filtered=True),
                       replace(GOALS,rows=(replace(MATERIAL,amounts=(('11740002',18),)),))):
            with self.assertRaises(gs.GoalScanError):gs.check_refresh(p,update)
        self.assertEqual(p.batch.limit,210)

    def test_game_source_after_read_is_single_use_for_the_same_run_only(self):
        plan=self.goals.apply(self.plan)
        ledger=Ledger(plan)
        self.assertFalse(ledger.advance())
        with self.assertRaises(RuntimeError):
            ledger.reserve(dv.Bill(210,30,1,2))
        self.assertEqual(ledger.pending,0)
        self.goals.finish(0)
        self.assertFalse(self.goals.needs_recheck)

    def test_report_has_translated_role_tiers_quota_and_cost(self):
        import i18n
        self.addCleanup(i18n.set_language,i18n.get_language())
        i18n.set_language('en_US')
        text=i18n.translate_event('培养目标 · 读取游戏缺口\n'+gs.describe(GOALS))
        self.assertIn('3/3 weekly rewards left',text)
        self.assertIn('60 stamina per run',text)
        self.assertIn('× 33',text)
        self.assertNotRegex(text,'[\u4e00-\u9fff]')
        self.assertNotRegex(i18n.translate_event(self.goals.preview(210)),'[\u4e00-\u9fff]')

    def test_failed_write_leaves_no_active_request(self):
        with patch.object(self.goals,'save',return_value=False):
            with self.assertRaises(ValueError):self.goals.apply(self.plan)
        self.assertIsNone(self.goals._active)
        self.assertIsNone(self.goals.batch)
