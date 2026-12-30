"""Offline regressions from the independent review of PR #54."""
from itertools import count
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_ui_guard import cards_frame
from vine import FrameTimeout, PICK_CANCEL_LIMIT, PICK_RECHECKS, Vine, VinePlan, _PickCancelled, _PrePickShift, core, gray
from vine_vision import hand_layout, positions


class ReviewVine(Vine):
    """No window, capture or input. Only the card-toggle method is exercised."""
    def __init__(self, frames, *, cancelled=False):
        self.frames=list(frames)
        self.ui_calls=[]
        self.wait_calls=[]
        self.reread_calls=[]
        self.cancelled=cancelled
        self.log=[]
        reader=Mock()
        reader.words.return_value=[]
        super().__init__(Mock(),self.log.append,VinePlan(),reader)
        self.running=True

    def sample(self):
        return self.frames[0]

    def pause(self, delay):
        pass

    def ui_click(self, step, *args, **kwargs):
        self.ui_calls.append(step)
        return False if self.cancelled else None

    def table_wait(self, phase, *args, **kwargs):
        self.wait_calls.append(phase)
        return super().table_wait(phase,*args,**kwargs)

    def reread(self, phase, *args, **kwargs):
        self.reread_calls.append(phase)
        raise AssertionError('unexpected passive reread: '+phase)


class NoWaitVine(ReviewVine):
    """A cancelled pre-press gesture must not enter table_wait at all."""
    def table_wait(self, phase, *args, **kwargs):
        self.wait_calls.append(phase)
        raise AssertionError('unexpected table_wait: '+phase)


class ToggleCardReview(TestCase):
    def test_each_cancel_yields_but_does_not_terminate_the_deal(self):
        frame=cards_frame(8)
        bot=NoWaitVine([frame],cancelled=True)
        layout=hand_layout(gray(frame))
        with patch('vine.time') as clock:
            clock.monotonic.side_effect=count(0,.1)
            for i in range(PICK_CANCEL_LIMIT+2):
                chosen,target=((),(2,)) if i%2==0 else ((2,),())
                with self.assertRaises(core.AbortRequested) as err:
                    bot._toggle_card(2,layout,chosen,target,lambda a,g:chosen)
                self.assertFalse(err.exception.final)
        self.assertIn('自动复核',str(err.exception))
        self.assertEqual(len(bot.ui_calls),PICK_CANCEL_LIMIT+2)

    def test_cancelled_prepress_gesture_is_bounded_and_retryable(self):
        frame=cards_frame(8)
        layout=hand_layout(gray(frame))
        bot=NoWaitVine([frame],cancelled=True)
        with patch('vine.time') as clock:
            clock.monotonic.side_effect=count(0,.1)
            with self.assertRaisesRegex(core.AbortRequested,'取消原点击') as raised:
                bot._toggle_card(2,layout,(),(2,),lambda a,g:(1,))
        self.assertFalse(raised.exception.final)
        self.assertEqual(bot.ui_calls,['select'])
        self.assertEqual(bot.wait_calls,[])
        self.assertEqual(bot.reread_calls,[])

    def test_cancelled_prepress_delayed_target_returns_without_reclick(self):
        frame=cards_frame(8)
        layout=hand_layout(gray(frame))
        bot=NoWaitVine([frame],cancelled=True)
        states=iter([(1,),(1,),(2,),(2,)])
        with patch('vine.time') as clock:
            clock.monotonic.side_effect=count(0,.1)
            result=bot._toggle_card(2,layout,(),(2,),lambda a,g:next(states,(2,)))
        self.assertIs(result,frame)
        self.assertEqual(bot.ui_calls,['select'])
        self.assertEqual(bot.wait_calls,[])
        self.assertEqual(bot.reread_calls,[])

    def test_post_click_changed_selection_yields_instead_of_rereading(self):
        frame=cards_frame(8)
        layout=hand_layout(gray(frame))
        bot=ReviewVine([frame])
        with patch('vine.time') as clock:
            clock.monotonic.side_effect=count(0,.1)
            with self.assertRaisesRegex(core.AbortRequested,'未继续') as raised:
                bot._toggle_card(2,layout,(),(2,),lambda a,g:(1,))
        self.assertFalse(raised.exception.final)
        self.assertEqual(bot.ui_calls,['select'])
        self.assertIn('选牌动画',bot.wait_calls)
        self.assertEqual(bot.reread_calls,[])

    def test_persistent_post_click_layout_mismatch_is_bounded(self):
        original=cards_frame(8)
        shifted=cards_frame(8,dx=-7)
        layout=hand_layout(gray(original))
        bot=ReviewVine([shifted])
        with patch('vine.time') as clock:
            clock.monotonic.side_effect=count(0,.1)
            with self.assertRaisesRegex(core.AbortRequested,'布局变化') as raised:
                bot._toggle_card(2,layout,(),(2,),lambda a,g:())
        self.assertFalse(raised.exception.final)
        self.assertEqual(bot.ui_calls,['select'])
        self.assertIn('选牌动画',bot.wait_calls)
        self.assertEqual(bot.reread_calls,[])


class ResumeSelection(TestCase):
    hand=('AY','AY','KY','KY','TY','9Y','8Y','2G')
    counts=(13,0,25000,3,4,14)
    goal=(0,1,2,3,4)

    def session(self):
        bot=ReviewVine([cards_frame(8)])
        bot.b.deadline=1234
        bot.b.payment_check=None
        bot.delays=[]
        bot.pause=bot.delays.append
        return bot

    def recover(self,bot,lifts,*,hand=None,nums=None,seals=None):
        with (patch('vine.stage',return_value='table'),patch('vine.check_spacing'),
              patch('vine.read_hand',return_value=hand or self.hand),
              patch('vine.counters',return_value=nums or self.counts),
              patch('vine.lifted',return_value=lifts),
              patch('vine.stamps',return_value=seals or {})):
            return bot._select_for_play(self.hand,self.goal,self.counts,{})

    def test_seven_cancels_and_a_prepress_shift_keep_the_first_four_lifts(self):
        bot=self.session()
        bot.set_selection=Mock(side_effect=[_PickCancelled('忙') for _ in range(7)]
                               +[_PrePickShift('位置变化'),'ok'])
        self.assertEqual(self.recover(bot,(0,1,2,3)),'ok')
        self.assertEqual([c.args[1] for c in bot.set_selection.call_args_list],
                         [()]+[(0,1,2,3)]*8)
        self.assertEqual([d for d in bot.delays if d>=1],[3,5]+[8]*6)
        self.assertEqual(bot.b.deadline,1234+3+5+8*6)

    def test_read_gap_before_first_toggle_reacquires_the_original_hand(self):
        bot=self.session()
        bot.wait=Mock(side_effect=FrameTimeout('手牌淡出'))
        bot.reread=Vine.reread.__get__(bot)
        original=bot.poll
        polls=[]
        def poll(*args):
            polls.append(1)
            if len(polls)>PICK_RECHECKS:return original(*args)
        bot.poll=poll
        self.assertIs(self.recover(bot,self.goal),bot.frames[0])
        self.assertEqual(bot.delays[:6],[3.,5.,8.,8.,8.,3.])
        self.assertEqual(bot.ui_calls,[])

    def test_missing_feedback_after_submission_never_yields_a_replay(self):
        bot=self.session()
        bot.poll=Mock(return_value=None)
        for submitted,reacquire in ((True,True),(False,False)):
            bot.last_play=(self.counts,self.hand) if submitted else None
            with self.assertRaises(core.AbortRequested) as blocked:
                Vine.reread(bot,'反馈',Mock(),'未确认',table=True,limit=2,reacquire=reacquire)
            self.assertTrue(blocked.exception.final)
        self.assertEqual(bot.ui_calls,[])

    def test_late_fifth_lift_never_clicks_it_again(self):
        bot=self.session()
        bot.set_selection=Mock(side_effect=_PickCancelled('等待反馈'))
        self.assertIs(self.recover(bot,self.goal),bot.frames[0])
        bot.set_selection.assert_called_once()

    def test_changed_hand_selection_counts_or_seal_cannot_reuse_a_plan(self):
        for lifts,fields in [((0,5),{}),((0,),dict(hand=('2G',)*8)),
                             ((0,),dict(nums=(13,15,25000,3,3,14))),
                             ((0,),dict(seals={'rose':1}))]:
            bot=self.session()
            bot.set_selection=Mock(side_effect=_PickCancelled('等待反馈'))
            with patch('vine.time') as clock,self.assertRaises(_PickCancelled):
                clock.monotonic.side_effect=count(0,.3)
                self.recover(bot,lifts,**fields)
            bot.set_selection.assert_called_once()

    def test_stop_during_backoff_is_final(self):
        bot=self.session()
        bot.set_selection=Mock(side_effect=_PickCancelled('等待反馈'))
        bot.pause=Mock(side_effect=core.AbortRequested('已停止'))
        with self.assertRaisesRegex(core.AbortRequested,'已停止') as err:
            self.recover(bot,())
        self.assertTrue(err.exception.final)
        bot.set_selection.assert_called_once()

    def test_no_retry_during_a_pending_submit_or_payment(self):
        for mode in ('submit','payment'):
            bot=self.session()
            if mode=='submit':bot.last_play=self.counts,self.hand
            else:bot.b.payment_check=Mock()
            bot.set_selection=Mock(side_effect=_PickCancelled('等待反馈'))
            with self.assertRaises(_PickCancelled):
                self.recover(bot,())
            self.assertFalse(bot.delays)
            bot.set_selection.assert_called_once()


class RankLayoutReview(TestCase):
    def test_tilted_first_down_rank_does_not_move_the_rest_of_the_hand(self):
        import numpy as np
        import vine_vision as vv
        for start in (2,3,4):
            for tilt,dy in ((3,-1),(4,-2),(-3,-1),(-4,-2)):
                scores=np.zeros((25,611),np.float32)
                for j,x in enumerate(positions(8)[start:],start):
                    dx=tilt if j==start else -int(j==7)
                    scores[12+(dy if j==start else 0),x+2-320+dx]=.94
                with patch('vine_vision._rank_scores',return_value=scores):
                    fit=vv._rank_layout.__wrapped__(8,b'')
                self.assertTrue(vv.HandLayout(tuple(positions(8))).matches(fit))

    def test_tilt_cannot_hide_a_shift_of_the_other_three_cards(self):
        import numpy as np
        import vine_vision as vv
        scores=np.zeros((25,611),np.float32)
        for j,x in enumerate(positions(8)[4:],4):
            scores[11 if j==4 else 12,x+2-320+(8 if j==4 else 5)]=.94
        with patch('vine_vision._rank_scores',return_value=scores):
            fit=vv._rank_layout.__wrapped__(8,b'')
        self.assertEqual(fit.xs,tuple(x+5 for x in positions(8)))
    def test_hover_after_four_lifts_does_not_project_noise_across_hidden_slots(self):
        import numpy as np
        import vine_vision as vv
        def fit(deltas):
            scores=np.zeros((25,611),np.float32)
            for x,dx in zip(positions(8)[4:],deltas):
                scores[12,x+2-320+dx]=.98
            with patch('vine_vision._rank_scores',return_value=scores):
                return vv._rank_layout.__wrapped__(8,b'')
        base=vv.HandLayout(tuple(positions(8)))
        self.assertTrue(base.matches(fit((2,0,0,-1))))
        self.assertTrue(base.matches(fit((-2,0,0,1))))
        self.assertFalse(base.matches(fit((5,5,5,5))))
        self.assertFalse(base.matches(fit((6,5,4,3))))

    def test_two_to_three_px_transition_does_not_snap_to_another_layout(self):
        before=cards_frame(10,dx=-2,dy=-2,pitch=0)
        after=cards_frame(10,dx=-3,dy=-2,pitch=0,picked=(4,))
        first=hand_layout(gray(before),10)
        second=hand_layout(gray(after),10)
        self.assertEqual((first.xs,first.dy),(tuple(x-2 for x in positions(10)),-2))
        self.assertEqual((second.xs,second.dy),(tuple(x-3 for x in positions(10)),-2))
        self.assertTrue(first.matches(second))

    def test_five_raised_cards_keep_small_calibrated_shift(self):
        before=cards_frame(10,dx=-2,dy=-2,pitch=0)
        after=cards_frame(10,dx=-2,dy=-2,pitch=0,picked=(5,6,7,8,9))
        first=hand_layout(gray(before),10)
        second=hand_layout(gray(after),10)
        self.assertEqual((first.xs,first.dy),(tuple(x-2 for x in positions(10)),-2))
        self.assertEqual((second.xs,second.dy),(tuple(x-2 for x in positions(10)),-2))
        self.assertTrue(first.matches(second))

    def test_half_hand_with_pitch_slope_matches_the_unraised_row(self):
        before=cards_frame(10)
        after=cards_frame(10,picked=(5,6,7,8,9))
        first=hand_layout(gray(before),10)
        second=hand_layout(gray(after),10)
        expected=tuple(x+13-j for j,x in enumerate(positions(10)))
        self.assertEqual((first.xs,first.dy),(expected,8))
        self.assertEqual((second.xs,second.dy),(expected,8))
        self.assertTrue(first.matches(second))
