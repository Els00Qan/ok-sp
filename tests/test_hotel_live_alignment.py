"""Short last-step correction and illuminated floor counters at hotel doors."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from actions import hotel_battle_strafe
from hotel import Checkout
from hotel_motion import Feedback
from hotel_route import Route
from tests.test_hotel_nav11 import RoomText
from worker import same_door_view, hotel_door_run


class HotelDoorAlignment(unittest.TestCase):
    def route(self):
        route=Route()
        route.floor,route.total=route.confirmed_room=(2,12)
        route.background=True
        route.walks=2
        route.stale_turns=2
        route.door_id=1
        return route

    def decide(self,route,x,y):
        for now in (11.,11.3):
            route.now=now
            seen=route._door_approach(None,None,now,None,2,('normal',x,y),None,Feedback())
            if now==11.:self.assertFalse(seen.action)
        return seen.action

    def test_left_jamb_requires_two_observations(self):
        for x,y in ((504,133),(505,139),(497,127),(506,171),(514,175),(515,176)):
            with self.subTest(x=x,y=y):
                self.assertEqual(self.decide(self.route(),x,y),'left')

    def test_in_lane_and_distant_doors_keep_their_walk(self):
        for x,y in ((584,175),(569,230),(601,133)):
            with self.subTest(x=x,y=y):
                self.assertEqual(self.decide(self.route(),x,y),'walk')

    def setUp(self):
        self.reader=RoomText()
        self.reader.number='2/12'
        self.r=self.route()
        self.r.pending='retreat'
        self.r.walk_at=1.
        self.r.approach_x=504
        self.r.last=('retreat','back',(640,360))
        self.im=np.zeros((720,1280,3),np.uint8)
        cv2.putText(self.im,'2/12',(30,119),cv2.FONT_HERSHEY_SIMPLEX,.55,(255,255,255),1)
        self.cur=self.im.copy()
        self.cur[95:128,19:106]=np.maximum(6,self.cur[95:128,19:106])

    def check(self):
        with patch('worker.room',return_value='doors'),patch('hotel.timed_battle',return_value=''):
            return same_door_view(self.im,self.cur,self.reader,self.r)

    def test_illuminated_fraction_requires_both_reads(self):
        self.assertTrue(self.check())
        for old,new in (((1,12),(2,12)),((2,12),(3,12)),(None,(2,12)),((2,12),None)):
            with patch('hotel_route.floor_number',side_effect=[old,new]):
                self.assertFalse(self.check())
        self.reader.number=''
        self.assertFalse(self.check())

    def test_turned_crossing_battle_or_changed_floor_still_veto(self):
        for key,val in (('background',False),('pending','cross'),('walk_at',None),
                        ('last',('retreat','left',(640,360))),('confirmed_room',(1,12))):
            with self.subTest(key=key),patch.object(self.r,key,val):
                self.assertFalse(self.check())
        with patch('worker.room',return_value='doors'),patch('hotel.timed_battle',side_effect=['','fight']):
            self.assertFalse(same_door_view(self.im,self.cur,self.reader,self.r))

    def test_reappearing_crest_or_changed_strokes_veto_retreat(self):
        self.cur[120:150,488:520]=255
        self.assertFalse(self.check())
        self.cur[120:150,488:520]=0
        self.cur[100:104,25:29]=255
        self.assertFalse(self.check())

    @staticmethod
    def silver_frame():
        im=np.zeros((720,1280,3),np.uint8)
        im[40:641,285:867]=(17,44,81)
        im[118:560,373:773]=(73,74,70)
        im[535:596,474:769]=210
        return im

    def test_silver_opening_has_mist_lintel_both_jambs_and_clear_path(self):
        from hotel_route import silver_opening
        im=self.silver_frame()
        self.assertEqual(silver_opening(im),573)
        for rect in ((505,650,331,770),(30,128,368,777),(143,365,325,373),
                     (143,365,773,813),(227,407,380,765)):
            y,b,x,r=rect
            bad=im.copy()
            bad[y:b,x:r]=(0,0,188)
            self.assertIsNone(silver_opening(bad))
        self.assertIsNone(silver_opening(np.roll(im,161,axis=1)))

    def test_silver_crossing_needs_two_frames_and_a_recent_approach(self):
        im=self.silver_frame()
        g=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        def approach():
            r=self.route()
            r.focus_kind='normal'
            r.approaching=True
            r.walk_at=9.8
            return r
        r=approach()
        self.assertFalse(r._door_leaf(im,g,10.,2,True).action)
        self.assertEqual(r._door_leaf(im,g,10.3,2,True).action,'walk')
        self.assertEqual(r.pending,'leaf_walk')
        for field,value in (('walk_at',6.),('walk_at',None),('background',False),
                            ('focus_kind','supply'),('walk_still',True),
                            ('confirmed_room',(1,12)),('vendor',True)):
            r=approach()
            setattr(r,field,value)
            with self.subTest(field=field):
                self.assertIsNone(r._door_leaf(im,g,10.,2,True))

    @staticmethod
    def clipped_shop_exit():
        im=np.zeros((720,1280,3),np.uint8)
        im[:610,:255]=(17,34,49)
        im[36:602,:202]=(66,67,62)
        im[520:590,:198]=208
        return im

    def test_silver_shop_edge_needs_both_jamb_and_white_sill(self):
        from hotel_route import silver_shop_edge
        im=self.clipped_shop_exit()
        self.assertEqual(silver_shop_edge(im),202)
        for y,b,l,u in ((0,35,0,225),(211,455,200,255),
                        (255,427,0,90),(483,602,0,126)):
            other=im.copy()
            other[y:b,l:u]=(0,0,211)
            self.assertIsNone(silver_shop_edge(other))
        self.assertIsNone(silver_shop_edge(np.roll(im,135,axis=1)))

    def test_clipped_shop_exit_only_allows_confirmed_background_side_step(self):
        im=self.clipped_shop_exit()
        g=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        def step(r,floor):
            r.now=12.
            with patch.object(r,'_door_leaf',return_value=None), \
                    patch.object(r,'_door_recover',return_value=True):
                return r._choose_door(im,g,12.,None,floor)
        for field,value in (('floor',2),('vendor',True),('focus_kind','supply'),
                            ('confirmed_room',None),('background',False),('leaf_steps',3)):
            r=self.route()
            r.floor,r.total=r.confirmed_room=(4,12)
            setattr(r,field,value)
            self.assertIs(step(r,r.floor),True)
        for floor in (4,10):
            r=self.route()
            r.floor,r.total=r.confirmed_room=(floor,12)
            self.assertFalse(step(r,floor).action)
            self.assertEqual(step(r,floor).action,'left')
            with patch('hotel.timed_battle',return_value=False), \
                    patch('worker.room',return_value='doors'), \
                    patch('hotel_route.floor_number',return_value=(floor,12)) as number:
                self.assertTrue(same_door_view(im,im,object(),r))
                self.assertFalse(same_door_view(im,np.zeros_like(im),object(),r))
                number.side_effect=[(floor,12),(floor+1,12)]
                self.assertFalse(same_door_view(im,im,object(),r))
            r.record('left',12.)
            self.assertEqual(r.leaf_steps,1)

    def test_side_step_never_authorises_a_blind_forward_pulse(self):
        from hotel_route import silver_shop_centre
        im=np.zeros((720,1280,3),np.uint8)
        im[:610,240:655]=(17,34,49)
        im[42:592,335:587]=(66,67,62)
        im[532:590,338:582]=208
        self.assertEqual(silver_shop_centre(im),461)
        r=self.route()
        r.floor,r.total=r.confirmed_room=(4,12)
        r.pending='silver_align'
        r.record('left',20.)
        self.assertEqual(r.cross_until,0.)
        def step(frame,now):
            r.now=now
            return r._choose_door(frame,cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),now,None,4)
        for y,b,l,u in ((0,31,280,590),(209,449,300,340),
                        (180,461,580,626),(488,606,330,590)):
            bad=im.copy()
            bad[y:b,l:u]=(0,0,245)
            self.assertIsNone(silver_shop_centre(bad))
            self.assertFalse(step(bad,20.3).action)
        self.assertFalse(step(im,20.5).action)
        self.assertFalse(step(im,20.7).action)
        fresh=im.copy()
        fresh[300:346,413:457]=100
        self.assertEqual(step(fresh,21.1).action,'walk')
        with patch('hotel.timed_battle',return_value=False), patch('worker.room',return_value='doors'):
            with patch('hotel_route.floor_number',
                       side_effect=[(4,12),(4,12)]) as number:
                self.assertTrue(same_door_view(im,fresh,object(),r))
                self.assertEqual(number.call_count,2)
            missing=im.copy()
            missing[0:32,335:587]=0
            self.assertFalse(same_door_view(im,missing,object(),r))
            with patch('hotel_route.floor_number',
                       side_effect=[(4,12),(4,12)]):
                self.assertFalse(same_door_view(fresh,fresh,object(),r))
                self.assertFalse(same_door_view(fresh,fresh.copy(),object(),r))
            with patch('hotel_route.floor_number',
                       side_effect=AttributeError('ocr')):
                self.assertFalse(same_door_view(im,fresh,object(),r))
            self.assertFalse(same_door_view(im,fresh,None,r))
            with patch('hotel_route.floor_number',return_value=None):
                self.assertFalse(same_door_view(im,fresh,object(),r))
        r.interrupt()
        self.assertEqual(r.silver_until,0.)

    def test_mostly_clipped_lintel_needs_visible_transition_to_mist(self):
        from hotel_route import silver_shop_edge
        im=self.clipped_shop_exit()
        im[10:40,:202]=(65,65,65)
        self.assertEqual(silver_shop_edge(im),202)
        im[17:37,:202]=(0,0,211)
        self.assertIsNone(silver_shop_edge(im))
        im[1:37,:202]=(77,77,77)
        self.assertIsNone(silver_shop_edge(im))

    def test_verified_table_step_does_not_reverse_two_pixels_of_overshoot(self):
        def decide(changed=None):
            r=self.route()
            r.floor,r.total=r.confirmed_room=(10,12)
            r.inside_shop=True
            r.focus_kind='normal'
            r.pending='sidestep_table_normal'
            r.last=(r.pending,'right',(600,201))
            r.record('right',10.)
            r.stale_turns=2
            if changed:setattr(r,*changed)
            for t in (10.7,11.1):
                r.now=t
                seen=r._door_approach(None,None,t,None,10,('normal',479,200),None,Feedback())
                if t==10.7:self.assertFalse(seen.action)
            return seen.action
        self.assertEqual(decide(),'walk')
        for other in (('door_id',11),('confirmed_room',(4,12)),('inside_shop',False),
                      ('table_step',None),('vendor',True)):
            with self.subTest(other=other):
                self.assertNotEqual(decide(other),'walk')

    def test_recent_left_strafe_does_not_reverse_within_opening(self):
        for x,y in ((647,112),(656,112),(664,113),(673,112)):
            r=self.route()
            r.corrections=[(10.3,'left')]
            r.align_steps=2
            r.focus_kind='normal'
            self.assertEqual(self.decide(r,x,y),'walk')
        for t,kind,x in ((8.,'normal',647),(10.3,'hard',647),(10.3,'normal',701)):
            r=self.route()
            r.corrections=[(t,'left')]
            r.align_steps=2
            r.focus_kind=kind
            self.assertEqual(self.decide(r,x,113),'right')

    def test_near_door_does_not_repeat_left_right_oscillation(self):
        for x in (463,479):
            r=self.route()
            r.corrections=[(8.8,'left'),(10.3,'right')]
            r.align_steps=4
            r.focus_kind='normal'
            self.assertEqual(self.decide(r,x,117),'back')
        for t,kind,x,y in ((5.9,'normal',479,117),(8.8,'hard',479,117),
                            (8.8,'normal',446,117),(8.8,'normal',479,150)):
            r=self.route()
            r.corrections=[(t,'left'),(10.3,'right')]
            r.align_steps=4
            r.focus_kind=kind
            self.assertEqual(self.decide(r,x,y),'left')

    def test_last_stride_above_doorway_preserves_healing_detour(self):
        r=self.route()
        r.sidesteps=1
        self.assertEqual(self.decide(r,514,175),'walk')
        self.assertEqual(self.decide(self.route(),531,175),'walk')
        self.assertEqual(self.decide(self.route(),514,186),'left')
        self.assertEqual(self.decide(self.route(),527,189),'left')
        self.assertEqual(self.decide(self.route(),514,196),'walk')
        r=self.route()
        r.confirmed_room=None
        self.assertEqual(self.decide(r,514,175),'walk')

    def test_room_seven_last_strafe_is_short_in_background(self):
        name='希尔伯特旅馆 · 侧移对准普通战斗门'
        for x,y in ((1154,358),(1176,352),(1198,378)):
            self.assertLessEqual(hotel_battle_strafe(.055,name,(x,y)),.029)
        for label,x,y in ((name,1154,244),(name,1154,400),(name,992,355),
                          (name.replace('普通战斗','补给商店'),1154,358)):
            self.assertEqual(hotel_battle_strafe(.055,label,(x,y)),.055)

    def test_resume_does_not_undo_a_verified_alignment_before_first_walk(self):
        r=self.route()
        r.walks=0
        r.focus_kind='normal'
        r.corrections=[(10.5,'left')]
        r.align_steps=1
        self.assertEqual(self.decide(r,655,128),'walk')

    def test_clear_healing_table_before_sprint(self):
        self.assertFalse(hotel_door_run('hard',(958,392),after_detour=True))
        self.assertTrue(hotel_door_run('hard',(958,392)))
        self.assertTrue(hotel_door_run('hard',(1200,394),after_detour=True))
        self.assertTrue(hotel_door_run('supply',(958,392),after_detour=True))

    def test_back_out_of_blocked_jamb_after_two_sent_strafes(self):
        r=self.route()
        for i,x in enumerate((744,726,738)):
            r.now=11.+i
            self.assertFalse(r.align_threshold(x).action)
            r.now+=.21
            seen=r.align_threshold(x)
            self.assertEqual(seen.action,'right' if i<2 else 'back')
            if i<2:
                # A refused command is not physical progress.
                self.assertEqual(r.align_threshold(x).action,'right')
            self.assertTrue(r.record(seen.action,r.now))
        self.assertEqual(r.threshold_backoffs,1)
        self.assertFalse(r.threshold_pushes)
        r.reset_door()
        self.assertEqual(r.threshold_backoffs,0)

    def test_stale_moving_or_unverified_threshold_keeps_existing_limits(self):
        for key,value in (('confirmed_room',None),('threshold_backoffs',2),('background',False),
                          ('now',22.),('threshold_pushes',[('right',330,10.),('right',270,11.)])):
            r=self.route()
            r.now=12.
            r.threshold_pushes=[('right',217,10.),('right',197,11.)]
            setattr(r,key,value)
            r.align_threshold(739)
            self.assertNotEqual(r.align_threshold(739).action,'back')


class CheckoutProgress(unittest.TestCase):
    def setUp(self):
        self.c=Checkout()
        self.c.background=True
        self.c.still_turns=2
        self.c.begin('finish',0.)
        self.reader=RoomText()
        self.img=np.zeros((720,1280,3),np.uint8)

    def step(self,x,send=True):
        def words(img,l,t,r,b,*args,**kwargs):
            return [('退房离店',x,246)] if l==0 and r==1280 else []
        self.reader.words=words
        with patch('hotel.chest_prompt',return_value=False):
            result=self.c.approach(self.reader,self.img)
            if not self.c.halted:
                result=self.c.approach(self.reader,self.img)
                if send and result.action:self.c.record(1.)
        return result.action

    def test_auto_grant_before_result_requires_door_and_new_frames(self):
        self.c.begin('result',0.)
        items=[('点击空白区域关闭',640,661)]
        self.reader.words=lambda img,l,*args: items if l==440 else [('已获得',640,156)]
        read=lambda t:self.c.observe(self.reader,self.img,'',t)
        self.assertFalse(read(.2).action)
        self.assertFalse(read(.4).action)
        self.c.sent.add('door')
        self.assertFalse(read(1.).action)
        self.assertEqual(read(1.2).point,(1280,1320))
        self.c.record(1.2)
        self.assertEqual(self.c.phase,'result')
        self.assertFalse(read(2.).action)
        self.assertFalse(read(2.3).action)
        items[:]=[('退出',530,659),('重新挑战',751,659)]
        self.assertFalse(read(3.).action)
        self.assertEqual(read(3.2).point,(1060,1318))
        self.c.record(3.2)
        self.assertEqual(self.c.phase,'return')

    def test_auto_grant_rejects_ambiguous_header_buttons_and_room(self):
        self.c.begin('result',0.)
        self.c.sent.add('door')
        hint=[('点击空白区域关闭',640,661)]
        award=[('已获得',640,156)]
        for title,buttons,stage in (([],hint,''),([('领取',640,156)],hint,''),
                                    (award,hint+[('重新挑战',751,659)],''),
                                    (award,[('点击空白区域关闭',640,594)],''),
                                    (award,hint,'finish')):
            self.reader.words=lambda img,l,*args: buttons if l==440 else title
            with self.subTest(title=title,stage=stage,buttons=buttons):
                for t in (1.,1.3):
                    self.assertFalse(self.c.observe(self.reader,self.img,stage,t).action)

    def test_long_checkout_with_measured_progress(self):
        for x in (1138,1048,988,941,894,847,801,754,717):
            self.assertEqual(self.step(x),'right')
        self.assertEqual(self.step(650),'near')
        self.assertFalse(self.c.halted)
        self.assertEqual(self.c.strafes,9)

    def test_stationary_caption_and_refused_commands_earn_no_extra_moves(self):
        for _ in range(4):self.step(1100,send=False)
        self.assertEqual(self.c.strafes,0)
        for x in (1010,1015)*4:self.assertEqual(self.step(x),'right')
        self.assertFalse(self.step(1015))
        self.assertTrue(self.c.halted)
        self.assertEqual(self.c.strafe_credit,0)

    def test_checkout_clears_rail_only_after_verified_blocked_side_steps(self):
        c=self.c
        goal=['退房离店']
        def words(img,l,t,r,b,*args):
            if l==0 and r==1280:return [('退房离店',272,237)]
            return [(goal[0],272,237)] if l==220 else []
        self.reader.words=words
        with patch('hotel.chest_prompt',return_value=False):
            def step(t):
                return c.approach(self.reader,self.img,t)
            for t in (1.,2.,3.):
                self.assertFalse(step(t).action)
                self.assertEqual(step(t+.2).action,'left')
                c.record(t+.3)
            self.assertFalse(step(4.).action)
            self.assertEqual(step(4.2).action,'walk')
            self.assertEqual(c.clear_steps,0)
            goal[0]='住宿激励'
            self.assertNotEqual(step(4.3).action,'walk')
            goal[0]='退房离店'
            self.assertFalse(step(4.4).action)
            self.assertEqual(step(4.6).action,'walk')
            c.record(4.7)
            self.assertEqual(c.clear_steps,1)
            self.assertFalse(c.strafe_samples)
            self.assertFalse(step(5.).action)
            self.assertEqual(step(5.3).action,'left')
            c.reset_ready(6.)
            self.assertEqual(c.clear_steps,0)

    def test_hard_limit_and_reset(self):
        for x in range(1220,800,-20):self.step(x)
        self.assertTrue(self.c.halted)
        self.assertEqual(self.c.strafes,20)
        self.c.reset_ready(23.)
        self.assertIsNone(self.c.strafe_best)
        self.assertEqual(self.c.strafe_credit,0)
