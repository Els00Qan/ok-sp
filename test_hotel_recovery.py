"""Offline recovery checks for hotel route and battle state handling."""
import unittest
from unittest.mock import Mock, patch
import cv2
import numpy as np

from hotel import Hotel, timed_battle
from actions import DEFAULTS


class HotelOcclusion(unittest.TestCase):
    def setUp(self):
        self.hotel=Hotel()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()
        self.reader.words.return_value=[]
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)

    def observe(self,now,battle=None):
        return self.hotel.observe(self.img,battle,self.reader,self.cfg,now)

    def test_dim_enemy_icon_needs_strong_room_anchors(self):
        base=dict(clock=.79,enemy=.513,exit=.98,objective=.959,boss_title=.25)
        for changes in ({},{'clock':.75},{'enemy':.47},{'exit':.83},{'objective':.88},{'boss_title':.8}):
            with patch('hotel.score',side_effect=lambda g,k:dict(base,**changes)[k]):
                self.assertEqual(timed_battle(None),'' if changes else 'normal')

    def test_obscured_battle_keeps_progress_and_recovers_same_count(self):
        h=self.hotel
        battle=('战斗中',(),'')
        h.verified_until=5
        with patch('hotel.timed_battle',return_value='normal'),\
                patch('hotel.read_count',return_value=(8,12)) as count:
            self.observe(1.,battle)
            self.observe(1.5,battle)
            self.assertEqual(h.count,(8,12))
            with patch('hotel.room',return_value='doors'),\
                    patch('hotel_route.doorway',return_value=('normal',610,220)):
                for t in (2.,2.3):
                    seen=self.observe(t)
                    self.assertIn('遮挡',seen.label)
                    self.assertFalse(seen.action)
            self.assertEqual((h.kind,h.count),('normal',(8,12)))
            self.assertEqual(h.route.steps,0)
            count.return_value=(9,12)
            first=self.observe(11.,battle)
            self.assertIn('重新核对',first.label)
            self.assertTrue(h.attack_blocked)
            second=self.observe(11.5,battle)
            self.assertFalse(second.action)
            self.assertFalse(h.attack_blocked)
            self.assertEqual(h.count,(9,12))

    def test_explicit_result_is_not_blocked_by_battle_grace(self):
        h=self.hotel
        h.verified_until=5
        with patch('hotel.timed_battle',return_value='normal'),\
                patch('hotel.read_count',return_value=(8,12)):
            self.observe(1.,('战斗中',(),''))
            self.observe(1.5,('战斗中',(),''))
        with patch('hotel.room',return_value='result'):
            seen=self.observe(2.)
        self.assertNotIn('遮挡',seen.label)
        self.assertFalse(seen.action)


class PhoneTests(unittest.TestCase):
    def test_two_stable_lines_only_and_no_choices(self):
        from hotel_route import PhoneEvent
        e=PhoneEvent()
        rows=[('随机事件',546,256),('地狱厨神',440,567),('哈哈，我会为您准备双份的肉汁，请尽情享用！',558,595)]
        reader=Mock()
        reader.words.side_effect=lambda img,x,*a:[('7/12',56,113)] if x==19 else rows
        def see(now):return e.observe(object(),None,reader,now)
        self.assertFalse(see(1).action)
        self.assertEqual(see(1.3).action,'click')
        e.record(1.3)
        self.assertFalse(see(1.6).action)
        self.assertFalse(see(2.5).action)
        rows[2]=('一盘香气扑鼻的烤肉被端上了桌。',657,596)
        rows.append(('选第一项',920,379))
        self.assertFalse(see(3).action)
        self.assertFalse(see(3.4).action)
        rows.pop()
        self.assertFalse(see(4).action)
        self.assertEqual(see(4.4).point,(1282,1338))
        rows.append(('消耗精力',610,675))
        self.assertFalse(see(5).action)
        rows.clear()
        self.assertIsNone(see(6))


class HotelChestDoor(unittest.TestCase):
    def setUp(self):
        self.hotel=Hotel()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()
        self.words={19:[('8/12',62,110)],
                    23:[('消耗精力换取奖励',130,223)],
                    0:[('住宿激励',585,200)],594:[]}
        self.reader.words.side_effect=lambda img,x,*a:self.words.get(x,[])
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,
                      hotel_route=True,hotel_claim=True)

    def test_chest_in_lobby_stage_is_not_left_idle_with_door(self):
        h=self.hotel
        with patch('hotel.room',return_value='lobby'):
            self.assertFalse(h.observe(self.img,False,self.reader,self.cfg,0).action)
            seen=h.observe(self.img,False,self.reader,self.cfg,.3)
        self.assertEqual((seen.action,seen.point),('near',(1170,400)))
        self.assertEqual(h.stage,'chest')
        self.assertEqual(h.chest.spent,0)

    def test_lodging_label_vetoes_false_event_door_marker(self):
        from hotel_route import doorway
        img=np.zeros((720,1280,3),np.uint8)
        g=np.zeros((720,1280),np.uint8)
        g[0:22,0:22]=200
        img[0:22,15:37]=(200,100,50)
        img[11:44,11:42]=(200,200,200)
        fake=lambda roi,templates: [('event',np.ones((22,22),np.uint8),.95,0,0)]
        self.reader.words.side_effect=None
        self.reader.words.return_value=[]
        with patch('hotel_route.marker_hits',side_effect=fake):
            self.assertEqual(doorway(img,g,self.reader),('event',26,11))
            self.reader.words.return_value=[('住宿激励',26,25)]
            self.assertIsNone(doorway(img,g,self.reader))


if __name__=='__main__':
    unittest.main()
