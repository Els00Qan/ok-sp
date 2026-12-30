"""Offline English Red Vine contract tests.

Synthetic OCR rows and pixel templates only. No window, capture, input or
network access.
"""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from spcoffee.coffee_bot import BotError
import vine_english
from tests.test_vine_entry import canvas, paste
from vine import (Vine, VinePlan, core, gray, loss_receipt, retry_page,
                  selected_difficulty, skip_dialog, stage, start_button)
from vine_route import character_page, cleared, level_y, locked, progress, start_next
from vine_vision import BANK


class Reader:
    def __init__(self, mapping):
        self.mapping=mapping

    def words(self,img,x,y,r,b,threshold=.83,scale=1.):
        return list(self.mapping.get((x,y,r,b),()))


def start_frame(active=5,count=5,locked_rows=()):
    g=canvas()
    for i in range(count):
        paste(g,BANK['done_mark'],57,level_y(i)-11)
    if active is not None:
        paste(g,BANK['edge'],30,level_y(active)+4)
    for i in locked_rows:
        paste(g,BANK['level_lock'],57,level_y(i)-11)
    return g


def start_reader(*,title=None,meta=None,begin=None,actor=(('02',260,540),)):
    if title is None:
        title=[('carlet Gambit',180,60),('evel Selection',210,112)]
    if meta is None:
        meta=[('Velvet Chamber',1017,85),('Difficulty VI',1000,107)]
    if begin is None:
        begin=[('Begin',1105,684)]
    mapping={
        vine_english.START_TITLE_BOX:list(title),
        vine_english.START_META_BOX:list(meta),
        vine_english.START_BEGIN_BOX:list(begin),
        (210,470,336,615):list(actor),
        (72,178,190,296):list(actor),
    }
    return Reader(mapping)


def color(g):
    return np.repeat(g[:,:,None],3,axis=2)


class EnglishStartPage(TestCase):
    def test_short_wide_client_scales_the_whole_left_column(self):
        g=canvas()
        for index in range(5):
            paste(g,BANK['done_mark'],59,round(level_y(index)*1.037)-11)
        paste(g,BANK['edge'],35,510)
        for index in (6,7):
            paste(g,BANK['level_lock'],60,round(level_y(index)*1.037)-11)
        self.assertEqual(cleared(g),5)
        self.assertFalse(locked(g,5))
        self.assertTrue(locked(g,6))
        self.assertEqual(selected_difficulty(g,start_reader()),5)
        paste(g,BANK['level_lock'],60,495)
        self.assertIsNone(selected_difficulty(g,start_reader()))

    def test_full_multi_signal_and_clipped_titles_allow_selection(self):
        g=start_frame(active=5,count=5)
        r=start_reader()
        self.assertEqual(stage(g,r),'start')
        self.assertEqual(selected_difficulty(g,r),5)
        self.assertEqual(start_button(g,r,expected=5),(1105,684))

    def test_exact_titles_and_split_words_also_match(self):
        g=start_frame(active=5,count=5)
        r=start_reader(
            title=[('Scarlet',160,58),('Gambit',220,58),
                   ('Level',180,112),('Selection',240,112)],
            meta=[('Velvet',970,85),('Chamber',1045,85),
                  ('Difficulty',960,107),('VI',1045,107)])
        self.assertEqual(stage(g,r),'start')
        self.assertEqual(selected_difficulty(g,r),5)
        self.assertEqual(start_button(g,r,expected=5),(1105,684))

    def test_delayed_begin_compares_role_title_progress_and_button_center(self):
        from vine_route import english_target,same_begin
        g=start_frame()
        target=english_target(start_reader(),g)
        self.assertIsNotNone(target)
        self.assertTrue(same_begin(RouteBot(g,start_reader(begin=[('Begin',1107,683)])),target))
        for fresh in (start_reader(actor=[('01',270,539)]),
                      start_reader(begin=[('Begin',1125,684)]),
                      start_reader(meta=[('New Stage',1017,85),('Difficulty VI',1000,107)])):
            self.assertFalse(same_begin(RouteBot(g,fresh),target))
        self.assertFalse(same_begin(RouteBot(start_frame(count=6),start_reader()),target))
        self.assertFalse(same_begin(RouteBot(start_frame(locked_rows=(5,)),start_reader()),target))

    def test_begin_alone_never_authorizes_start(self):
        g=start_frame(active=5,count=5)
        r=Reader({
            vine_english.START_TITLE_BOX:[],
            vine_english.START_META_BOX:[],
            vine_english.START_BEGIN_BOX:[('Begin',1105,684)],
            (210,470,336,615):[('02',260,540)],
        })
        self.assertEqual(stage(g,r),'')
        self.assertIsNone(selected_difficulty(g,r))
        self.assertIsNone(start_button(g,r))

    def test_each_page_anchor_is_required(self):
        g=start_frame(active=5,count=5)
        for kwargs in (
                dict(title=[('carlet Gambit',180,60)]),
                dict(title=[('Scarlet Gambit',180,60),('Level Selection',210,112)],
                     meta=[('Difficulty VI',1000,107)]),
                dict(meta=[('Velvet Chamber',1017,85),('Difficulty',1000,107)]),
                dict(meta=[('Velvet Chamber',1017,85),('Difficulty IX',1000,107)]),
                dict(begin=[])):
            with self.subTest(kwargs=kwargs):
                r=start_reader(**kwargs)
                self.assertEqual(stage(g,r),'')
                self.assertIsNone(selected_difficulty(g,r))

    def test_conflicting_difficulty_or_unverified_visual_target_blocks_start(self):
        g=start_frame(active=5,count=5)
        r=start_reader(meta=[('Velvet Chamber',1017,85),('Difficulty V',1000,107)])
        self.assertEqual(stage(g,r),'start')
        self.assertIsNone(selected_difficulty(g,r))
        self.assertIsNone(start_button(g,r,expected=5))
        self.assertEqual(stage(g,start_reader()),'start')
        self.assertIsNone(selected_difficulty(canvas(),start_reader()))
        missing_actor=start_reader(actor=())
        self.assertIsNone(selected_difficulty(g,missing_actor))
        beyond=start_frame(active=6,count=5)
        self.assertIsNone(selected_difficulty(beyond,start_reader(
            meta=[('Velvet Chamber',1017,85),('Difficulty VII',1000,107)])))
        with patch('vine_route.locked',return_value=True):
            self.assertIsNone(selected_difficulty(g,start_reader()))

    def test_selection_page_rejects_spending_confirmation_text(self):
        g=start_frame(active=5,count=5)
        r=start_reader(meta=[('Velvet Chamber',1017,85),('Difficulty VI',1000,107),
                             ('Purchase',900,200)])
        self.assertEqual(stage(g,r),'')

    def test_start_next_clicks_the_ocr_begin_center_not_a_fixed_slot(self):
        g=start_frame(active=5,count=5)
        r=start_reader(begin=[('Begin',1100,686)])
        bot=RouteBot(g,r)
        self.assertTrue(start_next(bot,'start',lambda g:stage(g,r),
                                   lambda g:selected_difficulty(g,r)))
        self.assertEqual(bot.clicks,[(1100,686)])
        self.assertEqual((bot.current_level,bot.difficulty),((2,5),5))

    def test_start_next_refuses_locked_or_wrong_target_without_click(self):
        g=start_frame(active=5,count=5)
        r=start_reader()
        bot=RouteBot(g,r)
        with patch('vine_route.locked',return_value=True), \
             self.assertRaises(BotError):
            start_next(bot,'start',lambda g:stage(g,r),
                       lambda g:selected_difficulty(g,r))
        self.assertFalse(bot.clicks)
        wrong=start_frame(active=6,count=5)
        wrong_reader=start_reader(
            meta=[('Velvet Chamber',1017,85),('Difficulty VII',1000,107)])
        bot=RouteBot(wrong,wrong_reader)
        with self.assertRaises(BotError):
            start_next(bot,'start',lambda g:stage(g,wrong_reader),
                       lambda g:selected_difficulty(g,wrong_reader))
        self.assertFalse(bot.clicks)


class RouteBot:
    def __init__(self,frame,reader,current_level=None):
        self.frame=color(frame) if frame.ndim==2 else frame
        self.v=reader
        self.clicks=[]; self.reports=[]
        self.current_level=current_level; self.difficulty=None
        self.opt=SimpleNamespace(advance=False)

    def sample(self):
        return self.frame

    def wait(self,probe,reason,timeout=5,stable=2):
        a=self.frame; g=gray(a)
        try:
            result=probe(a,g)
        except Exception:
            result=None
        if not result:
            raise BotError(reason)
        return result,a

    def click(self,x,y,delay=0,*,entry_check=None):
        if entry_check and not entry_check():raise BotError('目标变化')
        self.clicks.append((x,y))

    def report(self,text):
        self.reports.append(text)


def result_reader(header=(),buttons=(),prompt=()):
    return Reader({
        vine_english.RESULT_HEADER_BOX:list(header),
        vine_english.RESULT_BUTTON_BOX:list(buttons),
        vine_english.RESULT_PROMPT_BOX:list(prompt),
    })


RESULT_FRAME=canvas()


class EnglishResultPages(TestCase):
    def test_success_stats_and_retry_pages_need_multiple_signals(self):
        stats=result_reader(
            header=[('Challenge Successful',640,180)],
            prompt=[('Click anywhere to continue',640,666)])
        self.assertEqual(stage(RESULT_FRAME,stats),'victory')
        state=vine_english.result_state(stats,RESULT_FRAME)
        self.assertEqual(state.prompt,(640,666))
        self.assertFalse(retry_page(RESULT_FRAME,stats))

        receipt=result_reader(
            header=[('Challenge Successful',640,180),('Obtained',640,260)],
            buttons=[('Retry',605,646),('Exit',413,645)])
        self.assertEqual(stage(RESULT_FRAME,receipt),'receipt')
        self.assertTrue(retry_page(RESULT_FRAME,receipt))
        self.assertFalse(loss_receipt(RESULT_FRAME,receipt))

        skipped=result_reader(
            header=[('Challenge Successful',640,180)],
            buttons=[('Retry',605,646),('Leave',413,645)])
        self.assertEqual(stage(RESULT_FRAME,skipped),'skipped')
        self.assertTrue(retry_page(RESULT_FRAME,skipped))

    def test_failure_summary_and_options_need_exact_controls(self):
        loss=result_reader(
            header=[('Challenge Failed',640,180)],
            prompt=[('Tap anywhere to continue',640,668)])
        self.assertEqual(stage(RESULT_FRAME,loss),'loss')
        self.assertEqual(vine_english.result_state(loss,RESULT_FRAME).prompt,(640,668))

        options=result_reader(
            header=[('Challenge Failed',640,180)],
            buttons=[('Retry',708,644),('Claim Rewards',850,644),('Exit',380,644)])
        self.assertEqual(stage(RESULT_FRAME,options),'lost_options')
        bot=EnglishRun(color(RESULT_FRAME),reader=options)
        bot.retry_defeat(False)
        self.assertEqual(bot.clicks,[(708,644)])

        paid=result_reader(
            header=[('Challenge Failed',640,180),('Obtained',640,260)],
            buttons=[('Retry',714,646),('Exit',380,646)])
        self.assertEqual(stage(RESULT_FRAME,paid),'loss_receipt')
        self.assertTrue(loss_receipt(RESULT_FRAME,paid))
        bot=EnglishRun(color(RESULT_FRAME),reader=paid)
        bot.retry_defeat(True)
        self.assertEqual(bot.clicks,[(714,646)])

    def test_ambiguous_or_conflicting_result_pages_fail_closed(self):
        cases=[
            result_reader(header=[('Challenge Successful',640,180)]),
            result_reader(buttons=[('Retry',605,646),('Exit',413,645)]),
            result_reader(header=[('Challenge Successful',640,180),
                                  ('Challenge Failed',640,240)],
                          buttons=[('Retry',605,646),('Exit',413,645)]),
            result_reader(header=[('Challenge Successful',640,180)],
                          buttons=[('Retry',605,646)],
                          prompt=[('Click anywhere to continue',640,666)]),
            result_reader(header=[('Challenge Successful',640,180)],
                          buttons=[('Retry',605,646),('Retry',700,646),
                                   ('Exit',413,645)]),
            result_reader(header=[('Challenge Successful',640,180)],
                          buttons=[('Retry',605,646),('Exit',413,645)],
                          prompt=[('Purchase 60',640,260)]),
        ]
        for reader in cases:
            with self.subTest(reader=reader.mapping):
                self.assertEqual(stage(RESULT_FRAME,reader),'')
                self.assertIsNone(vine_english.result_state(reader,RESULT_FRAME))

    def test_split_skip_and_exit_label_and_skip_confirmation(self):
        claim=result_reader(
            header=[('Challenge Successful',640,180)],
            buttons=[('Claim Rewards',825,642),
                     ('Skip',330,645),('and',365,645),('Exit',400,645)])
        state=vine_english.result_state(claim,RESULT_FRAME)
        self.assertEqual(state.stage,'claim')
        self.assertEqual(state.point_any('skip','leave'),(365,645))

        rows=[('Skip rewards?',640,330),('Confirm',760,480),('Cancel',520,480)]
        self.assertEqual(skip_dialog(rows),('skip',760,480))
        for bad in (
                [('Skip rewards?',640,330),('Confirm',760,480),
                 ('Skip',620,480)],
                [('Skip rewards?',640,330),('Claim',760,480)],
                [('Skip rewards? Spend 5',640,330),('Confirm',760,480)],
                [('Do not skip rewards?',640,330),('Confirm',760,480)],
                [('Skip rewards?',640,330),('Claim all',520,480),('Confirm',760,480)],
                [('Skip rewards?',640,330),('Confirm',300,480)]):
            with self.subTest(bad=bad):
                self.assertIsNone(skip_dialog(bad))

    def test_unpaid_claim_uses_ocr_skip_and_paid_claim_stops_unverified(self):
        claim_reader=result_reader(
            header=[('Challenge Successful',640,180)],
            buttons=[('Claim Rewards',825,642),('Skip and Exit',371,645)])
        bot=EnglishRun(color(RESULT_FRAME),reader=claim_reader,claim=False)
        bot.settlement()
        self.assertEqual(bot.clicks,[(371,645)])
        self.assertEqual(bot.spent,0)
        self.assertIn('已选择跳过体力奖励',bot.log[-1])

        bot=EnglishRun(color(RESULT_FRAME),reader=claim_reader,claim=True,budget=5)
        with self.assertRaisesRegex(core.BotError,'英文结算页未验证'):
            bot.settlement()
        self.assertEqual((bot.clicks,bot.spent),([],0))

    def test_controls_must_be_distinct_ordered_and_safe(self):
        header=[('Challenge Successful',640,180)]
        for row in ([('Retry',410,650),('Exit',820,650)],
                    [('Exit',410,650),('Retry',452,650)],
                    [('Exit',410,650),('Retry',820,607)],
                    [('Exit',410,650),('Retry',820,650),('Vitality Cost: 30',820,615)],
                    [('Exit',410,650),('Retry',820,650),('Pay 5',640,620)]):
            with self.subTest(row=row):
                self.assertIsNone(vine_english.result_state(
                    result_reader(header=header,buttons=row),RESULT_FRAME))

    def test_result_rechecked_before_input_on_slow_background(self):
        header=[('Challenge Successful',640,180)]
        stable=result_reader(header=header,buttons=[('Exit',402,648),('Retry',612,650)])
        for changed in ([('Exit',402,648),('Retry',712,650)],
                        [('Skip',402,648),('Claim Rewards',612,650)], []):
            bot=EnglishRun(color(RESULT_FRAME),reader=stable)
            original=bot.ui_click
            def delay(*args,**kwargs):
                bot.v=result_reader(header=header,buttons=changed)
                return original(*args,**kwargs)
            bot.ui_click=delay
            with self.assertRaisesRegex(core.BotError,'目标变化'):
                bot.after_result(True)
            self.assertFalse(bot.clicks)

    def test_after_result_retry_and_exit_use_recognized_button_centers(self):
        receipt=result_reader(
            header=[('Challenge Successful',640,180)],
            buttons=[('Retry',612,650),('Exit',402,648)])
        bot=EnglishRun(color(RESULT_FRAME),reader=receipt)
        bot.after_result(True)
        self.assertEqual(bot.clicks,[(612,650)])
        bot=EnglishRun(color(RESULT_FRAME),reader=receipt)
        bot.after_result(False)
        self.assertEqual(bot.clicks,[(402,648)])

    def test_defeat_summary_uses_ocr_prompt_center(self):
        loss=result_reader(
            header=[('Challenge Failed',640,180)],
            prompt=[('Tap anywhere to continue',610,654)])
        options=result_reader(
            header=[('Challenge Failed',640,180)],
            buttons=[('Retry',708,644),('Exit',380,644)])
        bot=EnglishRun(color(RESULT_FRAME),color(RESULT_FRAME),reader=loss)
        bot.v=SequenceReader([loss,options])
        bot.defeat_options('loss')
        self.assertEqual(bot.clicks,[(610,654)])


class SequenceReader:
    def __init__(self,readers):
        self.readers=list(readers)
        self.index=0
    def advance(self):
        if self.index+1<len(self.readers):self.index+=1
    def words(self,img,x,y,r,b,threshold=.83,scale=1.):
        return self.readers[self.index].words(img,x,y,r,b,threshold,scale)


class EnglishRun(Vine):
    def __init__(self,*frames,reader,**options):
        self.frames=list(frames)
        self.clicks=[]; self.log=[]; self.operations=[]
        super().__init__(Mock(),self.log.append,VinePlan(**options),reader)

    def sample(self):
        return self.frames[0]

    def pause(self,t):
        pass

    def click(self,x,y,delay=.19,**kwargs):
        self.clicks.append((x,y))
        return True

    def wait(self,probe,reason,timeout=5,stable=2):
        a=self.sample()
        result=None
        for _ in range(stable):
            result=probe(a,gray(a))
            if not result:raise core.BotError(reason)
        return result,a

    def ui_click(self,step,reason,*args,**kwargs):
        if kwargs.get('entry_check') and not kwargs['entry_check']():
            raise core.BotError('目标变化')
        self.clicks.append((args[0],args[1]))
        self.operations.append((step,reason))
        if len(self.frames)>1:
            self.frames.pop(0)
            if isinstance(self.v,SequenceReader):self.v.advance()
        return True


class EnglishCharacterAndEntry(TestCase):
    def test_character_page_progress_and_challenge_require_ocr_evidence(self):
        mapping={
            vine_english.CHARACTER_BOX:[('Challenge',1107,632),('Cleared 0/3',1122,660)],
            (72,178,190,296):[('02',100,200)],
            (820,600,1265,710):[('Cleared 0/3',1122,660)],
        }
        r=Reader(mapping)
        g=canvas()
        self.assertTrue(character_page(g,r))
        self.assertEqual(stage(g,r),'hero')
        self.assertEqual(progress(r,color(g),g),(0,3))
        self.assertEqual(vine_english.character_state(r,g).challenge,(1107,632))
        empty=Reader({})
        self.assertFalse(character_page(g,empty))
        self.assertEqual(stage(g,empty),'')

    def test_english_affairs_card_label_matches_only_on_menu_page(self):
        from vine_entry import card_target
        g=canvas()
        paste(g,BANK['menu'],*BANK['xy_menu'])
        # High-contrast lettering patch for the verified template fallback check.
        rows,cols=np.indices((17,45))
        g[477:494,504:549]=((rows+cols)%2*255).astype(np.uint8)
        reader=Reader({(410,442,662,602):[('ScarletGambit',526,485)]})
        self.assertEqual(card_target(g,reader),(526,485))
        reader=Reader({(410,442,662,602):[('Scarlet Gambit',526,485)]})
        self.assertEqual(card_target(g,reader),(526,485))
        g2=canvas()
        self.assertIsNone(card_target(g2,reader))
