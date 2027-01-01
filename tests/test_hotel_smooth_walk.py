"""Smoother hotel approach: no extra settle frame per pulse, and no backwards
detour when the crest leaves the frame at an already-verified threshold."""
import unittest
from unittest.mock import Mock, patch

import cv2

from hotel_motion import Feedback
from hotel_route import (WALK_CONTINUE_WINDOW, TURN_CONTINUE_WINDOW,
                         CROSS_CONTINUE_LIMIT, Route, TargetMemory)
from tests.test_hotel_route import draw
from tests.test_hotel_nav11 import RoomText
from tests.test_hotel_spatial import view


class WalkContinuation(unittest.TestCase):
    def start(self):
        r=Route()
        r.floor,r.total=2,12
        r.background=True
        r.door_id=1
        r.now=0.
        self.assertFalse(r.propose('normal','走向普通战斗门',(600,220),'walk').action)
        s=r.propose('normal','走向普通战斗门',(600,220),'walk')
        self.assertEqual(s.action,'walk')
        r.record('walk',1.)
        # The next observation's motion feedback confirms a normal step.
        r.walk_measured=True
        return r

    def test_next_fresh_sighting_of_the_same_door_walks_without_a_settle_frame(self):
        r=self.start()
        self.assertIsNone(r.last)
        r.now=1.15
        s=r.propose('normal','走向普通战斗门',(598,190),'walk')
        self.assertEqual((s.action,r.pending),('walk','normal'))

    def test_blocked_or_ambiguous_walk_still_needs_the_normal_confirmation(self):
        r=self.start()
        r.now=1.15
        r.walk_still=True
        self.assertFalse(r.propose('normal','走向普通战斗门',(598,190),'walk').action)
        r=self.start()
        r.now=1.15
        self.assertFalse(r.propose('normal','走向普通战斗门',(470,190),'walk').action)
        r=self.start()
        r.now=1.15
        self.assertFalse(r.propose('hard','走向困难战斗门',(598,190),'walk').action)
        r=self.start()
        r.door_id=2
        r.now=1.15
        self.assertFalse(r.propose('normal','走向普通战斗门',(598,190),'walk').action)

    def test_old_token_expires(self):
        r=self.start()
        r.now=1.+WALK_CONTINUE_WINDOW+.01
        self.assertFalse(r.propose('normal','走向普通战斗门',(598,190),'walk').action)

    def test_slow_ocr_frame_still_continues_the_same_walk(self):
        r=self.start()
        r.now=1.+2.2
        s=r.propose('normal','走向普通战斗门',(598,190),'walk')
        self.assertEqual((s.action,r.pending),('walk','normal'))


class CloseCrossing(unittest.TestCase):
    def setUp(self):
        self.g=view(3,0)
        self.img=cv2.cvtColor(self.g,cv2.COLOR_GRAY2BGR)
        self.text=RoomText()
        self.text.number='3/12'
        self.route=Route()
        self.route.floor,self.route.total=3,12
        self.route.background=True
        self.actions=[]
        self.doorway=Mock(return_value=('normal',525,112))
        self.threshold=Mock(return_value=525)
        self.lintel=Mock(return_value=None)
        self.enterContext(patch('hotel_route.doorway',self.doorway))
        self.enterContext(patch('hotel_route.threshold_center',self.threshold))
        self.enterContext(patch('hotel_route.portal_lintel',self.lintel))
        for name in ('supply_opening','low_sill','close_arch','portal_lintel',
                     'front_opening','side_sill','open_leaf','door_handle'):
            self.enterContext(patch('hotel_route.'+name,return_value=None))

    def frame(self,t):
        seen=self.route.observe(self.img,self.g,'doors',t,self.text)
        if seen.action:
            self.actions.append((t,seen.action,seen.label))
            self.route.record(seen.action,t+.02)
        return seen

    def act(self,t):
        for i in range(8):
            seen=self.frame(t+i*.15)
            if seen.action:
                return seen
        self.fail('no navigation action')

    def lose_crest(self):
        self.threshold.return_value=None
        self.doorway.return_value=None
        self.g=view(3,10)
        self.img=cv2.cvtColor(self.g,cv2.COLOR_GRAY2BGR)

    def approach_and_cross(self):
        seen=self.act(1.)
        self.assertEqual(seen.action,'walk')
        self.assertIn('走向',seen.label)
        # A close verified walk starts the crossing continuation state.
        self.assertTrue(self.route.cross_near)
        self.doorway.return_value=None
        seen=self.act(1.6)
        self.assertEqual((seen.action,seen.label),('walk','希尔伯特旅馆 · 穿过金色门框'))
        self.assertEqual(self.route.cross_steps,1)
        return self.route

    def test_crest_loss_at_threshold_continues_forward_instead_of_retreating(self):
        route=self.approach_and_cross()
        # The opening can no longer be measured from inside the doorway, but
        # the verified forward step still moved and the crest is out of view.
        self.lose_crest()
        seen=self.act(3.2)
        self.assertEqual((seen.action,seen.label),('walk','希尔伯特旅馆 · 继续穿过房门'))
        self.assertEqual(route.back_steps,0)
        self.assertEqual(route.cross_steps,2)
        self.assertLess(route.cross_steps,CROSS_CONTINUE_LIMIT)

    def test_committed_crossing_is_not_paused_by_a_stale_crest(self):
        route=self.approach_and_cross()
        self.lose_crest()
        self.doorway.return_value=('normal',520,90)
        for i in range(8):
            seen=self.frame(3.2+i*.15)
            if seen.action:
                self.assertEqual((seen.action,seen.label),
                                 ('walk','希尔伯特旅馆 · 继续穿过房门'))
                break

    def test_first_missing_crest_after_close_walk_crosses_without_waiting(self):
        seen=self.act(1.)
        self.assertEqual(seen.action,'walk')
        self.assertEqual(self.route.cross_steps,0)
        self.assertTrue(self.route.crossing_ready(self.route.walk_at+2.))
        self.lose_crest()
        # The old 1.35 s caption window has expired, but the forward
        # commitment is still fresh. Do not enter the 1.4 s recheck or start
        # backing away from a door that is already under the character.
        now=self.route.walk_at+3.6
        seen=self.act(now)
        self.assertEqual((seen.action,seen.label),('walk','希尔伯特旅馆 · 继续穿过房门'))
        self.assertEqual(self.route.cross_steps,1)
        self.assertEqual(self.route.back_steps,0)

    def test_carved_lintel_recovers_the_opening_when_floor_mist_is_hidden(self):
        self.act(1.)
        self.lose_crest()
        self.lintel.return_value=(587,217)
        seen=self.act(self.route.walk_at+3.6)
        self.assertEqual(seen.action,'walk')
        self.assertEqual(self.route.cross_steps,1)
        self.assertEqual(self.route.back_steps,0)

    def test_blank_hud_frame_keeps_a_close_walk_authority(self):
        self.act(1.)
        route=self.route
        before=route.walk_at
        route.observe(self.img,self.g,'',before+.2,self.text)
        self.assertEqual(route.walk_at,before)
        self.assertTrue(route.cross_near)
        self.assertTrue(route.crossing_ready(before+.2))

    def test_recover_window_does_not_pause_a_started_crossing(self):
        route=self.approach_and_cross()
        self.lose_crest()
        now=route.recover_at-.5
        seen=self.frame(now)
        self.assertEqual((seen.action,seen.label),('walk','希尔伯特旅馆 · 继续穿过房门'))
        self.assertEqual(route.cross_steps,2)
        self.assertEqual(route.back_steps,0)

    def test_crossing_stops_at_the_bounded_multi_step_limit(self):
        route=self.approach_and_cross()
        for i in range(CROSS_CONTINUE_LIMIT-1):
            route.now+=.5
            seen=route.propose('cross','继续穿过房门',(640,80),'walk',confirmed=True)
            self.assertEqual((seen.action,seen.label),
                             ('walk','希尔伯特旅馆 · 继续穿过房门'))
            route.record('walk',route.now+.02)
        self.assertEqual(route.cross_steps,CROSS_CONTINUE_LIMIT)
        self.assertEqual(route.back_steps,0)
        route.now+=.5
        self.assertFalse(route.crossing_ready(route.now))
        seen=route.propose('cross','继续穿过房门',(640,80),'walk',confirmed=True)
        self.assertFalse(seen.action)
        self.assertEqual(route.back_steps,0)


class NearDoorRecovery(unittest.TestCase):
    def test_visible_opening_is_used_before_backing_off_for_the_crest(self):
        route=Route()
        route.background=True
        route.floor,route.total=2,12
        route.confirmed_room=(2,12)
        route.target_memory=TargetMemory(
            (2,12),'normal',480,100,door_id=1,reliable=2,
            near=True,approaching=True,approach_x=480,at=.1)
        img=cv2.cvtColor(draw('floor2'),cv2.COLOR_GRAY2BGR)
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        with patch('hotel_route.threshold_center',return_value=500):
            first=route.memory_recover(img,g,.5,None)
            second=route.memory_recover(img,g,.7,None)
        self.assertIsNotNone(first)
        self.assertEqual((second.action,route.pending),('walk','cross'))
        self.assertEqual(route.target_memory.backs,0)


class FreshWalkCheck(unittest.TestCase):
    def route(self):
        r=Route()
        r.floor,r.total=3,12
        r.background=True
        r.confirmed_room=(3,12)
        r.pending='normal'
        r.door_hint=('normal',610,220)
        r.last=('normal','walk',(610,220))
        return r

    def test_same_battle_door_may_shift_while_the_camera_settles(self):
        g=draw('floor3')
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        text=RoomText()
        text.number='3/12'
        with patch('hotel_route.doorway',return_value=('normal',600,190)):
            self.assertTrue(self.route().confirm_walk(img,g,text))
        with patch('hotel_route.doorway',return_value=('normal',520,120)):
            self.assertFalse(self.route().confirm_walk(img,g,text))
        with patch('hotel_route.doorway',return_value=('hard',600,190)):
            self.assertFalse(self.route().confirm_walk(img,g,text))
        supply=self.route()
        supply.pending='supply'
        supply.door_hint=('supply',610,220)
        supply.last=('supply','walk',(610,220))
        with patch('hotel_route.doorway',return_value=('supply',600,190)):
            self.assertTrue(supply.confirm_walk(img,g,text))


class TurnContinuation(unittest.TestCase):
    def start(self, first=500, background=False):
        r=Route()
        r.floor,r.total=2,12
        r.background=background
        r.door_id=1
        r.now=0.
        s=r.propose('normal','对准普通战斗门',(first,200),'turn_right')
        self.assertFalse(s.action)
        s=r.propose('normal','对准普通战斗门',(first,200),'turn_right')
        self.assertEqual(s.action,'turn_right')
        r.record('turn_right',1.)
        r.turn_measured=True
        return r

    def test_measured_turn_continues_with_a_fresh_angle(self):
        r=self.start()
        r.now=1.2
        s=r.propose('normal','对准普通战斗门',(560,200),'turn_right')
        self.assertEqual((s.action,r.pending),('turn_right','normal'))

    def test_unresponsive_or_too_early_turn_keeps_the_settle_frame(self):
        r=self.start()
        r.turn_measured=False
        r.now=1.2
        self.assertFalse(r.propose('normal','对准普通战斗门',(560,200),'turn_right').action)
        r=self.start()
        r.now=1.05
        self.assertFalse(r.propose('normal','对准普通战斗门',(560,200),'turn_right').action)

    def test_large_overshoot_is_not_continued_blindly(self):
        r=self.start(first=420)
        r.now=1.2
        self.assertFalse(r.propose('normal','对准普通战斗门',(780,200),'turn_right').action)

    def test_slow_ocr_frame_still_continues_the_same_turn(self):
        r=self.start()
        r.now=1.+2.2
        s=r.propose('normal','对准普通战斗门',(560,200),'turn_right')
        self.assertEqual((s.action,r.pending),('turn_right','normal'))

    def test_old_turn_token_still_expires(self):
        r=self.start()
        r.now=1.+TURN_CONTINUE_WINDOW+.01
        self.assertFalse(r.propose('normal','对准普通战斗门',(560,200),'turn_right').action)

    def test_background_measured_turn_continues_with_a_fresh_angle(self):
        r=Route()
        r.floor,r.total=2,12
        r.background=True
        r.door_id=1
        r.now=0.
        r.propose('normal','对准普通战斗门',(500,200),'turn_left')
        s=r.propose('normal','对准普通战斗门',(500,200),'turn_left')
        self.assertEqual(s.action,'turn_left')
        r.record('turn_left',1.)
        r.turn_measured=True
        r.now=1.2
        s=r.propose('normal','对准普通战斗门',(455,200),'turn_left')
        self.assertEqual((s.action,r.pending),('turn_left','normal'))

    def test_background_unmeasured_turn_keeps_the_settle_frame(self):
        r=Route()
        r.floor,r.total=2,12
        r.background=True
        r.door_id=1
        r.now=0.
        r.propose('normal','对准普通战斗门',(500,200),'turn_left')
        r.propose('normal','对准普通战斗门',(500,200),'turn_left')
        r.record('turn_left',1.)
        r.turn_measured=False
        r.now=1.2
        self.assertFalse(r.propose('normal','对准普通战斗门',(455,200),'turn_left').action)


class ForegroundNearDoorTolerance(unittest.TestCase):
    def route(self,after=None,background=False):
        r=Route()
        r.background=background
        r.floor,r.total=3,12
        r.confirmed_room=r.marker_room=(3,12)
        r.focus_kind='normal'
        r.approaching=True
        r.walks=8
        r.door_id=1
        r.now=5.
        r.after=after
        return r

    def decision(self,route,x,y=203,feedback=None):
        g=view(3,0)
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        with (patch('hotel_route.doorway',return_value=('normal',x,y)),
              patch('hotel_route.threshold_center',return_value=None),
              patch('hotel_route.portal_lintel',return_value=None),
              patch.object(Route,'feedback',return_value=feedback or Feedback())):
            return route._choose_door(img,g,5.,None,3)

    def test_small_lateral_offset_at_the_door_still_walks(self):
        route=self.route()
        # aim is 548; 38px off is well inside the opening but used to trigger
        # a full two-frame alignment turn before every close step.
        seen=self.decision(route,510)
        self.assertIn('走向普通战斗门',seen.label)

    def test_large_lateral_offset_still_aligns_first(self):
        route=self.route()
        seen=self.decision(route,610)
        self.assertIn('对准普通战斗门',seen.label)

    def test_productive_alignment_is_reported_as_progress(self):
        route=self.route(after=((560,203),'turn_right'))
        seen=self.decision(route,510)
        self.assertIn('走向普通战斗门',seen.label)
        self.assertTrue(route.heading_progress)

    def test_marker_motion_continues_turn_when_flow_reads_still(self):
        route=self.route(after=((542,120),'turn_left'))
        route.turn_continue=('normal',route.door_id,(542,120),'turn_left',4.)
        route.turn_measured=False
        seen=self.decision(route,471,y=120,feedback=Feedback(still=True))
        self.assertEqual((seen.action,route.pending),('turn_left','normal'))
        self.assertTrue(route.turn_measured)
        self.assertTrue(route.heading_progress)

    def test_rising_crest_continues_walk_when_flow_misses_the_step(self):
        route=self.route(after=((520,228),'walk'))
        route.walk_continue=('normal',route.door_id,(520,228),4.4)
        route.walk_at=4.4
        route.walk_measured=False
        route.walk_still=True
        seen=self.decision(route,513,y=223,feedback=Feedback(still=True))
        self.assertEqual((seen.action,route.pending),('walk','normal'))
        self.assertTrue(route.walk_measured)
        self.assertFalse(route.walk_still)

    def test_near_lane_turn_removes_blind_crossing_authority(self):
        route=self.route(after=((560,210),'walk'))
        route.cross_near=True
        route.cross_steps=2
        seen=self.decision(route,400,y=150)
        self.assertIn('对准普通战斗门',seen.label)
        self.assertFalse(route.cross_near)
        self.assertEqual(route.cross_steps,0)


if __name__=='__main__':
    unittest.main()
