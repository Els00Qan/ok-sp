"""An obscured battle door may outrank the one being followed when it reappears."""
import unittest
from unittest.mock import Mock

from hotel_route import Route


class FocusedBattleTest(unittest.TestCase):
    normal=('normal',361,271)
    hard=('hard',703,271)

    def setUp(self):
        self.r=r=Route()
        r.floor=2
        r.total=8
        r.confirmed_room=r.marker_room=(2,8)
        r.background=True
        r.focus_kind='hard'
        r.door_id=2
        r.door_hint=('hard',748,271)
        r.markers[2]=(r.door_hint,3.8)
        r.alternatives=[self.hard]
        for stamp in (3.51,3.8):r._remember_target(r.door_hint,stamp)

    def test_keeps_visible_committed_crest(self):
        picked=self.r._focused_battle(self.normal,2,4.2)
        self.assertEqual(picked,self.hard)
        self.assertEqual(self.r.alternatives,[self.normal])
        # Foreground choice is still subject to an independent fresh OCR veto.
        reader=Mock()
        reader.words.return_value=[('无尽',703,288)]
        self.assertIsNone(self.r.verified_door(picked,None,None,reader,2))

    def test_never_replaces_with_memory_or_ambiguous_peak(self):
        for options in ([],[('hard',378,271)],[('hard',113,271)],
                        [self.hard,('hard',1021,271)],[('event',710,270)]):
            self.r.alternatives=list(options)
            self.assertEqual(self.r._focused_battle(self.normal,2,4.2),self.normal)
            self.assertEqual(self.r.alternatives,options)

    def test_requires_room_identity_and_confirmed_history(self):
        for kind in ('event','supply','final'):
            raw=(kind,351,269)
            self.assertEqual(self.r._focused_battle(raw,2,4.2),raw)
        self.assertEqual(self.r._focused_battle(self.normal,3,4.2),self.normal)
        self.r.target_memory.reliable=1
        self.assertEqual(self.r._focused_battle(self.normal,2,4.2),self.normal)
        self.r.target_memory.reliable=2
        self.r.door_id=3
        self.assertEqual(self.r._focused_battle(self.normal,2,4.2),self.normal)


class RankOneRecheck(unittest.TestCase):
    def test_full_line_needs_both_reads_a_single_gold_stem_and_no_conflict(self):
        import numpy as np
        import hotel_resume
        img=np.zeros((720,1280,3),dtype=np.uint8)
        img[166:176,165]=(167,229,241)
        label='辉煌岁月层级难度'
        reader=Mock()
        reader.words.return_value=[(label,101,170)]
        good=[[(label+'1',.977)]]
        read=reader.ocr.ocr
        read.side_effect=[good,good]
        self.assertEqual(hotel_resume.room_context(reader,img),('辉煌岁月层级',1))
        self.assertEqual(read.call_count,2)
        for bad in (None, [[]], [[('1',.98)]], [[(label+'II',.99)]],
                    [[('摩登时代层级难度I',.99)]], [[(label+'I',.94)]], RuntimeError()):
            read.side_effect=[good,bad]
            self.assertIsNone(hotel_resume.room_context(reader,img))
        read.reset_mock()
        read.side_effect=[good,good]
        reader.words.side_effect=lambda _,x,*args:[(label+('IV' if x==0 else ''),100,170)]
        self.assertIsNone(hotel_resume.room_context(reader,img))
        reader.words.side_effect=None
        img[166:176,160]=(167,229,241)
        self.assertIsNone(hotel_resume.room_context(reader,img))
        read.assert_not_called()

    def test_digit_on_secondary_scale_is_only_a_candidate(self):
        import hotel_resume
        import numpy as np
        img=np.zeros((720,1280,3),dtype=np.uint8)
        img[166:176,165]=(167,229,241)
        label='辉煌岁月层级难度'
        reader=Mock()
        reader.words.side_effect=lambda _,x,*args:[(label+('1' if x==0 or args[-1]==3 else ''),100,170)]
        self.assertEqual(hotel_resume.room_context(reader,img),('辉煌岁月层级',1))
        img[166:176,165]=210
        self.assertIsNone(hotel_resume.room_context(reader,img))


class CrownCollision(unittest.TestCase):
    def test_same_crown_cannot_be_demoted_by_weaker_sword(self):
        import hotel_route as route
        crown=(2,-.87,481,120,'final')
        same=(1,-.61,480,116,'hard')
        close=(1,-.84,481,119,'hard')
        separate=(1,-.63,570,122,'hard')
        normal=(0,-.61,480,116,'normal')
        marks=[same,separate,normal,crown,close]
        self.assertEqual(route.resolve_crown_collision(marks),[separate,normal,crown,close])
        other=(2,-.82,481,120,'final')
        self.assertEqual(route.resolve_crown_collision([same,other]),[same,other])

    def test_final_shift_requires_consistent_floor_crest_caption_and_side(self):
        from unittest.mock import patch
        import hotel_route as route
        p=route.Route()
        p.background=True
        p.floor=7
        p.total=8
        p.confirmed_room=(7,8)
        p.pending='final'
        p.door_hint=('final',316,26)
        p.last=('final','left',(448,26))
        v=Mock()
        cap=[('首领战斗',315,53)]
        v.words.side_effect=lambda img,x,*a:[('7/8',50,110)] if x==19 else cap
        with patch.object(route,'doorway',return_value=p.door_hint) as door, patch.object(
                route,'floor_number',return_value=(7,8)) as hud:
            ok=lambda:p.confirm_final_shift(None,None,v)
            self.assertTrue(ok())
            cap.append(('宝箱',319,63))
            self.assertFalse(ok())
            cap.pop()
            hud.return_value=(7,12)
            self.assertFalse(ok())
            hud.return_value=(7,8)
            for wrong in (('hard',316,26),('final',325,26),('final',316,40),None):
                door.return_value=wrong
                self.assertFalse(ok())
            door.return_value=p.door_hint
            for move in ('right','walk','back','turn_left'):
                p.last=('final',move,(448,26))
                self.assertFalse(ok())

    def test_live_numerator_and_denominator_remain_required(self):
        import hotel_route as route
        reader=Mock()
        for room,floor,allowed in [('7/8',7,True),('7/12',7,False),('6/8',6,False),
                                   ('11/12',11,True),('7/8',11,False),('7',7,False)]:
            reader.words.return_value=[(room,50,110)]
            mark=('final',481,120)
            self.assertEqual(route.combat_target(mark,None,None,reader,floor),mark if allowed else None)


class ShortEventDoor(unittest.TestCase):
    def test_short_event_realign_requires_a_fresh_isolated_target(self):
        from unittest.mock import patch
        import hotel_route as route
        r=route.Route()
        r.floor,r.total=r.confirmed_room=(6,8)
        r.focus_kind=r.pending='event'
        r.door_hint=('event',660,181)
        r.last=('event','right',(724,181))
        r.walks=2
        r.background=True
        r.now=10.
        with patch.object(route,'doorway',return_value=('event',654,177)) as fresh, patch.object(
                r,'sole_event_door',return_value=True) as sole:
            ok=lambda:r.confirm_event_shift(None,None,Mock())
            self.assertTrue(ok())
            sole.return_value=False
            self.assertFalse(ok())
            sole.return_value=True
            for target in (('event',641,181),('hard',654,177),('event',654,168),None):
                fresh.return_value=target
                self.assertFalse(ok())
            fresh.return_value=r.door_hint
            r.corrections=[(9.,'left')]
            self.assertFalse(ok())
            r.corrections=[]
            r.align_steps=5
            self.assertFalse(ok())
            r.align_steps=1
            r.confirmed_room=(6,12)
            self.assertFalse(ok())

    def test_requires_the_live_room_crest_and_exact_caption(self):
        import cv2
        import numpy as np
        import hotel_route as route
        from unittest.mock import patch
        r=route.Route()
        r.floor=6
        r.total=8
        r.confirmed_room=(6,8)
        img=np.zeros((720,1280,3),dtype=np.uint8)
        g=img[:,:,0].copy()
        mark=('event',640,291)
        v=Mock()
        v.words.return_value=[('随机事件',640,311)]
        with patch.object(route,'floor_number',return_value=(6,8)) as live:
            def ok():
                return r.sole_event_door(mark,img,g,v)
            self.assertFalse(ok())
            g[283:300,632:649]=cv2.resize(route.T['event'],(17,17))
            self.assertTrue(ok())
            self.assertEqual(r.verified_door(mark,img,g,v,6),mark)
            r.alternatives=[('hard',840,290)]
            self.assertFalse(ok())
            r.alternatives=[]
            for other in ('住宿激励','战斗','战斗·困难','补给商店','随机事件'):
                v.words.return_value=[('随机事件',640,311),(other,641,313)]
                self.assertFalse(ok())
            v.words.return_value=[('随机事件',640,311)]
            live.return_value=(6,12)
            self.assertFalse(ok())
            r.confirmed_room=(6,12)
            r.total=12
            self.assertFalse(ok())
            self.assertIsNone(r.verified_door(mark,img,g,v,6))


class ResumedRoomIdentity(unittest.TestCase):
    def test_pause_keeps_only_agreed_room_not_stale_vendor_state(self):
        import hotel
        for recovery,expected in (((4,12),(4,12)),((5,12),None),((4,8),None)):
            h=hotel.Hotel()
            h.route.confirmed_room=(4,12)
            h.route.inside_shop=h.route.vendor=True
            h.recovery.floor,h.recovery.total_rooms=recovery
            h.recovery.stop('仍未过门',retry_kind='route')
            h.resume_stage('route',113.)
            self.assertEqual(h.route.confirmed_room,expected)
            self.assertFalse(h.route.inside_shop or h.route.vendor or h.route.pending)


class PhoneBorder(unittest.TestCase):
    def test_occluded_title_requires_a_full_local_reread(self):
        from hotel_route import PhoneEvent
        v=Mock()
        v.words.return_value=[('机事售',364,269)]
        self.assertFalse(PhoneEvent._left_phone_title(None,v,(359,268)))
        v.words.return_value=[('随机事件',353,269)]
        self.assertTrue(PhoneEvent._left_phone_title(None,v,(359,268)))
        self.assertFalse(PhoneEvent._left_phone_title(None,v,(330,268)))
        v.words.return_value.append(('支付',370,274))
        self.assertFalse(PhoneEvent._left_phone_title(None,v,(359,268)))

    def test_short_caption_needs_both_reads_at_specific_crest(self):
        import numpy as np
        from hotel_route import PhoneEvent
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        v.words.return_value=[('随机事',346,268)]
        self.assertTrue(PhoneEvent._left_phone_title(img,v,(359,268)))
        self.assertEqual(v.words.call_count,2)
        self.assertFalse(PhoneEvent._left_phone_title(img,v,(349,268)))
        self.assertFalse(PhoneEvent._left_phone_title(img,v,None))
        v.words.side_effect=lambda *a:[('随机事',346,268)] if a[-1]==1.5 else [('机事售',364,269)]
        self.assertFalse(PhoneEvent._left_phone_title(img,v,(359,268)))

    def test_scroll_is_not_an_arbitrary_digit(self):
        import numpy as np
        from hotel_route import PhoneEvent
        img=np.zeros((720,1280,3),dtype=np.uint8)
        strip=img[565:582,898:920]
        self.assertFalse(PhoneEvent._gold_scroll(img))
        strip[4:14,13:15]=(85,195,234)
        strip[6:12,9:11]=(85,195,234)
        self.assertFalse(PhoneEvent._gold_scroll(img))
        strip[15,:10]=(85,195,234)
        self.assertTrue(PhoneEvent._gold_scroll(img))
        strip[10,1]=(85,195,234)
        self.assertFalse(PhoneEvent._gold_scroll(img))
