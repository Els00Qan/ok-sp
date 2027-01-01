"""Selection, preview and final dispatch checks on two pairs."""
from itertools import count
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from tests.test_ui_guard import cards_frame
from tests.test_vine_takeover import TimedRun, screen
from vine import ResumablePageChange, core, gray, match, stage
from vine_rules import Choice
from vine_vision import lifted, positions, preview, read_hand


# Slots 2 and 3 are eights, slots 4 and 5 are sevens (1-based UI slots).
HAND=('TB','8Y','8R','7R','7G','5Y','4Y','3Y')
PICKS=(1,2,3,4)
NUMS=(2,100,500,2,3,12)


def branch_frame(picked=PICKS):
    with patch('tests.test_ui_guard.CARDS',HAND):
        return cards_frame(8,dx=0,dy=0,pitch=0,picked=picked)


class PreviewOcr(TestCase):
    def test_double_pair_preview_normalization_keeps_known_ocr_tolerance(self):
        img=np.zeros((720,1280,3),np.uint8)
        cases=(
            ('双发','双发'),
            # Current split(' ') tolerance. Real Vision.words strips spaces
            # inside each row, so replay the actual OCR row before proposing
            # any production change for score/level suffixes.
            ('双发 80×6','双发'),
            ('双发1级','双发'),
            ('双发l级','双发'),
            ('双发I级','双发'),
            ('双发|级','双发'),
            ('双发丨级','双发'),
            ('双发80','双发'),
            ('成对','成对'),
        )
        for raw,expected in cases:
            with self.subTest(raw=raw):
                reader=Mock()
                reader.words.return_value=[(raw,640,70)]
                self.assertEqual(preview(reader,img),expected)

    def test_preview_keeps_the_verified_ocr_roi_and_threshold(self):
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        reader.words.return_value=[('双发',640,70)]
        self.assertEqual(preview(reader,img),'双发')
        reader.words.assert_called_once_with(img,557,57,724,89,.72,3)


class BranchHandTemplates(TestCase):
    def test_double_pair_slots_read_and_lift_with_packaged_templates(self):
        frame=branch_frame()
        self.assertEqual(stage(gray(frame)),'table')
        self.assertEqual(lifted(gray(frame)),PICKS)
        self.assertEqual(read_hand(frame,allow_selected=True,known=HAND),HAND)

    def test_missing_lift_strip_breaks_the_selection_match(self):
        frame=branch_frame()
        broken=frame.copy()
        x=positions(8)[PICKS[-1]]
        broken[496:521,x:x+59]=40
        self.assertNotEqual(lifted(gray(broken)),PICKS)


class PreviewTrace(TestCase):
    def setUp(self):
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.2)
        self.enterContext(patch('vine.read_hand',return_value=HAND))
        self.enterContext(patch('vine.counters',return_value=NUMS))
        self.enterContext(patch('vine.quill_marks',return_value={}))
        self.enterContext(patch('vine.stamps',return_value={}))
        self.enterContext(patch('vine.informants',return_value=()))
        self.picked=branch_frame()
        self.shop=screen('shop','next')

    def bot(self,*frames):
        b=TimedRun(*frames)
        b.running=True
        b.b.payment_check=None
        b.b.deadline=1200.
        b.round=2
        b.levels={}
        b.read_levels=False
        return b

    def test_after_discard_double_pair_preview_recovers_and_submits_once(self):
        b=self.bot(self.picked,self.picked)
        with patch('vine.plan',return_value=('',Choice('双发',PICKS,164))), \
             patch('vine.preview',side_effect=['','双发','双发']) as shown, \
             patch.object(b,'set_selection',return_value=self.picked) as select:
            b.play(self.picked)
        self.assertEqual(select.call_count,1)
        self.assertEqual(shown.call_count,3)
        self.assertEqual(b.clicks,[(817,462)])
        self.assertEqual(b.played['双发'],1)
        self.assertEqual(b.last_play,(NUMS,HAND))
        self.assertEqual(b.pending_draw,(False,PICKS))

    def test_consistent_mismatch_does_not_toggle_a_full_hand_or_loop(self):
        b=self.bot(self.picked)
        with patch('vine.plan',return_value=('',Choice('双发',PICKS,164))), \
             patch('vine.preview',return_value='成对'), \
             patch.object(b,'set_selection',return_value=self.picked) as select:
            with self.assertRaisesRegex(core.BotError,'未出牌'):
                b.play(self.picked)
        self.assertEqual(select.call_count,1)
        self.assertFalse(b.clicks)
        self.assertIsNone(b.last_play)
        self.assertIsNone(b.pending_draw)

    def test_persistent_preview_mismatch_at_click_refuses_and_logs_fields(self):
        b=self.bot(self.picked,self.picked)
        sent=[]
        def click(x,y,delay=.19,**kwargs):
            check=kwargs.get('entry_check')
            if check is not None and not check():
                raise core.AbortRequested('未确认原手牌或出牌状态，已暂停，未重复提交')
            sent.append((x,y))
            return True
        b.click=click
        calls=iter(('双发','','','','',''))
        def shown(*args):
            return next(calls,'')
        with patch('vine.plan',return_value=('',Choice('双发',PICKS,164))), \
             patch('vine.preview',side_effect=shown), \
             patch.object(b,'set_selection',return_value=self.picked), \
             self.assertLogs('coffee_bot',level='WARNING') as logs:
            with self.assertRaisesRegex(core.AbortRequested,'未确认原手牌'):
                b.play(self.picked)
        self.assertFalse(sent)
        output='\n'.join(logs.output)
        self.assertIn('红藤提交前核对未通过',output)
        self.assertIn("预览='' 期望='双发'",output)
        self.assertIsNone(b.b.vine_press_check)

    def test_hover_occluded_play_button_in_press_ready_still_submits(self):
        hovered=self.picked.copy()
        hovered[448:472,778:822]=245
        self.assertFalse(match(gray(hovered),'play',.73))
        b=self.bot(self.picked)
        sent=[]
        def click(x,y,delay=.19,**kwargs):
            entry=kwargs.get('entry_check')
            self.assertTrue(entry())
            # Simulate pointer moving onto SUBMIT_POINTS['play']: hover/cursor
            # alters button pixels before press_ready() runs.
            b.frames[0]=hovered
            self.assertTrue(b.b.vine_press_check())
            sent.append((x,y))
            return True
        b.click=click
        with patch('vine.plan',return_value=('',Choice('双发',PICKS,164))), \
             patch('vine.preview',return_value='双发'), \
             patch.object(b,'set_selection',return_value=self.picked):
            b.play(self.picked)
        self.assertEqual(sent,[(817,462)])
        self.assertEqual(b.played['双发'],1)
        self.assertIsNone(b.b.vine_press_check)

    def test_press_ready_still_refuses_and_logs_when_selection_changes(self):
        unpicked=branch_frame(picked=())
        b=self.bot(self.picked)
        sent=[]
        def click(x,y,delay=.19,**kwargs):
            entry=kwargs.get('entry_check')
            self.assertTrue(entry())
            # Simulate selection dropping before mouse press.
            b.frames[0]=unpicked
            if not b.b.vine_press_check():
                b.last_play=b.pending_draw=None
                return False
            sent.append((x,y))
            return True
        b.click=click
        with patch('vine.plan',return_value=('',Choice('双发',PICKS,164))), \
             patch('vine.preview',return_value='双发'), \
             patch.object(b,'set_selection',return_value=self.picked), \
             self.assertLogs('coffee_bot',level='WARNING') as logs:
            with self.assertRaisesRegex(core.BotError,'提交前画面变化'):
                b.play(self.picked)
        self.assertFalse(sent)
        output='\n'.join(logs.output)
        self.assertIn('红藤按下前核对未通过',output)
        self.assertIn('选中=()',output)
        self.assertIsNone(b.b.vine_press_check)

    def test_preview_strips_duan_suffix_without_space(self):
        for raw,expected in (('成对1段','成对'),('成对 1段','成对'),('双发1级','双发')):
            v=Mock()
            v.words.return_value=[(raw,620,72)]
            self.assertEqual(preview(v,self.picked),expected)

    def test_mid_round_takeover_infers_alliance_from_flush_preview(self):
        # Slots 1,2,3,5,6 in HAND are 8Y,8R,7R,5Y,4Y: without alliance it's 成对,
        # with alliance (Y+R unified) it's 同族.
        flush_picks=(1,2,3,5,6)
        picked_frame=branch_frame(picked=flush_picks)
        b=self.bot(picked_frame)
        with patch('vine.plan',return_value=('',Choice('成对',flush_picks,80))), \
             patch('vine.preview',return_value='同族'), \
             patch.object(b,'set_selection',return_value=picked_frame):
            with self.assertRaisesRegex(ResumablePageChange,'同盟'):
                b.play(picked_frame)
        self.assertIn('同盟',b.owned)
        self.assertFalse(b.clicks)

    def test_repeated_identical_preview_mismatch_aborts_instead_of_looping(self):
        b=self.bot(self.picked)
        with patch('vine.plan',return_value=('',Choice('双发',PICKS,164))), \
             patch('vine.preview',return_value='成对'), \
             patch.object(b,'set_selection',return_value=self.picked):
            with self.assertRaisesRegex(core.BotError,'未出牌'):
                b.play(self.picked)
            with self.assertRaisesRegex(core.AbortRequested,'持续与计算牌型不一致'):
                b.play(self.picked)

    def test_same_preview_conflict_survives_worker_restart(self):
        """Each automatic retry builds a fresh bot in Coffee.run."""
        from coffee import Coffee
        from vine import VinePlan
        task=Coffee()
        end=[]
        task.finished.connect(end.append)
        bots=[self.bot(self.picked) for _ in range(3)]
        for b in bots:
            b.started=1
            b.done=0
            b.deal_stage='playing'
            b.set_selection=Mock(return_value=self.picked)
            b.run=Mock(side_effect=lambda b=b:b.play(self.picked))
        with (patch('coffee.locate',return_value=123),patch('coffee.read_only',return_value=False),
              patch('coffee.core.load_config'),patch('coffee.Vision'),patch('coffee.Capture'),
              patch('coffee.Bridge'),patch('coffee.Vine',side_effect=bots) as builds,
              patch('coffee.pythoncom.CoInitializeEx'),patch('coffee.pythoncom.CoUninitialize'),
              patch('coffee.resilience.wait_for_retry',side_effect=[True,True,False]) as wait,
              patch('vine.plan',return_value=('',Choice('双发',PICKS,164))),
              patch('vine.preview',return_value='成对')):
            task.run(True,VinePlan())
        self.assertEqual(builds.call_count,2,(end,wait.call_count))
        self.assertEqual(wait.call_count,1)
        self.assertEqual(len(end),1)
        self.assertIn('持续与计算牌型不一致',end[0])
        self.assertFalse(any(b.clicks for b in bots))

    def test_new_deal_forgets_previous_conflict(self):
        b=self.bot(self.picked)
        with (patch('vine.plan',return_value=('',Choice('双发',PICKS,164))),
              patch('vine.preview',return_value='成对'),
              patch.object(b,'set_selection',return_value=self.picked)):
            with self.assertRaisesRegex(core.BotError,'未出牌'):
                b.play(self.picked)
        self.assertIsNotNone(b._preview_mismatch)
        b.clear_deal()
        self.assertIsNone(b._preview_mismatch)

    def test_an_ordinary_double_pair_is_not_evidence_of_alliance(self):
        b=self.bot(self.picked)
        with (patch('vine.plan',return_value=('',Choice('成对',PICKS,80))),
              patch('vine.preview',return_value='双发'),
              patch.object(b,'set_selection',return_value=self.picked)):
            with self.assertRaisesRegex(core.BotError,'未出牌'):
                b.play(self.picked)
        self.assertNotIn('同盟',b.owned)
        self.assertFalse(b.clicks)
