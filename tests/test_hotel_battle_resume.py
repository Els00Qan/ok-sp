"""Regressions for the 2027-01-01 hotel battle/resume fixes."""
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from actions import DEFAULTS
from hotel import Hotel
from hotel_resume import DoorRecovery


class LastRoomBoss(unittest.TestCase):
    """The current hourglass, not a stale door or a boss name, owns the fight."""
    def setUp(self):
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,guard=True,
                      hotel_level='未来层级',hotel_difficulty=3,hotel_return=False)
        self.img=np.zeros((720,1280,3),np.uint8)
        self.img[50:55,447:834]=220
        self.reader=Mock()
        self.reader.words.return_value=[]
        self.scores=dict(clock=.83,enemy=.89,exit=.94,objective=.48)
        self.h=Hotel()
        self.h.route.confirmed_room=(11,12)

    def prompt(self,t,floor,stage='start'):
        with (patch('hotel.room_objective',return_value=stage),
              patch('hotel.floor_number',return_value=floor),
              patch('hotel.timed_battle',return_value='')):
            return self.h.observe(self.img,None,self.reader,self.cfg,t)

    def start(self,floor=(12,12),*,record=True):
        self.assertFalse(self.prompt(10.,floor).action)
        seen=self.prompt(10.2,floor)
        self.assertEqual(seen.action,'F')
        if record:self.h.record(seen,10.3)
        return seen

    def fight(self,t,battle=('战斗中',None,'')):
        with patch('hotel.score',side_effect=lambda g,k:self.scores.get(k,0.)):
            return self.h.observe(self.img,battle,self.reader,self.cfg,t)

    def test_final_fraction_supports_both_layouts_without_any_target_text(self):
        for total in (8,12):
            self.h=Hotel()
            self.h.route.confirmed_room=(total-1,total)
            self.start((total,total))
            with (patch('hotel.named_target',side_effect=AssertionError),
                  patch('hotel.timed_battle',side_effect=AssertionError)):
                self.assertFalse(self.fight(11.).action)
                self.assertEqual(self.h.kind,'boss')
                self.assertEqual(self.fight(11.2).action,'attack')
                self.assertEqual(self.fight(11.3,('预警',(10,10),'guard')).action,'guard')

    def test_no_name_probe_in_any_tier_with_confirmed_progress(self):
        for level in ('辉煌岁月层级','窃语与秘辛层级','摩登时代层级'):
            self.h=Hotel()
            self.cfg['hotel_level']=level
            self.start()
            with patch('hotel.named_target',side_effect=AssertionError):
                self.assertFalse(self.fight(12.).action)
                self.assertEqual(self.fight(12.2).action,'attack')

    def test_partial_animation_and_slow_capture_after_dispatch(self):
        self.start()
        self.prompt(10.8,None,'')
        self.prompt(12.2,(12,12),'approach')
        with patch.dict(self.scores,clock=.2):
            self.assertFalse(self.fight(13.1).action)
            self.assertTrue(self.h.attack_blocked)
        self.assertFalse(self.fight(17.2).action)
        self.assertEqual(self.fight(17.4).action,'attack')

    def test_no_fight_from_old_door_unposted_prompt_or_stale_dispatch(self):
        self.h.route.confirmed_room=(12,12)
        seen=self.start(record=False)
        self.assertFalse(self.fight(11.).action)
        self.assertTrue(self.h.attack_blocked)
        self.h=Hotel()
        seen=self.start(record=False)
        self.h.record(seen,12.)
        self.assertFalse(self.fight(12.6).action)
        self.assertTrue(self.h.attack_blocked)

    def test_disagreement_incomplete_fraction_or_duplicate_time_never_arms(self):
        for first,second,t in [((11,12),(12,12),10.2),((12,12),None,10.2),
                               (None,(12,12),10.2),((8,8),(12,12),10.2),
                               ((12,12),(12,12),10.)]:
            self.h=Hotel()
            self.prompt(10.,first)
            self.h.record(self.prompt(t,second),10.3)
            self.fight(11.)
            self.assertFalse(self.fight(11.3).action)
            self.assertTrue(self.h.attack_blocked)

    def test_ordinary_progress_cannot_use_boss_hud_or_handoff_names(self):
        self.cfg['hotel_level']='摩登时代层级'
        self.start((5,12))
        with patch('hotel.named_target',side_effect=AssertionError):
            self.fight(11.)
            self.assertFalse(self.fight(11.3).action)
            self.assertTrue(self.h.attack_blocked)
        with patch.dict(self.scores,objective=.91),patch('hotel.read_count',return_value=(1,7)):
            self.fight(11.6)
            self.assertEqual(self.fight(11.9).action,'attack')
            self.assertEqual(self.h.kind,'normal')

    def test_missing_anchors_or_ordinary_counter_do_not_authorize_boss(self):
        for key,value in [('clock',.41),('exit',.64),('enemy',.52),('objective',.93)]:
            self.h=Hotel()
            self.start()
            with patch.dict(self.scores,{key:value}):
                self.fight(11.)
                self.assertFalse(self.fight(11.2).action)
                self.assertTrue(self.h.attack_blocked)
        self.img[:]=0
        self.h=Hotel()
        self.start()
        self.fight(11.)
        self.assertFalse(self.fight(11.2).action)
        self.assertTrue(self.h.attack_blocked)

    def test_detached_lights_in_real_room_offsets_are_not_low_hp(self):
        from hotel import boss_health
        for segments in (((29,12),(312,5)),((227,4),)):
            img=np.zeros((720,1280),np.uint8)
            for x,width in segments:img[50:55,447+x:447+x+width]=220
            self.assertIsNone(boss_health(img))
        img[:]=0
        img[50:55,447:450]=220
        self.assertEqual(boss_health(img),1)

    def test_departure_or_interrupt_invalidates_health_bridge(self):
        for event in ('interrupt','prepare_stay','finish','result','change','expire'):
            self.h=Hotel()
            self.start()
            self.fight(11.)
            self.assertEqual(self.fight(11.2).action,'attack')
            if event in ('finish','result'):self.prompt(11.5,(12,12),event)
            elif event=='change':self.cfg['hotel_difficulty']+=1
            elif event!='expire':getattr(self.h,event)()
            t=28. if event=='expire' else 12.
            self.fight(t)
            self.assertFalse(self.fight(t+.2).action,event)
            self.assertTrue(self.h.attack_blocked,event)


class SecondTierBoss(unittest.TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.img[50:55,447:834]=220
        self.gray=cv2.cvtColor(self.img,cv2.COLOR_BGR2GRAY)
        self.reader=Mock()
        self.goal='击败“经理”＆“总监”'
        self.title='“经理”&“总监”'
        self.reader.words.side_effect=lambda img,x,*a:[(self.goal if x==44 else self.title,0,0)]
        self.cfg=dict(DEFAULTS,hotel=True,hotel_route=True,hotel_start=True,
                      hotel_level='窃语与秘辛层级',hotel_difficulty=2,guard=True)
        self.h=Hotel()
        self.scores=dict(clock=.79,enemy=.96,exit=.98,objective=.47,boss=.44,boss_title=.16)
        p=patch('hotel.score',side_effect=lambda g,k:self.scores.get(k,0.))
        p.start()
        self.addCleanup(p.stop)

    def check(self,t,battle=('战斗中',None,'')):
        return self.h._observe_battle(self.img,battle,self.reader,self.cfg,t,self.gray)

    def test_both_labels_required_on_two_fresh_frames(self):
        self.assertFalse(self.check(10.).action)
        self.assertTrue(self.h.attack_blocked)
        self.assertFalse(self.check(10.).action)
        self.assertEqual(self.h.kind,'')
        self.assertFalse(self.check(10.25).action)
        self.assertEqual(self.h.kind,'boss')
        self.assertEqual(self.check(10.5).action,'attack')
        self.assertEqual(self.check(10.6,('按键提示',(112,112),'guard')).action,'guard')
        self.assertEqual(self.check(10.8).action,'attack')

    def test_modern_boss_needs_its_own_two_observations(self):
        self.assertFalse(self.check(10.).action)
        self.cfg.update(hotel_level='摩登时代层级',hotel_difficulty=1)
        self.goal='击败无魂勋爵'
        self.title='无魂勋爵'
        self.assertFalse(self.check(10.3).action)
        self.assertEqual(self.h.kind,'')
        self.assertFalse(self.check(10.5).action)
        self.assertEqual(self.h.kind,'boss')
        self.assertEqual(self.check(10.7).action,'attack')

    def test_modern_name_in_wrong_tier_or_only_one_location(self):
        self.goal='击败无魂勋爵'
        self.title='无魂勋爵'
        self.assertFalse(self.check(10.).action)
        self.assertIsNone(self.h.named_proof)
        self.cfg.update(hotel_level='摩登时代层级')
        self.title='无魂勋爵 II'
        self.assertFalse(self.check(10.6).action)
        self.assertIsNone(self.h.named_proof)

    def test_no_solo_or_unrelated_fight(self):
        for field,value in [('goal','击败“经理”'),('title','总监'),('title',''),
                            ('goal','击败所有敌人0/1'),('title','经理&总监其他')]:
            with self.subTest(field=field,value=value),patch.object(self,field,value):
                for i in range(3):
                    self.assertFalse(self.check(10.+i*.3).action)
                    self.assertTrue(self.h.attack_blocked)
                self.assertIsNone(self.h.named_proof)
        for key,val in [('hotel_start',False),('hotel_route',False),('hotel_level','摩登时代层级')]:
            with patch.dict(self.cfg,{key:val}):
                self.assertFalse(self.check(12.).action)
                self.assertIsNone(self.h.named_proof)

    def test_missing_anchors_and_expired_pair_cannot_arm_attacks(self):
        for key in ('clock','enemy','exit'):
            with patch.dict(self.scores,{key:.39}):
                self.assertFalse(self.check(11.).action)
                self.assertIsNone(self.h.named_proof)
        self.gray[:]=0
        self.assertFalse(self.check(12.).action)
        self.assertIsNone(self.h.named_proof)
        self.gray[50:55,447:834]=230
        self.assertFalse(self.check(13.).action)
        self.assertFalse(self.check(18.5).action)
        self.assertTrue(self.h.attack_blocked)
        self.h.interrupt()
        self.assertFalse(self.check(18.8).action)
        self.assertTrue(self.h.attack_blocked)


class BattleDarkHud(unittest.TestCase):
    def hotel(self):
        h = Hotel()
        h.session_seen = True
        h.stage = 'doors'
        h.route.confirmed_room = (5, 12)
        h.nav_active_at = 85.
        h.dark_since = 80.
        h.foreground = True
        return h

    def frame(self):
        return np.zeros((720, 1280, 3), np.uint8)

    def test_confirmed_timed_battle_never_opens_pause_from_dark_hud(self):
        h = self.hotel()
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True)
        reader = Mock()
        reader.words.return_value = []
        with (patch('hotel.room_objective', return_value=''),
              patch('hotel.timed_battle', return_value='normal'),
              patch('hotel.score', return_value=.96)):
            first = h.observe(self.frame(), None, reader, cfg, 90.)
            second = h.observe(self.frame(), None, reader, cfg, 91.)
        self.assertNotIn('准备打开暂停菜单', first.label)
        self.assertNotEqual(second.action, 'menu')

    def test_recent_verified_battle_protects_dark_hud_even_if_timer_flickers(self):
        h = self.hotel()
        h.kind = 'normal'
        h.verified_until = 95.
        h.last_valid = 80.
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True)
        reader = Mock()
        reader.words.return_value = []
        with (patch('hotel.room_objective', return_value=''),
              patch('hotel.timed_battle', return_value=''),
              patch('hotel.score', return_value=.96)):
            first = h.observe(self.frame(), None, reader, cfg, 90.)
            second = h.observe(self.frame(), None, reader, cfg, 91.)
        self.assertNotIn('准备打开暂停菜单', first.label)
        self.assertNotEqual(second.action, 'menu')

    def test_true_dark_room_still_opens_pause_after_the_guard(self):
        h = self.hotel()
        h.kind = ''
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True)
        reader = Mock()
        reader.words.return_value = []
        with (patch('hotel.room_objective', return_value=''),
              patch('hotel.timed_battle', return_value=''),
              patch('hotel.score', return_value=.96)):
            first = h.observe(self.frame(), None, reader, cfg, 90.)
            second = h.observe(self.frame(), None, reader, cfg, 91.)
        self.assertIn('准备打开暂停菜单', first.label)
        self.assertEqual(second.action, 'menu')

    def test_unknown_dark_room_still_requests_native_reset_without_a_floor(self):
        h = self.hotel()
        h.kind = ''
        h.route.confirmed_room = None
        h.recovery.floor = h.recovery.total_rooms = None
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True)
        reader = Mock()
        reader.words.return_value = []
        with (patch('hotel.room_objective', return_value=''),
              patch('hotel.timed_battle', return_value=''),
              patch('hotel.score', return_value=.96),
              patch('hotel.floor_number', return_value=None)):
            first = h.observe(self.frame(), None, reader, cfg, 90.)
            second = h.observe(self.frame(), None, reader, cfg, 91.)
        self.assertIn('准备打开暂停菜单', first.label)
        self.assertEqual(second.action, 'menu')
        self.assertTrue(h.recovery.unstuck_allowed)
        self.assertFalse(h.recovery.halted)


class ResidualRecoveryFixes(unittest.TestCase):
    def test_exhausted_hourglass_requests_native_reset_without_manual_prompt(self):
        import hotel
        h = Hotel()
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True)
        img = np.zeros((720, 1280, 3), np.uint8)
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        with patch('hotel.floor_number', return_value=(6, 12)):
            seen = h.glass_reset(Mock(), img, g, cfg)
        self.assertEqual(seen.action, 'menu')
        self.assertEqual(seen.label, hotel.GLASS_RESET_LABEL)
        self.assertEqual((h.recovery.floor, h.recovery.total_rooms), (6, 12))
        self.assertEqual(h.recovery.last, ('pause', 6))
        self.assertTrue(h.recovery.unstuck_allowed)
        self.assertTrue(h.recovery.unstuck_permitted)


class SlowSearchBudget(unittest.TestCase):
    def test_foreground_observe_smooths_a_fast_frame_for_the_watchdog(self):
        h = Hotel()
        h.foreground = True
        h.route.confirmed_room = (2, 12)
        h.route.observed_floor = 2
        h.chest.observe = Mock(return_value=None)
        h.phone.observe = Mock(return_value=None)
        h.recovery.watch = Mock(return_value=None)
        h.route.observe = Mock(return_value=None)
        cfg = dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True)
        img = np.zeros((720, 1280, 3), np.uint8)
        reader = Mock()
        reader.words.return_value = []
        with (patch('hotel.room_objective', return_value='doors'),
              patch('hotel.timed_battle', return_value=''),
              patch('hotel.score', return_value=.96),
              patch('hotel.door_objective', return_value=True)):
            h.observe(img, None, reader, cfg, 100.)
            h.observe(img, None, reader, cfg, 100.9)
        self.assertTrue(h.recovery.watch.called)
        slow = h.recovery.watch.call_args.kwargs['slow']
        self.assertGreater(slow, .45)


class BattleHandoff(unittest.TestCase):
    def test_worker_module_can_run_the_mid_stay_header_regex(self):
        # The takeover path uses re.fullmatch on OCR words; a missing import
        # used to crash the worker loop whenever a header word was returned.
        import worker
        self.assertIs(worker.re.fullmatch(r'([1-9][0-9]?)/(8|12)', '3/12').group(1), '3')

    def test_handoff_accepts_an_active_timed_battle_as_inside(self):
        import queue_handoff as handoff
        route = Mock()
        route.reader = Mock()
        route.cam = Mock()
        captured = {}
        def wait(_route, predicate, *args, **kwargs):
            state = predicate(np.zeros((720, 1280, 3), np.uint8))
            captured['state'] = state
            return state
        with (patch.object(handoff, 'wait_observation', side_effect=wait),
              patch.object(handoff.hotel, 'room', return_value=''),
              patch.object(handoff.hotel, 'timed_battle', return_value='normal'),
              patch.object(handoff.hotel_entry, 'at_desk', return_value=False)):
            handoff.navigate(route, '', False, '辉煌岁月层级', initial=True)
        self.assertEqual(captured['state'], 'inside')
        route.cam.close.assert_not_called()

    def test_handoff_accepts_a_final_room_approach_hud_as_inside(self):
        import queue_handoff as handoff
        route=Mock()
        route.reader=Mock()
        route.cam=Mock()
        captured={}
        def wait(_route,predicate,*args,**kwargs):
            state=predicate(np.zeros((720,1280,3),np.uint8))
            captured['state']=state
            return state
        values={'progress':.93,'level':.79,'exit':.97,'start_goal':.76}
        with (patch.object(handoff,'wait_observation',side_effect=wait),
              patch.object(handoff.hotel,'room',return_value=''),
              patch.object(handoff.hotel,'timed_battle',return_value=''),
              patch.object(handoff.hotel,'score',side_effect=lambda g,k:values.get(k,0.)),
              patch.object(handoff.hotel_entry,'at_desk',return_value=False)):
            handoff.navigate(route,'',False,'辉煌岁月层级',initial=True)
        self.assertEqual(captured['state'],'inside')
        route.cam.close.assert_not_called()

    def test_handoff_accepts_final_room_with_readable_fraction_and_misread_objective(self):
        import queue_handoff as handoff
        route=Mock()
        route.reader=Mock()
        route.cam=Mock()
        captured={}
        def wait(_route,predicate,*args,**kwargs):
            state=predicate(np.zeros((720,1280,3),np.uint8))
            captured['state']=state
            return state
        values={'progress':.78,'level':.79,'exit':.52,'start_goal':.72}
        route.reader.words.return_value=[('辉煌岁月层级难度IV',105,170)]
        with (patch.object(handoff,'wait_observation',side_effect=wait),
              patch.object(handoff,'floor_number',return_value=(12,12)),
              patch.object(handoff.hotel,'room',return_value=''),
              patch.object(handoff.hotel,'timed_battle',return_value=''),
              patch.object(handoff.hotel,'score',side_effect=lambda g,k:values.get(k,0.)),
              patch.object(handoff.hotel_entry,'at_desk',return_value=False)):
            handoff.navigate(route,'',False,'辉煌岁月层级',initial=True)
        self.assertEqual(captured['state'],'inside')

    def test_handoff_accepts_room_objective_when_hud_templates_fail(self):
        import queue_handoff as handoff
        route=Mock(); route.reader=Mock(); route.cam=Mock()
        captured={}
        def wait(_route,predicate,*args,**kwargs):
            state=predicate(np.zeros((720,1280,3),np.uint8))
            captured['state']=state
            return state
        with (patch.object(handoff,'wait_observation',side_effect=wait),
              patch.object(handoff.hotel,'room',return_value=''),
              patch.object(handoff.hotel,'timed_battle',return_value=''),
              patch.object(handoff.hotel,'room_objective',return_value='doors'),
              patch.object(handoff.hotel,'score',return_value=0.),
              patch.object(handoff.hotel_entry,'at_desk',return_value=False),
              patch.object(handoff,'floor_number',return_value=None),
              patch.object(handoff.hotel,'at_checkout',return_value=False)):
            handoff.navigate(route,'',False,'辉煌岁月层级',initial=True)
        self.assertEqual(captured['state'],'inside')
        route.cam.close.assert_not_called()


class CloseDoorRetreat(unittest.TestCase):
    def test_retreat_after_a_measured_close_walk_survives_idle_animation(self):
        from hotel_route import Route
        from worker import same_door_view
        from tests.test_hotel_nav11 import RoomText, swords
        route = Route()
        route.floor, route.total = route.confirmed_room = (1, 12)
        route.pending = 'retreat'
        route.last = ('retreat', 'back', (640, 360))
        route.walk_at = 5.
        original = np.repeat(swords([610])[:, :, None], 3, axis=2)
        current = original.copy()
        current[96:346, 926:1176] = 70
        with (patch('worker.room', return_value='doors'),
              patch('hotel.timed_battle', return_value='')):
            self.assertTrue(same_door_view(original, current, RoomText(), route))
            for number in ('1/8', '2/12', ''):
                wrong = RoomText()
                wrong.number = number
                self.assertFalse(same_door_view(original, current, wrong, route))
            route.approach_x = 610
            lane = current.copy()
            lane[85:130, 590:630] = 255
            self.assertFalse(same_door_view(original, lane, RoomText(), route))
            route.walk_at = None
            self.assertFalse(same_door_view(original, current, RoomText(), route))

    def test_search_turn_survives_a_one_character_objective_ocr_misread(self):
        from hotel_route import Route
        from worker import same_door_view
        from tests.test_hotel_nav11 import RoomText
        route = Route()
        route.floor, route.total = route.confirmed_room = (2, 12)
        route.pending = 'search'
        route.last = ('search', 'turn_right', (1005, 200))
        original = np.zeros((720, 1280, 3), np.uint8)
        current = np.zeros_like(original)
        current[300:340, 300:700] = 120
        class Caption(RoomText):
            def words(self, img, left, top, *args, **kwargs):
                if left == 33 and top == 185:
                    return [('选择一扇门进人下一房间', 90, 200)]
                return super().words(img, left, top, *args, **kwargs)
        with (patch('worker.room', return_value='lobby'),
              patch('hotel.timed_battle', return_value='')):
            # A remembered turn with no fresh caption is never sufficient.
            self.assertFalse(same_door_view(original, current, RoomText(), route))
            reader = Caption()
            with patch('hotel.score', return_value=.76):
                self.assertFalse(same_door_view(original, current, reader, route))
                reader.number = '2/12'
                self.assertTrue(same_door_view(original, current, reader, route))
                reader.number = ''
                self.assertFalse(same_door_view(original, current, reader, route))


class UnlimitedRecoveryAndRun(unittest.TestCase):
    def test_checkout_counts_completed_resets_and_stops_without_another_menu(self):
        from hotel import Checkout
        c=Checkout()
        for i in range(c.MAX_RESETS):
            self.assertEqual(c.reset_or_stop(10.+i*10).action,'menu')
            c.reset_ready(12.+i*10)
        seen=c.reset_or_stop(100.)
        self.assertFalse(seen.action)
        self.assertIsNone(c.last)
        self.assertTrue(c.halted)
        self.assertIn('退房门连续定位失败',seen.label)

    def test_delivered_resets_are_bounded_per_room_not_by_ocr_samples(self):
        from hotel_resume import DoorRecovery
        r=DoorRecovery()
        r.floor=3
        for i in range(r.MAX_RESETS_PER_ROOM):
            r.phase='pause'
            r.unstuck_allowed=True
            self.assertFalse(r.confirm('unstuck','复核',(450,310)).action)
            self.assertEqual(r.confirm('unstuck','复核',(450,310)).action,'click')
            self.assertEqual(r.resets_by_room.get(3,0),i)
            r.record(3.+i)
            r.interrupt()
        r.phase='pause'
        r.floor=4
        self.assertFalse(r.confirm('unstuck','复核',(450,310)).action)
        self.assertEqual(r.confirm('unstuck','复核',(450,310)).action,'click')
        r.floor=3
        self.assertFalse(r.confirm('unstuck','复核',(450,310)).action)
        self.assertTrue(r.halted)
        self.assertIsNone(r.last)
        self.assertFalse(r.unstuck_allowed)

    def test_worker_runs_aligned_and_committed_door_walks(self):
        from worker import hotel_door_run
        self.assertTrue(hotel_door_run('normal',(580,200)))
        self.assertTrue(hotel_door_run('supply',(580,420)))
        self.assertTrue(hotel_door_run('cross',None))
        self.assertTrue(hotel_door_run('leaf_walk',None))
        self.assertFalse(hotel_door_run('normal',None))
        self.assertFalse(hotel_door_run('normal',(580,200),recover=True))
        self.assertFalse(hotel_door_run('search',(1000,200)))

    def test_aligned_run_pulses_are_longer_than_walk_taps(self):
        from actions import DEFAULTS, duration, hotel_door_walk_delay
        label='希尔伯特旅馆 · 走向普通战斗门'
        run=dict(DEFAULTS,hotel_run=True)
        self.assertAlmostEqual(hotel_door_walk_delay(.46,True,'walk',label,(580,200),run),1.60)
        self.assertAlmostEqual(hotel_door_walk_delay(.46,True,'walk',label,(580,340),run),1.30)
        self.assertAlmostEqual(hotel_door_walk_delay(.46,True,'walk',label,(580,340),DEFAULTS),.68)
        crossing=dict(DEFAULTS,hotel=True,hotel_route=True,hotel_cross=True)
        self.assertAlmostEqual(duration('walk',crossing,0),1.08)
        self.assertAlmostEqual(duration('walk',dict(crossing,hotel_run=True),0),1.50)

    def test_sprint_callback_releases_walk_and_shift_early(self):
        from actions import perform
        from vision import Seen
        calls=[]
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,hotel_run=True,
                 hotel_run_stop=lambda: calls.append(1) or True)
        with (patch('actions.w') as win,patch('actions.down',return_value=False),
              patch('actions.is_game',return_value=True),patch('actions.send') as send,
              patch('actions.time.sleep')):
            win.GetForegroundWindow.return_value=10
            win.GetClientRect.return_value=(0,0,1280,720)
            seen=Seen('希尔伯特旅馆 · 走向普通战斗门','walk',(1200,400))
            self.assertTrue(perform(10,'walk',seen,cfg,lambda:True,(720,1280)))
            self.assertTrue(calls)
            self.assertEqual([c.args[0] for c in send.call_args_list],
                             ['dodge','walk','walk','dodge'])

    def test_foreground_sprint_obeys_key_ownership_and_releases_original_binding(self):
        import actions
        from vision import Seen
        seen=Seen('希尔伯特旅馆 · 走向普通战斗门','walk',(580,200))
        def change_binding():
            actions.VIRTUAL['dodge']=77
            actions.SCANS['dodge']=50
            return True
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,hotel_run=True,
                 hotel_run_stop=change_binding)
        with (patch.dict(actions.VIRTUAL,{'dodge':16}),patch.dict(actions.SCANS,{'dodge':42}),
              patch('actions.w') as win,patch('actions.down',side_effect=lambda key:key==16) as down,
              patch('actions.is_game',return_value=True),patch('actions.send') as send,
              patch('actions.hotel_door_walk_delay',wraps=actions.hotel_door_walk_delay) as delay):
            win.GetForegroundWindow.return_value=10
            win.GetClientRect.return_value=(0,0,1280,720)
            self.assertFalse(actions.perform(10,'walk',seen,cfg,lambda:True,(720,1280)))
            send.assert_not_called()
            down.side_effect=None
            down.return_value=False
            self.assertTrue(actions.perform(10,'walk',seen,cfg,lambda:True,(720,1280)))
            delay.assert_called_once()
            self.assertEqual([(c.args,c.kwargs['binding']) for c in send.call_args_list
                              if c.args[0]=='dodge'],[(('dodge',False),(42,16)),(('dodge',True),(42,16))])

    def test_door_lobby_hud_skips_repeated_objective_ocr(self):
        from hotel import Hotel
        h=Hotel()
        h.stage='doors'
        h.session_seen=True
        h.last_frame=.95
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        v.words.return_value=[]
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)
        values={'progress':.92,'level':.75,'exit':.97,'doors':.5,'buy':.4,
                'start_goal':.2,'start':.2,'key':.2,'cards':.2,'result':.0,'trophies':.0}
        with (patch('hotel.room',return_value='lobby'),
              patch('hotel.room_objective') as objective,
              patch('hotel.score',side_effect=lambda g,k:values.get(k,.2)),
              patch('hotel.timed_battle',return_value=''),
              patch('hotel.floor_number',return_value=(5,12))):
            h.observe(img,None,v,cfg,1.)
        objective.assert_not_called()
        self.assertEqual(h.stage,'doors')

    def test_garbled_door_caption_with_strong_room_hud_still_navigates(self):
        from hotel import Hotel
        h=Hotel()
        h.session_seen=True
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        v.words.return_value=[]
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)
        values={'progress':.923,'level':.754,'exit':.971,'doors':.498,'buy':.395,
                'start_goal':.16,'start':.137,'key':.072,'cards':.239,'result':-.074,
                'trophies':-.028}
        with (patch('hotel.room_objective',return_value='lobby'),
              patch('hotel.score',side_effect=lambda g,k:values.get(k,.2)),
              patch('hotel.timed_battle',return_value=''),
              patch('hotel_route.floor_number',return_value=(5,12)),
              patch('hotel_route.doorway',return_value=None)):
            h.observe(img,None,v,cfg,1.)
        self.assertEqual(h.stage,'doors')

    def test_missing_hourglass_rotates_to_search_instead_of_waiting_forever(self):
        from hotel import Approach
        import cv2
        img=np.zeros((720,1280,3),np.uint8)
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        a=Approach()
        self.assertIn('等待沙漏进入画面',a.observe(img,g,0.).label)
        self.assertFalse(a.observe(img,g,.5).action)
        seen=a.observe(img,g,1.3)
        self.assertEqual(seen.action,'turn_right')
        self.assertIn('转动视角寻找沙漏',seen.label)
        a.record(seen.action,1.32)
        self.assertEqual(a.steps,0)
        self.assertEqual(a.missing_turns,1)
        self.assertIn('等待沙漏位置更新',a.observe(img,g,1.5).label)
        self.assertEqual(a.observe(img,g,2.8).action,'turn_right')
        self.assertEqual(a.missing_turns,2)

    def test_approach_search_stops_at_the_shared_hotel_reset_bound(self):
        from hotel import Approach, APPROACH_TURNS
        img=np.zeros((720,1280,3),np.uint8)
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        a=Approach()
        self.assertFalse(a.observe(img,g,0.).action)
        now=1.3
        for expected in range(1,APPROACH_TURNS+1):
            seen=a.observe(img,g,now)
            self.assertEqual(seen.action,'turn_right')
            a.record(seen.action,now)
            self.assertEqual(a.missing_turns,expected)
            now+=1.4
        seen=a.observe(img,g,now+1.2)
        self.assertFalse(seen.action)
        self.assertIn('等待沙漏进入画面',seen.label)

    def test_boss_fight_keeps_attacking_while_timer_flickers_but_hp_is_visible(self):
        from hotel import Hotel
        h=Hotel()
        h.session_seen=True
        h.kind='boss'
        h.verified_until=1.
        h.last_valid=1.
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        v.words.return_value=[]
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)
        battle=('战斗中',(),'')
        with (patch('hotel.timed_battle',return_value=''),
              patch('hotel.boss_health',return_value=80)):
            seen=h.observe(img,battle,v,cfg,2.)
        self.assertFalse(h.attack_blocked)
        self.assertEqual(seen.label,'希尔伯特旅馆 · 首领战斗 · 约 80%')
        with (patch('hotel.timed_battle',return_value='boss'),
              patch('hotel.boss_health',return_value=80)):
            seen=h.observe(img,battle,v,cfg,20.)
        self.assertFalse(h.attack_blocked)
        self.assertEqual(seen.label,'希尔伯特旅馆 · 首领战斗 · 约 80%')
        self.assertGreater(h.verified_until,20.)

    def test_native_reset_rebuilds_route_without_the_exhausted_target_memory(self):
        from hotel_route import Route, TargetMemory
        r=Route()
        r.floor,r.total=5,12
        r.confirmed_room=r.marker_room=(5,12)
        r.door_id=7
        r.markers={7:(('normal',500,200),())}
        r.target_memory=TargetMemory((5,12),'normal',500,200,door_id=7,reliable=2,recoveries=4)
        saved=r.renewed()
        self.assertIsNotNone(saved.target_memory)
        reset=r.renewed(reset=True)
        self.assertIsNone(reset.confirmed_room)
        self.assertIsNone(reset.target_memory)
        self.assertFalse(reset.markers or reset.door_id)

    def test_garbled_finish_caption_checks_the_ocr_y_coordinate(self):
        from hotel import finish_objective
        v=Mock()
        def words(img,x,*_):
            if x==23:return [('本局结算提示',55,204)]
            if x==19:return [('12/12',50,111)]
            return []
        v.words.side_effect=words
        self.assertTrue(finish_objective(v,object()))
        def wrong_row(img,x,*_):
            if x==23:return [('本局结算提示',55,100)]
            if x==19:return [('12/12',50,111)]
            return []
        v.words.side_effect=wrong_row
        self.assertFalse(finish_objective(v,object()))


class PostBattleReset(unittest.TestCase):
    def setUp(self):
        from hotel import Hotel
        self.h=Hotel()
        self.h.session_seen=True
        self.img=np.zeros((720,1280,3),np.uint8)
        self.v=Mock()
        self.v.words.return_value=[]
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)

    def observe(self,t,*,timed=''):
        from unittest.mock import patch
        with (patch('hotel.room_objective',return_value=self.stage),
              patch('hotel.timed_battle',return_value=timed),
              patch('hotel.score',return_value=.96),
              patch('hotel.floor_number',return_value=self.floor)):
            return self.h.observe(self.img,None,self.v,self.cfg,t)

    def test_cleared_room_fight_requests_native_reset_at_the_door_screen(self):
        from hotel_resume import PAUSE_LABEL
        self.stage='cards'; self.floor=None; self.h.kind='normal'
        self.h.route.confirmed_room=(3,12)
        self.observe(1.)
        self.assertTrue(self.h.battle_reset_pending)
        self.assertEqual(self.h.kind,'')
        # The door screen's own progress read names the current room; the
        # previous route memory may still point at the room before the fight.
        self.stage='doors'; self.floor=(3,12)
        seen=self.observe(2.)
        self.assertEqual((seen.label,seen.action),(PAUSE_LABEL,'menu'))
        self.assertEqual((self.h.recovery.floor,self.h.recovery.total_rooms),(3,12))
        self.assertTrue(self.h.recovery.unstuck_allowed and self.h.recovery.unstuck_permitted)
        self.assertEqual(self.h.recovery.last,('pause',3))
        self.assertIn('战后重新定位房门',self.h.recovery.pause_message)
        self.assertFalse(self.h.battle_reset_pending)
        self.h.recovery.interrupt()
        self.assertEqual(self.h.recovery.pause_message,PAUSE_LABEL)

    def test_card_screen_marks_the_fight_cleared_even_if_old_timer_still_scores(self):
        self.stage='cards'; self.floor=(4,12); self.h.kind='normal'
        self.h.route.confirmed_room=(3,12)   # stale room before the fight ended
        self.observe(1.,timed='normal')
        self.assertTrue(self.h.battle_reset_pending)
        self.assertEqual(self.h.kind,'')

    def test_door_screen_waits_for_a_readable_floor_before_resetting(self):
        from hotel_resume import PAUSE_LABEL
        self.stage='doors'; self.floor=None; self.h.kind='normal'
        self.observe(1.)
        self.assertTrue(self.h.battle_reset_pending)
        self.stage='doors'; self.floor=(5,12)
        seen=self.observe(2.)
        self.assertEqual((seen.label,seen.action),(PAUSE_LABEL,'menu'))
        self.assertEqual((self.h.recovery.floor,self.h.recovery.total_rooms),(5,12))
        self.assertFalse(self.h.battle_reset_pending)

    def test_boss_fight_and_result_screen_do_not_request_post_battle_reset(self):
        self.stage='cards'; self.floor=(12,12); self.h.kind='boss'
        self.h.route.confirmed_room=(12,12)
        self.observe(1.)
        self.assertFalse(self.h.battle_reset_pending)
        self.h.battle_reset_pending=True
        self.stage='result'; self.floor=(12,12); self.h.kind=''
        self.observe(2.)
        self.assertFalse(self.h.battle_reset_pending)


if __name__ == '__main__':
    unittest.main()
