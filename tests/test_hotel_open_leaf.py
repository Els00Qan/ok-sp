"""Near wall with a full-height door plate and lower sill but no visible lintel."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_gate import open_leaf_centre
from hotel_route import Route
from worker import same_door_view


def arch(offset=0):
    img=np.zeros((720,1280,3),np.uint8)
    img[:580,708+offset:805+offset]=(14,33,81)
    img[:580,1081+offset:1134+offset]=(14,33,81)
    img[313:487,751+offset:789+offset]=(59,155,210)
    img[623:708,797+offset:1086+offset]=(86,173,224)
    return img


def crossing():
    route=Route()
    route.background=route.approaching=route.near_door=route.cross_near=True
    route.floor,route.total=7,12
    route.confirmed_room=route.marker_room=(7,12)
    route.focus_kind='normal'
    route.walk_at=4.
    route.door_id=1
    route.recover_at=5.25
    route.door_hint=('normal',643,137)
    return route


class ClosePlate(unittest.TestCase):
    def test_only_plate_wood_sill_and_opposite_post_together(self):
        img=arch()
        self.assertAlmostEqual(open_leaf_centre(img),941,delta=2)
        self.assertAlmostEqual(open_leaf_centre(cv2.flip(img,1)),338,delta=2)
        for area in (np.s_[:275],np.s_[300:510],np.s_[580:],np.s_[:590,1060:]):
            bad=img.copy()
            bad[area]=0
            self.assertIsNone(open_leaf_centre(bad))
        bad=img.copy()
        bad[313:487,351:389]=img[313:487,751:789]
        self.assertIsNone(open_leaf_centre(bad))
        for bad in (None,img[100:],img[:,:,0]):
            self.assertIsNone(open_leaf_centre(bad))

    def test_requires_close_marked_walk_and_two_views(self):
        img=arch()
        gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        r=crossing()
        with patch.object(r,'find_door',return_value=None):
            r.now=4.33
            first=r._choose_door(img,gray,r.now,None,7)
            self.assertFalse(first.action)
            r.now=4.6
            second=r._choose_door(img,gray,r.now,None,7)
        self.assertEqual((second.action,r.pending),('right','threshold'))
        with patch('worker.room',return_value='doors'),patch('hotel.timed_battle',return_value=False),patch('hotel_route.floor_number',return_value=(7,12)) as number:
            self.assertTrue(same_door_view(img,img,object(),r))
            self.assertFalse(same_door_view(img,arch(-140),object(),r))
            self.assertFalse(same_door_view(img,img*0,object(),r))
            number.side_effect=[(7,12),(8,12)]
            self.assertFalse(same_door_view(img,img,object(),r))
            number.side_effect=None
            for key,changed in [('background',False),('vendor',True),('confirmed_room',(7,8)),
                                ('inside_shop',True),('walk_at',0.),('focus_kind','event'),
                                ('alternatives',[('hard',330,130)]),('walk_still',True)]:
                with self.subTest(key=key),patch.object(r,key,changed):
                    self.assertFalse(same_door_view(img,img,object(),r))

    def test_remeasure_before_sprinting_into_door_leaf(self):
        from worker import hotel_door_run
        from actions import hotel_door_walk_delay
        point=(1316,348)
        for kind in ('normal','hard'):
            self.assertFalse(hotel_door_run(kind,point,background=True))
            self.assertTrue(hotel_door_run(kind,point))
            self.assertTrue(hotel_door_run(kind,(1120,348),background=True))
            self.assertTrue(hotel_door_run(kind,(1316,440),background=True))
        for kind in ('leaf_walk','cross','supply'):
            self.assertTrue(hotel_door_run(kind,point,background=True))
        self.assertLess(hotel_door_walk_delay(.46,True,'walk','希尔伯特旅馆 · 走向普通战斗门',
                                             point,{'hotel_run':False}),.7)

    def test_new_floor_with_start_objective_breaks_door_cache(self):
        from unittest.mock import Mock
        from hotel import Hotel
        from actions import DEFAULTS
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        v.words.return_value=[]
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)
        scores={'doors':.169,'level':.994,'progress':.996,'exit':.987,'start_goal':.216}
        for observed in ('approach','event','lobby'):
            h=Hotel()
            h.stage='doors'
            h.session_seen=True
            h.last_frame=1.
            with (self.subTest(observed=observed),patch('hotel.score',side_effect=lambda g,k:scores.get(k,.2)),
                  patch('hotel.room',return_value='lobby'),
                  patch('hotel.room_objective',return_value=observed) as objective,
                  patch('hotel.timed_battle',return_value=''),
                  patch('hotel.floor_number',return_value=(8,12))):
                obs=h.observe(img,None,v,cfg,1.2)
                objective.assert_called()
                self.assertNotEqual(h.stage,'doors')
                self.assertNotIn('选门',obs.label)
