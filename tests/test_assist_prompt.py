"""Assisted-parry dialog recognition and input safety. No live window or account."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

import assist_prompt
import daily
from daily_vision import Plan
from viewport import Viewport, task_frame


QUESTION='是否开启辅助化解？即使暂不开启，后续也可在设置中自行更改'
TITLE=('模式切换',346,218)
BODY=(QUESTION,640,351)
LEFT=('取消',525,485)
RIGHT=('确认',754,485)


def dialog():
    image=np.full((720,1280,3),25,np.uint8)
    image[202:237,290:432]=(103,44,27)
    image[212:223,310:384]=243
    image[346:358,395:886]=245
    image[468:502,425:628]=7
    image[468:502,654:856]=(173,218,232)
    return image


def ocr(rows=(BODY,LEFT,RIGHT),title=TITLE,line=BODY):
    def words(img,x,*_):
        return {295:[title],292:list(rows),345:[line]}[x]
    v=Mock()
    v.words.side_effect=words
    return v


class AssistRecognition(unittest.TestCase):
    def test_full_dialog_only_cancel_never_confirm(self):
        for rows in ((RIGHT,BODY,LEFT), (LEFT,(QUESTION[:9],459,352),(QUESTION[9:],712,349),RIGHT)):
            self.assertEqual(assist_prompt.cancel_point(ocr(rows),dialog()),(525,485))

    def test_unrelated_or_ambiguous_dialog_is_never_clicked(self):
        for rows in [(LEFT,RIGHT),(BODY,LEFT),(BODY,RIGHT),
                     (BODY,LEFT,RIGHT,('消耗30体力',624,415)),
                     (BODY,('确认',525,485),('取消',754,485)),
                     (BODY,LEFT,('购买',754,485)),(BODY,('取清',525,485),RIGHT),
                     (BODY,('取消',598,485),RIGHT),(BODY,LEFT,('确认',754,427)),
                     (('是否开启辅助化解？',640,351),LEFT,RIGHT),
                     ((QUESTION.replace('辅助化解','进攻辅助'),640,351),LEFT,RIGHT),
                     ((QUESTION+'确认退出',640,351),LEFT,RIGHT),
                     (('是否放弃奖励并退出？',640,351),LEFT,RIGHT)]:
            with self.subTest(rows=rows):
                self.assertIsNone(assist_prompt.cancel_point(ocr(rows),dialog()))
        for title in (('提示',346,218),('模式切换',640,218),('模式切换',346,258)):
            self.assertIsNone(assist_prompt.cancel_point(ocr(title=title),dialog()))

    def test_partial_line_requires_a_complete_second_read(self):
        rows=((QUESTION.replace('自行','自'),640,351),LEFT,RIGHT)
        self.assertEqual(assist_prompt.cancel_point(ocr(rows),dialog()),(525,485))
        self.assertIsNone(assist_prompt.cancel_point(ocr(rows,line=rows[0]),dialog()))

    def test_regular_frames_skip_ocr(self):
        reader=ocr()
        for image in (None,np.zeros((720,1280,3),np.uint8),np.full((720,1280,3),180,np.uint8),
                      np.zeros((720,1280),np.uint8),np.zeros((1440,2560,3),np.uint8)):
            self.assertIsNone(assist_prompt.cancel_point(reader,image))
        reader.words.assert_not_called()

    def test_extended_viewports_click_the_physical_left_button(self):
        for y,x in ((0,0),(40,0),(120,0),(0,216)):
            with self.subTest(y=y,x=x):
                raw=np.pad(dialog(),((y,y),(x,x),(0,0)),mode='edge')
                layout=Viewport.detect(raw)
                image=task_frame(layout.frame(raw))
                point=assist_prompt.cancel_point(ocr(),image,layout)
                self.assertIsNotNone(point)
                px,py=layout.point(*[n*2 for n in point])
                self.assertLessEqual(abs(px-(525+x)),1)
                self.assertLessEqual(abs(py-(485+y)),2)

    def test_restart_recognizes_the_modal_without_assuming_a_battle(self):
        self.assertEqual(daily.start_stage(dialog(),ocr(),Plan(budget=30)),'assist_prompt')
        self.assertEqual(daily.start_stage(dialog(),ocr(),Plan(budget=0)),'')
        self.assertEqual(daily.start_stage(dialog(),ocr([LEFT,RIGHT]),Plan(budget=30)),'')


class AssistFlow(unittest.TestCase):
    """Use Route's normal two-frame recognition, refresh and input code."""
    def setUp(self):
        self.now=1.
        self.modal=dialog()
        self.world=np.zeros_like(self.modal)
        self.image=self.modal
        self.events=[]
        self.foreground=True
        self.persist=False
        self.before=None
        r=self.route=daily.Route.__new__(daily.Route)
        r.plan=Plan(budget=30,background=True)
        r.book=daily.Ledger(r.plan)
        r.h=12345
        r.job=None
        r.reader=ocr()
        r.attack=Mock()
        r.attack.sustain.return_value=False
        r.valid=Mock(return_value=True)
        r.epoch=0
        r.shape=Viewport(720,1280)
        r.note=Mock()
        r.wait=self.tick
        r.frame=self.frame
        self.enterContext(patch('daily.clock',side_effect=lambda:self.now))
        self.enterContext(patch('daily.w.GetForegroundWindow',side_effect=lambda:r.h if self.foreground else 0))
        self.enterContext(patch('daily.perform',side_effect=self.dispatch))
        self.enterContext(patch('daily.background_input',side_effect=self.dispatch))

    def tick(self,seconds):
        self.now+=seconds

    def frame(self,*args):
        self.tick(.04)
        self.route.stamp=self.now
        self.route.last_background=not self.foreground
        return self.image

    def dispatch(self,h,move,seen,cfg,valid,shape):
        self.assertEqual(h,self.route.h)
        if move=='click':
            self.assertEqual(seen.point,(1050,970))
            self.assertTrue(self.route.attack.release.called)
            if self.before:self.before()
            attempt=cfg['attempt']
            if not attempt.before_press():return False
            attempt.pressed=True
            if not self.persist:self.image=self.world
        self.events.append(move)
        return True

    def test_battle_releases_attack_and_requires_two_new_take_frames(self):
        r=self.route
        with (patch('daily.Guard') as guard,patch('daily.dv.scene',return_value=''),
              patch('daily.dv.weekly_complete',return_value=False),
              patch('daily.dv.prompt',side_effect=lambda img,*_:img is self.world) as prompt):
            guard.return_value.observe.return_value=None
            r.battle(resume='loot')
        self.assertEqual(self.events,['click','F'])
        self.assertEqual(guard.return_value.observe.call_count,2)
        self.assertTrue(all(c.args[0] is self.world for c in prompt.call_args_list))
        self.assertFalse(r.book.pending)
        self.assertEqual(r.book.confirmed,0)

    def test_background_reacquires_marker_before_walking(self):
        self.foreground=False
        r=self.route
        reward=daily.RewardApproach()
        reward.prior=(410,217)
        reward.missing_since=0
        reward.still_scans=3
        reward.manual_since=1
        reward.scans=4
        with (patch('daily.dv.navigation',return_value='world'),
              patch('daily.dv.marker',return_value=(640,205)),
              patch('daily.dv.prompt',return_value=False)):
            self.assertFalse(reward.step(r,self.frame(),8))
            self.assertEqual(self.events,['click'])
            self.assertIsNone(reward.prior)
            self.assertIsNone(reward.manual_since)
            self.assertEqual((reward.still_scans,reward.scans),(0,4))
            reward.step(r,self.frame(),9)
            self.assertEqual(self.events,['click'])
            reward.step(r,self.frame(),10)
            self.assertEqual(self.events,['click','walk'])

    def test_weekly_prompt_cannot_reuse_an_old_interaction(self):
        reward=daily.RewardApproach(weekly=True)
        reward.prior='take'
        with (patch('daily.dv.weekly_complete',return_value=True),
              patch('daily.dv.navigation',return_value=''),patch('daily.dv.prompt',return_value=True)):
            for elapsed in (2.,3.):self.assertFalse(reward.step(self.route,self.frame(),elapsed))
            self.assertEqual(self.events,['click'])
            self.assertTrue(reward.step(self.route,self.frame(),4.))
            self.assertEqual(self.events,['click','F'])

    def test_manual_dismissal_before_verification_never_clicks(self):
        self.image=self.world
        daily.cancel_assist_prompt(self.route)
        self.assertFalse(self.events)

    def test_unreadable_dialog_freezes_combat_and_camera(self):
        r=self.route
        r.reader=ocr([LEFT,RIGHT])
        with self.assertRaises(daily.roam.ReviewRequired):
            r.battle(resume='battle')
        r.attack.release.assert_called()
        r.attack.sustain.assert_not_called()
        self.assertFalse(self.events)

    def test_popup_changed_under_cursor_is_not_pressed(self):
        self.before=lambda:setattr(self.route,'reader',ocr((('是否确认退出',640,351),LEFT,RIGHT)))
        with self.assertRaises(RuntimeError):daily.cancel_assist_prompt(self.route)
        self.assertFalse(self.events)

    def test_manual_close_under_cursor_needs_two_fresh_game_frames(self):
        self.before=lambda:setattr(self,'image',self.world)
        with (patch('daily.active',return_value=False),patch('daily.dv.weekly_complete',return_value=False),
              patch('daily.dv.prompt',return_value=False),patch('daily.dv.navigation',return_value='world') as nav):
            daily.cancel_assist_prompt(self.route)
        self.assertEqual(nav.call_count,2)
        self.assertFalse(self.events)

    def test_unknown_replacement_under_cursor_cannot_resume(self):
        self.before=lambda:setattr(self,'image',self.world)
        with (patch('daily.active',return_value=False),patch('daily.dv.weekly_complete',return_value=False),
              patch('daily.dv.prompt',return_value=False),patch('daily.dv.navigation',return_value='')):
            with self.assertRaises(daily.roam.ReviewRequired):daily.cancel_assist_prompt(self.route)
        self.assertFalse(self.events)

    def test_capture_epoch_change_blocks_press(self):
        self.before=lambda:setattr(self.route,'epoch',self.route.epoch+1)
        with self.assertRaises(RuntimeError):daily.cancel_assist_prompt(self.route)
        self.assertFalse(self.events)

    def test_persistent_modal_stops_after_one_press_without_camera_input(self):
        self.persist=True
        with self.assertRaisesRegex(daily.roam.ReviewRequired,'未重复点击'):
            self.route.battle(resume='loot')
        self.assertEqual(self.events,['click'])

    def test_pending_bill_is_never_touched(self):
        self.route.book.pending=30
        with self.assertRaises(daily.roam.ReviewRequired):daily.cancel_assist_prompt(self.route)
        self.assertFalse(self.events)
        self.assertEqual(self.route.book.pending,30)

    def test_restart_rechecks_underlying_stage_before_takeover(self):
        r=self.route
        r.cam=Mock()
        r.takeover=Mock(side_effect=RuntimeError('end of clip'))
        with (patch('daily.dv.navigation',return_value='world'),
              patch('daily.dv.weekly_complete',return_value=False),patch('daily.active',return_value=False),
              patch('daily.dv.prompt',side_effect=lambda image,*_:image is self.world)):
            with self.assertRaisesRegex(RuntimeError,'end of clip'):r.execute()
        r.takeover.assert_called_once_with('loot')
        self.assertEqual(self.events,['click'])

    def test_auto_rotation_interrupts_before_processing_the_blocked_frame(self):
        r=self.route
        r.job=Mock(rotation_plan={'instances':True})
        director=Mock()
        with (patch('daily.Guard') as guard,patch('daily.dv.scene',return_value='claim')):
            guard.return_value.observe.return_value=None
            guard.return_value.pending=None
            r._battle('battle',director)
        self.assertEqual(self.events,['click'])
        self.assertEqual(director.interrupt.call_args_list[0].kwargs,{})
        self.assertIs(guard.return_value.observe.call_args.args[0],self.world)
        director.control.assert_not_called()
