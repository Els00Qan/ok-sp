"""Offline OCR replay for the Global client's simplified Chinese title page."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

import entry
from server_profile import ServerProfile
from tests import test_entry


MENU=[('公告',1240,181),('设置',1240,249),('登出',1242,316),('修复',1242,383),
      ('退出',1242,664),('版本号：1.0.1.21',82,682)]
BADGE=[('Asia',639,590)]
LOGO=[('白银之城',632,331)]
START=[('CLICK TO START',640,509)]


class TestAsiaTitle(unittest.TestCase):
    def test_badge_does_not_supply_a_caption_or_authorize_entry(self):
        rows=MENU+BADGE
        hint=entry.classify(rows,international=True)
        self.assertEqual(hint,entry.Cue('idle',stage='title_hint'))
        logo=entry.classify(rows+LOGO,international=True)
        self.assertTrue(logo.missing_caption)
        full=entry.classify(rows+START,international=True)
        self.assertEqual(full,entry.Cue('enter',entry.TITLE_POINT))
        self.assertFalse(full.missing_caption)
        flow=entry.Flow()
        who=(10,20)
        for cue in (hint,logo):
            self.assertFalse(flow.can_send(who,cue))
            self.assertFalse(flow.stable(who,cue))
        self.assertFalse(flow.stable(who,full))
        self.assertTrue(flow.stable(who,full))
        self.assertTrue(flow.can_send(who,full))

    def test_only_one_normalized_badge_in_its_slot(self):
        for badge in [(' ASIA ',620,580),('Ａｓｉａ',660,599),('A sia',638,591)]:
            rows=MENU+[badge,('CLICK',554,508),('TO',634,508),('START',724,508)]
            self.assertEqual(entry.classify(rows,international=True),entry.Cue('enter',entry.TITLE_POINT))
        for badges in (BADGE*2,BADGE+[('asia',71,643)],[('Asia',619,590)],[('Asia',661,590)],
                       [('Asia',640,579)],[('Asia1',640,590)],[('Europe',640,590)],[('Asia 区',640,590)]):
            for caption in ([],START):
                with self.subTest(badges=badges,caption=caption):
                    self.assertEqual(entry.classify(MENU+badges+caption,international=True),entry.Cue('idle'))

    def test_full_simplified_menu_version_and_global_game_required(self):
        rows=MENU+BADGE+START
        self.assertTrue(entry.title_obstructed(rows,cn=True))
        self.assertEqual(entry.classify(rows),entry.Cue('idle'))
        self.assertEqual(entry.classify(rows,True,international=True),entry.Cue('idle'))
        for i,item in enumerate(MENU):
            for menu in (MENU[:i]+MENU[i+1:],MENU+[item],MENU[:i]+[(item[0],10,10)]+MENU[i+1:]):
                with self.subTest(menu=menu):
                    self.assertEqual(entry.classify(menu+BADGE+START,international=True),entry.Cue('idle'))

    def test_handoff_and_obstructions_remain_visible(self):
        for label,kind in [('选择服务器','server'),('Switch Region','server'),('验证码','auth'),
                           ('登录','auth'),('用户协议','review'),('确认','idle'),('付款','idle'),
                           ('未知弹窗','idle')]:
            for caption in ([],START):
                with self.subTest(label=label,caption=caption):
                    rows=MENU+BADGE+caption+[(label,647,589)]
                    self.assertEqual(entry.classify(rows,international=True),entry.Cue(kind))

    def test_partial_caption_requires_independent_complete_read(self):
        rows=MENU+BADGE+LOGO+[('CLICK',550,509),('START',715,509)]
        for local in ([],[('TO',632,509)],START+[('登录验证',632,501)]):
            self.assertEqual(entry.classify(rows,international=True,read_title=lambda:local),entry.Cue('idle'))
        self.assertEqual(entry.classify(rows,international=True,read_title=lambda:START),
                         entry.Cue('enter',entry.TITLE_POINT))

    def test_badge_never_enables_the_generic_entry_button_fallback(self):
        for text in ('开始游戏','点击进入游戏','点击任意位置进入游戏','其他弹窗'):
            rows=MENU+BADGE+[(text,640,509)]
            self.assertEqual(entry.classify(rows,international=True),entry.Cue('idle'))
            self.assertEqual(entry.classify(rows,international=True,read_title=lambda:START),entry.Cue('idle'))
        rows=MENU+BADGE+[('CLICK',550,509),('点击进入游戏',640,617)]
        self.assertEqual(entry.classify(rows,international=True),entry.Cue('idle'))

    def test_global_loop_needs_two_new_caption_frames_after_a_wake(self):
        run=test_entry.TestEntry().replay
        profile=ServerProfile('global','Asia')
        hint=entry.classify(MENU+BADGE+LOGO,international=True)
        caption=entry.classify(MENU+BADGE+START,international=True)
        for count in (0,1,2):
            with (self.subTest(count=count),patch('entry.wake_background_title',return_value=True) as wake,
                  patch('entry._retry_background') as probe):
                frames=[(10,hint)]*20+[(10,caption)]*count
                _,clicks,_=run(frames,background=True,profile=profile,channel=entry.GLOBAL_LAUNCHER)
                self.assertEqual(clicks,[(10,entry.TITLE_POINT)] if count==2 else [])
                wake.assert_called_once()
                probe.assert_not_called()

    @patch('entry.reward_label',return_value=((),0))
    def test_session_profile_reaches_full_frame_only_and_preserves_crop_vetoes(self,_):
        task=entry.Entry()
        img=np.zeros((720,1280,3),np.uint8)
        def detect(*reads):
            reader=Mock()
            reader.words.side_effect=reads
            return task.detect(img,False,reader)
        self.assertEqual(detect([],MENU+BADGE+START),entry.Cue('idle'))
        task.server_profile=ServerProfile('cn','Asia')
        self.assertEqual(detect([],MENU+BADGE+START),entry.Cue('idle'))
        task.server_profile=ServerProfile('global')
        self.assertEqual(detect([],MENU+BADGE+START),entry.Cue('enter',entry.TITLE_POINT))
        self.assertTrue(detect([],MENU+BADGE,[],[],LOGO).missing_caption)
        self.assertEqual(detect([('未知弹窗',635,350)],MENU+BADGE+START),entry.Cue('idle'))
        self.assertEqual(detect([],MENU+BADGE,[],[],LOGO+[('未知弹窗',635,350)]),entry.Cue('idle'))
        self.assertEqual(detect([('CLICK',618,506)],MENU+BADGE+LOGO,[],[]),entry.Cue('idle'))
