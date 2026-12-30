"""Offline Coffeehouse progression. No Windows input, credentials or real rewards."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

import affairs
import cafe_progress as progress
from affairs import (Affairs, Bill, CafeAnalyzer, LeisureLedgerError, Plan, T, bill, click720,
                     coffee_result_frame, coffee_skip_prompt, color720, core,
                     first_offer, gray720, service_screen)
from coffee import Bridge, CONFIG
from queue_ledger import BY_BALANCE
from tests.test_coffee_entry import scene
from tests.test_vine_entry import paste
from viewport import Viewport, client_point


def color(img):
    return cv2.cvtColor(img,cv2.COLOR_GRAY2BGR)


def menu(current, *, start=True):
    """A mixture of 1-, 2- and 3-star cards, one unpassed card, then padlocks."""
    img=color(scene('cafe','daily',*(['start'] if start else [])))
    for lesson in progress.LESSONS:
        y=lesson.y
        if lesson.number>current:
            img[y-30:y+30,38:308]=105
            img[y-3:y+9,276:290]=226
        else:
            img[y-30:y+30,38:308]=(172,208,231)
            leaves=1+(lesson.number-1)%3 if lesson.number<current else 0
            for i,x in enumerate((65,88,112)):
                img[y+9:y+20,x-5:x+5]=47 if i<leaves else 161
    return img


def offer(*,shift=56):
    img=scene('complete','chest')
    for key in ('claim','fee','ticket'):
        x,y=T['xy_'+key]
        paste(img,T[key],x-shift,y)
    if not shift:
        paste(img,T['skip_exit'],*T['xy_skip_exit'])
        paste(img,T['retry'],582,645)
    return color(img)


def reader(*tokens):
    def words(img,left,top,right,bottom,*args):
        return [(s,x,y) for s,x,y in tokens if left<=x<right and top<=y<bottom]
    return SimpleNamespace(words=words)


def tutorial_frame():
    img=np.full((720,1280,3),32,np.uint8)
    for x in (347,933):
        img[202:400,x:x+2]=210
    img[660:687,550:730]=212
    return img


GUIDES={
    'service':(('咖啡工坊-日常营业',462,118),('根据订单选择配料，制作需要的咖啡',595,512)),
    'minigame':(('特殊小游戏',410,118),('在限时内完成操作，提高本轮营收',578,512)),
}
OK=('确定',640,673)


class Game:
    """Change page only after a checked click. A wrong button fails the replay."""
    start=(1112,621)
    def __init__(self,current,*,budget=0,reserve=0,funds=150):
        self.current=current
        self.selected=1
        self.frames={'playing':color(scene()),
                     'score':color(scene('complete','score_label','score_orders','score_continue')),
                     'claim':offer(),
                     'receipt':color(scene('complete','exit','retry','obtained')),
                     'failed':color(scene('failed','failure_note','exit','retry','obtained')),
                     'peak':color(scene('cafe','peak','peak_start'))}
        self.page='daily'
        self.funds=funds
        self.failed={}
        self.debits=[]
        self.skips=[]
        self.started=[]
        self.actions=[]
        self.advance=True
        self.clock=0.
        self.stop=SimpleNamespace(wait=self.pause)
        self.config=SimpleNamespace(baseline=(1280,720),entry=SimpleNamespace(click=self.start),
                                    wait_for_first_step_seconds=4)
        self.analyzer=Mock()
        self.analyzer.detect_entry.return_value.is_menu=True
        self.analyzer.analyze.side_effect=lambda _:SimpleNamespace(step='step1' if self.page=='playing' else None)
        self.plan=Plan('daily',None,budget,reserve=reserve,first_clear=True)
        self.task=Affairs(self,self,Mock(),self.plan,self)

    def pause(self,delay):
        self.clock+=delay
        if self.clock>120:raise AssertionError('stalled replay')
        return False

    def check(self):
        pass

    def grab(self):
        if self.page=='daily':
            return menu(self.current,start=self.selected<=self.current)
        return self.frames[self.page]

    def words(self,img,*args):
        lesson=progress.LESSONS[self.selected-1]
        tokens=[(f'{self.funds}/300',1115 if self.page=='daily' else 1180,40)]
        if self.page=='daily':
            tokens.extend((l.name,131,l.y-10) for l in progress.LESSONS)
            tokens.extend([(lesson.name,447,166),(f'达到{lesson.goal}营收',477,308)])
        if self.page=='claim':
            tokens.extend([('跳过',470,659),('1/1',640,401),
                           (str(lesson.cost),839,622),(str(lesson.cost*1000),640,493)])
        if self.page=='receipt':
            tokens.extend([('10',496,400),('10',592,400),('20',688,400)])
            if self.plan.budget:tokens.append((str(lesson.cost*1000),784,400))
        return reader(*tokens).words(img,*args)

    def _run_session(self):
        assert self.page=='playing' and not self.task.quick_verified
        self.page='score'

    def click(self,point,*,entry_check,settlement=False,**kwargs):
        assert entry_check(),(self.page,point)
        self.actions.append((self.page,point))
        if self.page=='peak' and point==(118,82):
            self.page='daily'
        elif self.page=='daily' and point==self.start:
            assert settlement and self.selected==self.current<=7
            self.started.append(self.selected)
            self.page='playing'
        elif self.page=='daily':
            assert settlement and point==(152,progress.LESSONS[self.current-1].y)
            self.selected=self.current
        elif self.page=='score' and point==(640,554):
            if self.failed.get(self.current,0)>0:
                self.failed[self.current]-=1
                self.page='failed'
            else:self.page='claim'
        elif self.page=='claim' and point==(810,660):
            assert self.plan.budget and self.payment_check(self.grab())
            cost=progress.LESSONS[self.selected-1].cost
            self.funds-=cost
            self.debits.append(cost)
            self.page='receipt'
        elif self.page=='claim' and point in ((470,659),(414,659)):
            assert not self.plan.budget and settlement
            self.skips.append(self.selected)
            self.page='receipt'
        elif self.page in ('receipt','failed') and point==(470,659):
            if self.page=='receipt' and self.advance:self.current+=1
            self.page='daily'
        else:
            raise AssertionError((self.page,point))

    def run(self):
        with patch('affairs.time',SimpleNamespace(monotonic=lambda:self.clock)):
            return self.task.run()


class Progression(TestCase):
    def test_from_zero_through_seven_without_spending_or_peak(self):
        g=Game(1)
        self.assertIn('本次首通 7 关',g.run())
        self.assertEqual(g.started,list(range(1,8)))
        self.assertEqual(g.skips,g.started)
        self.assertEqual(g.debits,[])
        self.assertEqual((g.current,g.page),(8,'daily'))

    def test_start_in_middle_even_if_a_locked_lesson_is_selected(self):
        g=Game(4)
        g.selected=7
        self.assertIn('本次首通 4 关',g.run())
        self.assertEqual(g.started,[4,5,6,7])

    def test_switch_from_peak_then_only_play_the_unpassed_lesson(self):
        for locked in (True, False):
            with self.subTest(locked=locked):
                g=Game(7)
                g.page='peak'
                if locked:g.frames['peak']=color(scene('cafe','peak'))
                g.run()
                self.assertEqual(g.started,[7])
                self.assertEqual(g.actions[0],('peak',(118,82)))

    def test_no_click_on_all_clear_even_with_partial_stars(self):
        g=Game(8,budget=BY_BALANCE)
        self.assertIn('本次首通 0 关',g.run())
        self.assertEqual(g.actions,[])

    def test_retries_only_failed_lesson_then_advances(self):
        g=Game(6)
        g.failed={6:2,7:1}
        self.assertIn('本次首通 2 关',g.run())
        self.assertEqual(g.started,[6,6,6,7,7])
        self.assertEqual(g.skips,[6,7])

    def test_three_failures_retain_final_screen(self):
        g=Game(5,budget=BY_BALANCE)
        g.failed={5:4}
        with self.assertRaisesRegex(core.AbortRequested,'连续失败 3 次'):g.run()
        self.assertEqual((g.page,g.started,g.debits),('failed',[5,5,5],[]))

    def test_stale_menu_cannot_replay_same_lesson(self):
        g=Game(4)
        g.advance=False
        with self.assertRaisesRegex(core.AbortRequested,'未重复开局'):g.run()
        self.assertEqual(g.started,[4])

    def test_unowned_game_or_offer_is_untouched(self):
        for budget in (0,BY_BALANCE):
            for page in ('claim','score','playing'):
                g=Game(1,budget=budget)
                g.page=page
                with self.assertRaisesRegex(core.AbortRequested,'当前订单或奖励'):g.run()
                self.assertEqual(g.actions,[])

    def test_budget_and_receipts_are_verified_for_every_level(self):
        g=Game(1,budget=BY_BALANCE,reserve=30,funds=100)
        self.assertIn('消耗 70 点',g.run())
        self.assertEqual(g.debits,[4,4,6,6,15,15,20])
        self.assertEqual((g.task.coins,g.funds,g.skips),(70000,30,[]))

    def test_stops_before_unaffordable_lesson(self):
        for budget,funds in ((BY_BALANCE,34),(6,200)):
            g=Game(4,budget=budget,reserve=14,funds=funds)
            self.assertIn('已停在第 5 关',g.run())
            self.assertEqual((g.started,g.debits),([4],[6]))

    def test_original_three_button_result(self):
        g=Game(7)
        g.frames['claim']=offer(shift=0)
        self.assertIn('本次首通 1 关',g.run())
        self.assertIn(('claim',(414,659)),g.actions)

    def test_only_opted_in_standalone_full_daily_runs(self):
        for options in (dict(mode='peak'),dict(rounds=1),dict(quick_finish=True),
                        dict(quick_orders=3),dict(daily_activity=True),dict(first_clear=1)):
            with self.assertRaises(ValueError):
                Plan(**dict(dict(mode='daily',rounds=None,budget=0,first_clear=True),**options))
        g=Game(1)
        g.task.ledger=Mock()
        with self.assertRaisesRegex(core.AbortRequested,'单独启动'):g.run()
        self.assertEqual(g.actions,[])

    def test_do_not_click_start_after_selection_or_account_changes(self):
        g=Game(3)
        g.selected=3
        g.task.lesson=progress.LESSONS[2]
        self.assertTrue(g.task.entry_target('daily'))
        g.selected=1
        self.assertFalse(g.task.entry_target('daily'))
        g.selected=3
        with patch('account_vision.read_uid',side_effect=['1234567890','1234567891']):
            self.assertTrue(g.task.entry_target('daily'))
            with self.assertRaisesRegex(core.AbortRequested,'账号发生变化'):g.task.entry_target('daily')
        self.assertEqual(g.actions,[])

    def test_conflicting_receipt_cannot_repeat_debit(self):
        g=Game(7,budget=BY_BALANCE)
        words=g.words
        def changed(*args):
            if g.page=='receipt':return reader(('15000',784,400)).words(*args)
            return words(*args)
        g.words=changed
        with self.assertRaisesRegex(LeisureLedgerError,'回执金额'):g.run()
        self.assertEqual((g.debits,g.page),([20],'receipt'))
        self.assertEqual(g.task.expected_lesson,8)

    def test_reopened_request_does_not_replay_a_completed_stage(self):
        g=Game(6)
        g.task.expected_lesson=7
        with self.assertRaisesRegex(core.AbortRequested,'未重复开局'):g.run()
        self.assertEqual(g.actions,[])

    def test_summary_matches_notifications_without_marking_partial_success(self):
        from notifications import Notifications
        from task_plan import success
        final=Game(8).run()
        partial=Game(5,budget=BY_BALANCE,reserve=30,funds=44).run()
        self.assertTrue(success('coffee',final))
        self.assertEqual(Notifications.classify(final),'success')
        self.assertFalse(success('coffee',partial))
        self.assertEqual(Notifications.classify(partial),'manual')
        for text in (final+'，未完成','首通推进 · 第 7/7 关「理论与实践」'):
            self.assertFalse(success('coffee',text))

    def test_confirmation_and_receipt_both_stay_on_the_free_route(self):
        g=Game(7)
        g.frames['confirm']=offer()//2
        words=g.words
        def read(*args):
            if g.page!='confirm':return words(*args)
            return reader(('确定要放弃本次奖励吗',630,298),('确认',766,478)).words(*args)
        g.words=read
        click=g.click
        def act(point,**kwargs):
            if g.page=='confirm':
                self.assertTrue(kwargs['entry_check']())
                self.assertEqual(point,(766,478))
                g.page='receipt'
                return
            previous=g.page
            click(point,**kwargs)
            if previous=='claim':g.page='confirm'
        g.click=act
        self.assertIn('本次首通 1 关',g.run())
        self.assertEqual((g.debits,g.skips),([],[7]))

    def test_tutorials_at_first_entry_and_mid_order_do_not_restart_service(self):
        g=Game(6)
        g.page='service'
        g.frames.update({k:tutorial_frame() for k in GUIDES})
        words=g.words
        click=g.click
        serve=g._run_session
        dismissed=[]
        def read(*args):
            if g.page in GUIDES:return reader(*GUIDES[g.page],OK).words(*args)
            return words(*args)
        def act(point,**kwargs):
            if g.page not in GUIDES:return click(point,**kwargs)
            self.assertTrue(kwargs['entry_check']() and kwargs['settlement'])
            self.assertEqual(point,OK[1:])
            dismissed.append(g.page)
            g.page='daily' if g.page=='service' else 'playing'
        def brew():
            self.assertTrue(g.analyzer.watch_tutorials)
            if 'minigame' not in dismissed:
                g.page='minigame'
                raise affairs._TutorialVisible
            serve()
        g.words=read
        g.click=act
        g._run_session=brew
        self.assertIn('本次首通 2 关',g.run())
        self.assertEqual(dismissed,['service','minigame'])
        self.assertFalse(g.analyzer.watch_tutorials)
        self.assertEqual((g.started,g.skips,g.debits),([6,7],[6,7],[]))

    def test_guide_keeps_open_if_title_or_button_changes_before_press(self):
        g=Game(1)
        g.page='service'
        g.frames[g.page]=tutorial_frame()
        g.words=reader(*GUIDES['service'],OK).words
        def changed(point,**kwargs):
            g.words=reader(*GUIDES['minigame'],OK).words
            self.assertFalse(kwargs['entry_check']())
            return False
        g.click=changed
        with self.assertRaisesRegex(core.AbortRequested,'未确认咖啡教学'):g.run()
        self.assertEqual((g.started,g.skips,g.debits),([],[],[]))

    def test_persistent_guide_is_only_acknowledged_once(self):
        g=Game(1)
        g.page='service'
        g.frames[g.page]=tutorial_frame()
        g.words=reader(*GUIDES['service'],OK).words
        g.click=Mock(return_value=True)
        with self.assertRaisesRegex(core.AbortRequested,'未重复点击'):g.run()
        g.click.assert_called_once()
        self.assertEqual(g.click.call_args.args[0],OK[1:])
        self.assertEqual(g.started,[])

    def test_lost_or_unknown_skip_label_keeps_the_offer(self):
        g=Game(7)
        words=g.words
        g.words=lambda *args:[] if g.page=='claim' else words(*args)
        with self.assertRaisesRegex(core.AbortRequested,'已保留结算页'):g.run()
        self.assertEqual((g.page,g.skips,g.debits),('claim',[],[]))


class ProgressVision(TestCase):
    def test_guarded_tutorials_require_matching_text_and_one_bright_button(self):
        img=tutorial_frame()
        analyzer=CafeAnalyzer(core.load_config(CONFIG))
        analyzer.watch_tutorials=True
        with self.assertRaises(affairs._TutorialVisible):
            analyzer._detect_step(gray720(img))
        for name,tokens in GUIDES.items():
            self.assertEqual(progress.tutorial(reader(*tokens,OK),img),(name,OK[1:]))
            self.assertIsNone(progress.tutorial(reader(*tokens,OK),img//2))
        service=GUIDES['service']
        for tokens in ((OK,), (('红藤秘弈-内幕交换',465,118),service[1],OK),
                       (*service,('取消',487,673),OK), (*service,('确定',810,673)),
                       (service[0],GUIDES['minigame'][1],OK),
                       (*service,('是否消耗空闲行程',541,537),OK)):
            self.assertIsNone(progress.tutorial(reader(*tokens),img))

    def test_transitions_and_partial_lists_do_not_look_cleared(self):
        for n in range(1,9):
            board=progress.read_board(menu(n))
            self.assertEqual(board.next_number,n)
            self.assertEqual(board.complete,n==8)
            self.assertEqual(board.target,progress.LESSONS[n-1] if n<8 else None)
        missing=menu(8)
        missing[557:650,:310]=0
        self.assertIsNone(progress.read_board(missing))
        unlit=menu(8)
        unlit[170:190,50:124]=190
        self.assertIsNone(progress.read_board(unlit))
        blank=menu(7)
        blank[594:621,50:124]=(172,208,231)
        self.assertIsNone(progress.read_board(blank))
        no_lock=menu(3)
        no_lock[340:420,270:296]=104
        self.assertIsNone(progress.read_board(no_lock))
        still_locked=menu(3)
        still_locked[270:340]=menu(2)[270:340]
        seen=progress.read_board(still_locked)
        self.assertFalse(seen.complete)
        self.assertIsNone(seen.target)
        self.assertIsNone(seen.point)

    def test_conflicting_or_duplicate_titles(self):
        lesson=progress.LESSONS[3]
        img=menu(4)
        title=(lesson.name,450,162)
        self.assertTrue(progress.selected(reader(title,('达到550营收',481,308)),img,lesson))
        self.assertFalse(progress.selected(reader(title,('达到600营收',481,308)),img,lesson))
        self.assertFalse(progress.selected(reader(title,title),img,lesson))
        self.assertFalse(progress.selected(reader((lesson.name,125,169)),img,lesson))
        self.assertFalse(progress.listed(reader(title),img,lesson,progress.read_board(img)))

    def test_first_bill_is_opt_in_and_bound_to_lesson_and_layout(self):
        data=reader(('113/300',1182,38),('1/1',636,402),('4000',640,490),('4',837,621))
        img=offer()
        self.assertTrue(first_offer(gray720(img)))
        self.assertEqual(service_screen(gray720(img)),'settling')
        self.assertIsNone(bill(data,img,'takeover'))
        self.assertIsNone(bill(data,img,'daily',4))
        self.assertIsNone(bill(data,img,'daily',6,first_clear=True))
        self.assertEqual(bill(data,img,'daily',4,first_clear=True),Bill(113,1,1,4,4000,False,True))
        paste(img,color(T['exit']),*T['xy_exit'])
        self.assertFalse(first_offer(gray720(img)))
        self.assertIsNone(bill(data,img,'daily',4,first_clear=True))

    def test_small_ticket_requires_agreeing_full_number_crops_and_matching_silver(self):
        img=offer()
        data=reader(('113/300',1182,38),('1/1',636,402),('4000',640,490),('1',837,621))
        data.read_digits=Mock(side_effect=['4','4'])
        self.assertEqual(bill(data,img,'daily',4,first_clear=True),Bill(113,1,1,4,4000,False,True))
        self.assertEqual([row.args[0].shape[:2] for row in data.read_digits.call_args_list],
                         [(16,35),(19,33)])
        for readings in (['4','6'],['6','6'],['1','1'],[''],['14'],['40']):
            data.read_digits=Mock(side_effect=readings)
            self.assertIsNone(bill(data,img,'daily',4,first_clear=True))
        data.read_digits=Mock(side_effect=['6','6'])
        self.assertIsNone(bill(data,img,'daily',6,first_clear=True))

    def test_confirm_skip_only_on_dimmed_first_offer_and_explicit_prompt(self):
        img=offer()//2
        img[246:531,365:905]=30  # The dialog covers the chest.
        g=gray720(img)
        button=('确认',762,478)
        valid=reader(('确定要放弃本次奖励吗',630,298),button)
        self.assertIsNone(coffee_skip_prompt(img,g,valid))
        self.assertEqual(coffee_skip_prompt(img,g,valid,first_clear=True),button[1:])
        for question in ('确认领取奖励','是否放弃奖励并购买','确定吗'):
            invalid=reader((question,630,298),button)
            self.assertIsNone(coffee_skip_prompt(img,g,invalid,first_clear=True))

    def test_read_receipt_with_one_to_three_bonus_items(self):
        for extra in range(4):
            tokens=[('10',640-48*extra+96*i,400) for i in range(extra)]
            tokens.append(('15000',640+48*extra,400))
            self.assertEqual(progress.receipt_amount(reader(*tokens),None),'15000')
        for items in ([('10',640,400)],[('15000',640,400),('6000',736,400)],[('15000',510,400)]):
            self.assertEqual(progress.receipt_amount(reader(*items),None),'')

    def test_first_menu_click_after_viewport_mapping(self):
        for w,h,shift in ((1280,720,0),(1280,800,40),(1280,960,0),(1920,1200,120),(2560,1080,0)):
            scale=min(w/1280,h/720)
            native=np.full((h,w,3),35,np.uint8)
            for stage in (1,3,4,5,7):
                with self.subTest(size=(w,h),stage=stage):
                    resized=cv2.resize(menu(stage),(round(1280*scale),round(720*scale)))
                    native[shift:shift+resized.shape[0],:resized.shape[1]]=resized
                    layout=Viewport.detect(native)
                    hud=color720(layout.frame(native))
                    view,board=progress.menu_view(hud,native,layout)
                    self.assertEqual(board.next_number,stage)
                    x,y=board.point
                    _,actual=layout.point(2*x,2*y)
                    self.assertAlmostEqual(actual,progress.LESSONS[stage-1].y*scale+shift,delta=4)
                    np.testing.assert_array_equal(view[:,940:],hud[:,940:])

    def test_centred_chest_and_bottom_buttons_on_tall_display(self):
        native=np.full((800,1280,3),42,np.uint8)
        img=offer()
        native[:200]=img[:200]
        native[290:560]=img[250:520]
        native[680:]=img[600:]
        layout=Viewport.detect(native)
        frame=coffee_result_frame(layout,native,layout.frame(native),first_clear=True)
        self.assertTrue(first_offer(gray720(frame)))
        self.assertEqual(layout.point(1620,1320),(810,740))

    def test_first_result_buttons_map_back_to_client_after_normalisation(self):
        with (patch('coffee.is_game',return_value=True),
              patch('coffee.win32process.GetWindowThreadProcessId',return_value=(1,2))):
            bridge=Bridge(1,core.load_config(CONFIG),Mock(),True,Mock(),capture=Mock())
        bridge.check=Mock(return_value=True)
        bridge._input=Mock()
        bridge.coffee_click=bridge.coffee_first_clear=True
        bridge.next_preview=float('inf')
        receipt=color(scene('complete','exit','retry','obtained'))
        for w,h in ((1280,800),(1280,960),(1720,720),(1800,720)):
            for src,state in ((offer(),'claim'),(offer(shift=0),'claim'),(receipt,'receipt')):
                with self.subTest(size=(w,h),state=state):
                    dx,dy=(w-1280)//2,(h-720)//2
                    img=np.full((h,w,3),35,np.uint8)
                    img[:175,dx:dx+1280]=src[:175]
                    img[188+dy:554+dy,dx:dx+1280]=src[188:554]
                    img[-120:,dx:dx+1280]=src[-120:]
                    bridge.dims=None
                    bridge.cam.grab.return_value=img
                    restored=bridge.raw()
                    self.assertEqual(Game(7).task._page(gray720(restored)),state)
                    for x,y in ((470,659),(810,660),(414,659),(864,660),(762,478)):
                        click720(bridge,x,y)
                        logical=bridge._input.call_args.args[1]
                        px,py=client_point(bridge.dims,logical)
                        self.assertAlmostEqual(px,x+dx,delta=2)
                        self.assertAlmostEqual(py,y+(dy if y<554 else 2*dy),delta=2)
                    bridge.cam.grab.return_value=np.full_like(img,35)
                    bridge.raw()
                    self.assertFalse(bridge.centered_result)
            with self.subTest(size=(w,h),state='tutorial'):
                img=np.full((h,w,3),35,np.uint8)
                img[dy:dy+720,dx:dx+1280]=tutorial_frame()
                bridge.cam.grab.return_value=img
                restored,board=bridge.raw(lesson=True)
                self.assertIsNone(board)
                self.assertTrue(bridge.centered_tutorial)
                self.assertEqual(progress.tutorial(reader(*GUIDES['service'],OK),restored),
                                 ('service',OK[1:]))
                click720(bridge,*OK[1:])
                px,py=client_point(bridge.dims,bridge._input.call_args.args[1])
                self.assertAlmostEqual(px,640+dx,delta=2)
                self.assertAlmostEqual(py,673+dy,delta=2)
                bridge.cam.grab.return_value=np.full_like(img,35)
                bridge.raw()
                self.assertFalse(bridge.centered_tutorial)

    def test_early_lesson_does_not_learn_locked_ingredient_templates(self):
        with patch('order_lookup.LIVE',{'step2':{'old':object()}}) as live:
            analyzer=CafeAnalyzer(core.load_config(CONFIG))
            analyzer.begin_lesson()
            lookup=analyzer.lookup
            self.assertTrue(lookup.templates.get('step2'))
            self.assertNotIn('old',lookup.templates['step2'])
            with patch.object(lookup,'_cache') as learn:
                lookup.match(np.zeros((1536,2730),np.uint8),None,analyzer.config.steps[1])
                learn.assert_not_called()
            self.assertIn('old',live['step2'])
