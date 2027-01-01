"""A native in-room reset is neither a new reservation nor an early checkout."""
import unittest
from unittest.mock import Mock,patch

import numpy as np

from hotel_resume import DoorRecovery,unstuck_button


class HotelReset(unittest.TestCase):
    def setUp(self):
        self.v=Mock()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.ctx=('辉煌岁月层级',4)
        self.rows={18:[('暂停中',113,59),('进度',55,125),('3/12',61,148)],
                   27:[('辉煌岁月层级难度IV',109,222)],
                   22:[('继续',112,538),('保留进度',127,597),('退出战斗',127,656)],
                   24:[('辉煌岁月层级难度IV',108,169)],
                   1107:[('脱离卡死',1202,660)]}
        self.v.words.side_effect=lambda img,x,*_:self.rows.get(x,[])
        self.r=DoorRecovery()

    def pause(self,first=True,second=True):
        def watch(t,allowed):
            self.img[286:334,566:622]=int(t*50)%255
            return self.r.watch(3,True,t,entry=self.ctx,total_rooms=12,
                                allow_unstuck=allowed,img=self.img)
        self.assertIsNone(watch(1.,first))
        self.assertFalse(watch(11.1,first).action)
        self.assertEqual(watch(11.4,second).action,'menu')
        self.r.record(11.4)

    def see(self,now,stage=''):
        return self.r.observe(self.v,self.img,self.img[:,:,0],stage,now)

    def target(self):
        self.pause()
        self.assertFalse(self.see(12.).action)
        seen=self.see(12.2)
        self.assertEqual((seen.action,seen.point),('click',(2404,1320)))
        self.assertTrue(self.r.still_valid(self.v,self.img))

    def test_known_label_unique_and_in_its_own_box(self):
        self.assertEqual(unstuck_button(self.v,self.img),(1202,660))
        for rows in ([],self.rows[1107]*2,[('脱离卡死',1102,660)],[('脱离卡死',1202,678)],
                     [('脱离战斗',1202,660)],[('确认',1202,660)],[('脱离卡死',1202,660),('45s',1238,660)]):
            self.rows[1107]=rows
            self.assertIsNone(unstuck_button(self.v,self.img))


    def test_recheck_cannot_spend_click_on_different_room_difficulty_or_target(self):
        self.target()
        for x,rows in ((18,[('暂停中',113,59),('进度',55,125),('3/8',61,148)]),
                       (18,[('暂停中',113,59),('进度',55,125),('4/12',61,148)]),
                       (27,[('辉煌岁月层级难度II',109,222)]),(27,[('辉煌岁月层级难度',109,222)]),
                       (1107,[('脱离卡死',1211,660)]),(1107,[])):
            with self.subTest(x=x,rows=rows),patch.dict(self.rows,{x:rows}):
                self.assertFalse(self.r.still_valid(self.v,self.img))


    def test_fading_pause_header_must_not_consume_the_reset(self):
        self.pause()
        with patch.dict(self.rows,{18:[],27:[]}):
            self.assertFalse(self.see(11.97).action)
        self.assertFalse(self.see(12.15).action)
        with patch.dict(self.rows,{1107:[]}):
            self.assertFalse(self.see(12.28).action)
        self.assertFalse(self.see(12.45).action)
        self.assertEqual(self.see(12.68).point,(2404,1320))
        self.assertTrue(self.r.still_valid(self.v,self.img))

    def test_unknown_transition_has_no_click_and_does_not_confirm_reentry(self):
        self.target()
        self.r.record(12.2)
        self.assertEqual(self.r.unstuck_sent,{3})
        self.rows.clear()
        for stage in ('','lobby','event','start','approach','buy'):
            self.assertFalse(self.see(13.6,stage).action)
            self.assertEqual(self.r.phase,'unstuck')
        self.assertFalse(self.see(33.).action)
        self.assertTrue(self.r.halted)
        self.assertEqual(self.r.retry_kind,'recovery')

    def test_same_room_stall_offers_the_native_reset_again_without_a_cap(self):
        self.target()
        self.r.record(12.2)
        with patch('hotel_resume.floor_number',return_value=(3,12)) as read:
            self.assertFalse(self.see(19.,'doors').action)
            read.return_value=(4,12)
            self.assertFalse(self.see(19.2,'doors').action)
            read.return_value=(3,12)
            self.assertFalse(self.see(19.4,'doors').action)
            self.assertEqual(self.r.phase,'unstuck')
            with patch.dict(self.rows,{24:[]}):
                self.assertFalse(self.see(19.6,'doors').action)
            self.assertFalse(self.see(19.8,'doors').action)
            self.assertEqual(self.r.phase,'unstuck')
            self.img[300:362,400:462]=38
            self.assertIn('重新找门',self.see(20.,'doors').label)
        self.assertEqual(self.r.phase,'')
        self.assertNotIn(3,self.r.used)
        self.assertEqual(self.r.unstuck_sent,{3})
        for t in (21.,31.2,31.4):
            self.img[286:334,566:622]=int(t*50)%255
            seen=self.r.watch(3,True,t,entry=self.ctx,total_rooms=12,allow_unstuck=True,img=self.img)
        self.assertEqual(seen.action,'menu')
        self.r.record(31.4)
        self.assertFalse(self.see(32).action)
        reset=self.see(32.2)
        self.assertIn('脱离卡死',reset.label)
        self.assertEqual((reset.action,reset.point),('click',(2404,1320)))

    def test_exhausted_recovery_budget_does_not_block_another_native_reset(self):
        self.r.used.add(3)
        self.r.repeated.add(3)
        self.r.rechecked.add(3)
        self.r.unstuck_sent.add(3)
        common=dict(entry=self.ctx,total_rooms=12,allow_unstuck=True,img=self.img)
        self.img[286:334,566:622]=10
        self.assertIsNone(self.r.watch(3,True,1.,**common))
        self.img[286:334,566:622]=90
        self.assertFalse(self.r.watch(3,True,11.2,**common).action)
        self.img[286:334,566:622]=170
        seen=self.r.watch(3,True,11.4,**common)
        self.assertEqual(seen.action,'menu')
        self.assertFalse(self.r.halted)
        self.assertTrue(self.r.unstuck_allowed)

    def test_pause_page_can_authorize_native_reset_when_live_context_is_unreadable(self):
        self.img[286:334,566:622]=10
        self.assertIsNone(self.r.watch(3,True,1.,entry=None,total_rooms=12,
                                       allow_unstuck=True,img=self.img))
        self.img[286:334,566:622]=90
        self.assertFalse(self.r.watch(3,True,11.2,entry=None,total_rooms=12,
                                      allow_unstuck=True,img=self.img).action)
        self.img[286:334,566:622]=170
        opened=self.r.watch(3,True,11.4,entry=None,total_rooms=12,
                            allow_unstuck=True,img=self.img)
        self.assertEqual(opened.action,'menu')
        self.assertTrue(self.r.unstuck_permitted)
        self.assertTrue(self.r.unstuck_allowed)
        self.r.record(11.4)
        self.assertFalse(self.see(12.).action)
        reset=self.see(12.2)
        self.assertIn('脱离卡死',reset.label)
        self.assertEqual((reset.action,reset.point),('click',(2404,1320)))

    def test_countdown_and_delayed_hud_cannot_unlock_movement(self):
        self.target()
        self.r.record(12.2)
        self.assertEqual(self.see(12.3,'doors').label,self.see(12.6,'doors').label)
        self.assertIn('倒计时期间保持静止',self.see(12.9,'doors').label)
        for i,rows in enumerate(([],[],[('位置重置中...',629,405)],[('2s',639,346)],[('重置中断.',646,405)])):
            self.rows[546]=rows
            self.assertFalse(self.see(14.+i*2.6,'doors').action)
            self.assertEqual(self.r.phase,'unstuck')
            self.assertIsNone(self.r.last)
        self.assertTrue(self.r.reset_interrupted)
        self.assertEqual(self.r.unstuck_sent,{3})

    def test_old_room_freeze_and_loading_cut_never_resume_search(self):
        self.target()
        self.r.record(12.2)
        with patch('hotel_resume.floor_number',return_value=(3,12)):
            for t in (19.,19.3,19.6,19.9):
                if t==19.6:self.img[:]=90
                self.assertFalse(self.see(t,'doors').action)
                self.assertEqual(self.r.phase,'unstuck')

    def test_pause_without_native_reset_never_clicks_save(self):
        self.pause()
        self.rows[1107]=[]
        self.r.until=0.
        self.r.deadline=30.
        self.r.menu_settle_until=0.
        self.r.last=None
        for now in (12.,12.3,13.,14.):
            seen=self.see(now)
            self.assertFalse(seen.action)
            self.assertNotIn('保留进度',seen.label)
            self.assertFalse(self.r.halted)
        late=self.see(31.)
        self.assertTrue(self.r.halted)
        self.assertIn('未能确认暂停页和脱离卡死',late.label)
        self.assertEqual(self.r.unstuck_sent,set())

    def test_no_native_permission_stops_without_opening_save_menu(self):
        self.img[286:334,566:622]=10
        self.assertIsNone(self.r.watch(3,True,1.,entry=self.ctx,total_rooms=12,
                                       allow_unstuck=False,img=self.img))
        self.img[286:334,566:622]=90
        seen=self.r.watch(3,True,11.2,entry=self.ctx,total_rooms=12,
                          allow_unstuck=False,img=self.img)
        self.assertEqual(seen.action,'')
        self.assertTrue(self.r.halted)
        self.assertEqual(self.r.retry_kind,'route')
        self.assertFalse(self.r.phase)
