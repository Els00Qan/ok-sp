import unittest
from unittest.mock import patch,Mock
import numpy as np
from hotel import Hotel
from hotel_resume import DoorRecovery, pause_choice
from actions import DEFAULTS


class RecoveryTests(unittest.TestCase):
    def test_bright_wall_needs_fraction_exit_and_exact_door_objective(self):
        from hotel import room_objective
        rows={20:[('9/12',56,111),('辉煌罗月层级难度Ⅳ',104,171)],33:[('选择一扇门进入下一房间',128,203)]}
        self.v.words.side_effect=lambda img,x,*args:rows.get(x,[])
        scores={'progress':.846,'exit':.808,'doors':.792,'level':.579}
        with patch('hotel.score',side_effect=lambda g,k:scores.get(k,0)),patch('hotel.timed_battle',return_value=''):
            self.assertEqual(room_objective(None,self.v,self.img),'doors')
            rows[33]=[]
            self.assertEqual(room_objective(None,self.v,self.img),'')

    def test_embers_low_progress_door_hud_uses_ocr_instead_of_timed_battle(self):
        from hotel import room_objective
        rows={20:[('6/12',55,111),('640',85,151),('辉煌岁月层级难度IV',103,171),
                  ('选择一扇门进入下一房间',128,204)],
              33:[('选择一扇门进入下一房间',128,204)]}
        self.v.words.side_effect=lambda img,x,*args:rows.get(x,[])
        scores={'progress':.69,'level':.75,'exit':.80,'doors':.56}
        with patch('hotel.score',side_effect=lambda g,k:scores.get(k,0)),patch('hotel.timed_battle',return_value=''):
            # Frame measured from the 23:29 recording: progress template .69
            # hides the door objective, leaving Hotel on "等待限时战斗".
            self.assertEqual(room_objective(None,self.v,self.img),'doors')
            rows[33]=[]
            self.assertEqual(room_objective(None,self.v,self.img),'')
            rows[33]=[('选择一扇门进入下一房间',128,204)]
            rows[20][0]=('12/8',55,111)
            self.assertEqual(room_objective(None,self.v,self.img),'')
            rows[20][0]=('6/12',55,111)
            scores['exit']=.50
            self.v.words.reset_mock()
            self.assertEqual(room_objective(None,self.v,self.img),'')
            self.v.words.assert_not_called()
            scores['exit']=.80
            rows[20]=rows[20][:2]
            self.assertEqual(room_objective(None,self.v,self.img),'')
        with patch('hotel.score',side_effect=lambda g,k:scores.get(k,0)),patch('hotel.timed_battle',return_value='normal'):
            rows[20]=[('6/12',55,111),('640',85,151),('辉煌岁月层级难度IV',103,171),
                      ('选择一扇门进入下一房间',128,204)]
            self.assertEqual(room_objective(None,self.v,self.img),'')


    def test_room_iii_requires_three_separate_stems_to_correct_ocr(self):
        from hotel_resume import room_context
        self.v.words.side_effect=None
        self.v.words.return_value=[('辉煌岁月层级难度II',110,171)]
        self.img[166:176,[160,165]]=220
        self.assertEqual(room_context(self.v,self.img)[1],2)
        self.img[166:176,169]=220
        self.assertEqual(room_context(self.v,self.img)[1],3)
        self.img[166:176,161:169]=220
        self.assertEqual(room_context(self.v,self.img)[1],2)

    def test_1080p_room_iii_after_renew_even_when_ocr_reads_quotes(self):
        from hotel_resume import room_context
        self.v.words.side_effect=None
        for suffix in ('"','川'):
            self.v.words.return_value=[('辉煌岁月层级难度'+suffix,111,172)]
            self.img[166:176,[163,167,168,172,173]]=218
            self.assertEqual(room_context(self.v,self.img),('辉煌岁月层级',3))
            self.img[166:176,172:174]=0
            self.assertIsNone(room_context(self.v,self.img))
        self.img[166:176,172:174]=218
        self.v.words.return_value=[('辉煌岁月层级难度IV',111,172)]
        self.assertEqual(room_context(self.v,self.img),('辉煌岁月层级',4))
        self.v.words.return_value.append(('辉煌岁月层级难度II',111,172))
        self.assertIsNone(room_context(self.v,self.img))

    def test_1080p_pause_iii_requires_three_stems_and_matching_room(self):
        ctx=('辉煌岁月层级',3)
        self.v.words.side_effect=lambda a,x,*args: (self.pause if x==18 else
            [('辉煌岁月层级难度II',111,222)] if x==27 else self.options)
        self.img[218:228,[169,170,174,175,179]]=210
        self.assertEqual(pause_choice(self.v,self.img,2,ctx),(ctx,(127,597)))
        self.assertIsNone(pause_choice(self.v,self.img,2,('辉煌岁月层级',2)))
        self.img[218:228,179]=0
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx))

    def setUp(self):
        self.v=Mock()
        self.context=('辉煌岁月层级',4)
        self.pause=[('暂停中',117,63),('进度',55,125),('2/12',61,148),('辉煌岁月层级难度IV',109,222)]
        self.options=[('继续',112,538),('保留进度',127,597),('退出战斗',127,656)]
        self.v.words.side_effect=lambda img,x,*_: {18:self.pause,27:[self.pause[-1]]}.get(x,self.options)
        self.img=np.zeros((720,1280,3),np.uint8)
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)

    def test_read_difficulty_separately_from_progress(self):
        self.v.words.side_effect=lambda img,x,*_: {18:self.pause[:-1]+[('辉煌岁月层级难度V',109,222)],
                                                   27:[self.pause[-1]]}.get(x,self.options)
        self.assertEqual(pause_choice(self.v,self.img,2)[0],self.context)

    def test_three_strokes_on_1440p_pause_menu(self):
        def read(img,x,y,right,bottom,threshold,scale):
            if x==18:return self.pause[:-1]
            if x==27:
                numeral={2:'III',2.5:'"',3:'IIIII',3.5:'IIII'}[scale]
                return [('辉煌岁月层级难度'+numeral,115,222)]
            return self.options
        self.v.words.side_effect=read
        ctx=('辉煌岁月层级',3)
        self.img[218:228,[167,172,176]]=210
        self.assertEqual(pause_choice(self.v,self.img,2,ctx),(ctx,(127,597)))
        self.assertIsNone(pause_choice(self.v,self.img,2,self.context))

    def test_extra_ocr_stroke_cannot_authorize_wrong_room_or_pause_rank(self):
        from hotel_resume import room_context
        ctx=('辉煌岁月层级',3)
        self.pause[-1]=(ctx[0]+'难度III',109,222)
        self.img[166:176,[160,165]]=220
        self.img[218:228,[167,172]]=220
        rows={18:self.pause,24:self.pause[-1:],27:self.pause[-1:],22:self.options}
        self.v.words.side_effect=lambda img,x,*args:rows[x]
        self.assertIsNone(room_context(self.v,self.img))
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx))
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx,require_rank=True))
        rows[27]=[(ctx[0]+'难度',109,222)]
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx))
        self.img[166:176,169]=self.img[218:228,176]=220
        self.assertEqual(room_context(self.v,self.img),ctx)
        self.assertEqual(pause_choice(self.v,self.img,2,ctx),(ctx,(127,597)))
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx,require_rank=True))

    def test_1440p_extra_strokes_need_matching_header_and_registered_room(self):
        ctx=('辉煌岁月层级',3)
        self.pause[-1]=('辉煌岁月层级难度III',109,222)
        def read(img,x,y,right,bottom,threshold,scale):
            if x==18:return self.pause
            if x==27:
                numeral={2:'"',2.5:'IIII',3:'IIIII',3.5:'IIII'}[scale]
                return [('辉煌岁月层级难度'+numeral,115,222)]
            return self.options
        self.v.words.side_effect=read
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx))
        self.img[218:228,[167,171,172,176]]=210
        self.assertEqual(pause_choice(self.v,self.img,2,ctx),(ctx,(127,597)))
        self.assertIsNone(pause_choice(self.v,self.img,3,ctx))
        self.assertIsNone(pause_choice(self.v,self.img,2,self.context))
        self.assertIsNone(pause_choice(self.v,self.img,2))
        normal=self.pause.copy()
        self.pause[-1]=('辉煌岁月层级难度"I',109,222)
        self.v.words.side_effect=lambda *a: normal if a[1]==18 and a[-1]==1.5 else read(*a)
        self.assertEqual(pause_choice(self.v,self.img,2,ctx),(ctx,(127,597)))
        self.v.words.side_effect=read
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx))
        self.pause[-1]=('辉煌岁月层级难度IV',109,222)
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx))

    def test_pause_rank_ii_only_corrected_with_three_stems(self):
        self.pause[-1]=('辉煌岁月层级难度II',110,222)
        self.img[218:228,[167,171,172]]=210
        ctx=('辉煌岁月层级',3)
        self.assertIsNone(pause_choice(self.v,self.img,2,ctx))
        self.img[218:228,176]=210
        self.assertEqual(pause_choice(self.v,self.img,2,ctx),(ctx,(127,597)))
        self.assertIsNone(pause_choice(self.v,self.img,2,('辉煌岁月层级',2)))

    def test_missing_continue_must_read_exact_local_caption(self):
        rows={18:self.pause,27:self.pause[-1:],22:self.options[1:],81:[('维续',111,537)]}
        self.v.words.side_effect=lambda img,x,*_:rows.get(x,[])
        self.assertIsNone(pause_choice(self.v,self.img,2))
        rows[81]=[('继续',111,537)]
        self.assertEqual(pause_choice(self.v,self.img,2),(self.context,(127,597)))
        rows[22]=self.options[1:2]
        self.assertIsNone(pause_choice(self.v,self.img,2))

    def test_flickering_fraction_keeps_deadline_not_permission_to_escape(self):
        r=DoorRecovery()
        for t in range(30):
            self.assertIsNone(r.watch(3,True,t,approaching=True,allow_unstuck=True))
            self.assertIsNone(r.watch(None,True,t+.4,allow_unstuck=True))
        self.assertFalse(r.watch(3,True,30,allow_unstuck=True).action)
        self.assertIsNone(r.watch(None,True,30.3,allow_unstuck=True))
        self.assertFalse(r.watch(3,True,30.6,allow_unstuck=True).action)
        self.assertEqual(r.watch(3,True,31,allow_unstuck=True).action,'menu')
        self.assertIsNone(r.watch(None,True,33,allow_unstuck=True))
        self.assertIsNone(r.watch(3,True,33.5,allow_unstuck=True))

    def test_foreground_crossing_gets_a_longer_bounded_budget(self):
        r=DoorRecovery()
        self.assertIsNone(r.watch(7,True,0,approaching=True,foreground=True,allow_unstuck=True))
        for t in (10.,20.,29.):
            self.assertIsNone(r.watch(7,True,t,foreground=True,allow_unstuck=True))
        # Thirty seconds is the first foreground deadline. Recent forward or
        # heading progress extends it to sixty seconds, not indefinitely.
        self.assertIsNone(r.watch(7,True,30.1,progress=True,foreground=True,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,45.,progress=True,foreground=True,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,59.9,foreground=True,allow_unstuck=True))
        self.assertIn('过门超时',r.watch(7,True,60.2,foreground=True,allow_unstuck=True).label)
        self.assertEqual(r.watch(7,True,60.7,foreground=True,allow_unstuck=True).action,'menu')

    def test_background_crossing_gets_the_same_bounded_budget(self):
        r=DoorRecovery()
        self.assertIsNone(r.watch(7,True,0,approaching=True,foreground=False,allow_unstuck=True))
        for t in (10.,20.,29.):
            self.assertIsNone(r.watch(7,True,t,foreground=False,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,30.1,progress=True,foreground=False,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,45.,progress=True,foreground=False,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,59.9,foreground=False,allow_unstuck=True))
        self.assertIn('过门超时',r.watch(7,True,60.2,foreground=False,allow_unstuck=True).label)
        self.assertEqual(r.watch(7,True,60.7,foreground=False,allow_unstuck=True).action,'menu')




    def test_pause_missing_fraction_retries_only_when_not_contradicted(self):
        self.v.words.side_effect=lambda img,x,*_: {18:self.pause[:2],29:self.pause[2:3],
                                                  27:self.pause[-1:]}.get(x,self.options)
        self.assertEqual(pause_choice(self.v,self.img,2)[0],self.context)
        self.assertIsNone(pause_choice(self.v,self.img,3))

    def test_distinguish_recovery_phase_timeouts(self):
        for phase,reason in [('pause','暂停页'),('unstuck','原房间'),('','恢复页面')]:
            r=DoorRecovery()
            r.phase=phase
            r.floor=7
            seen=r.observe(self.v,None,None,'',11)
            self.assertFalse(seen.action)
            self.assertTrue(r.halted)
            self.assertIn(reason,seen.label)
            self.assertIn('第 7 间',seen.label)

    def test_pause_thin_rank_and_missing_continue_retry_without_guessing(self):
        tier='窃语与秘辛层级'
        self.pause[2]=('7/12',60,148)
        self.pause[-1]=(tier+'难度',110,222)
        def read(img,x,y,right,bottom,threshold,scale):
            if x==18:return self.pause
            if x==27:return [(tier+'难度'+('I' if scale==3.5 else ''),116,222)]
            return self.options[1:] if scale==2 else self.options
        self.v.words.side_effect=read
        self.assertEqual(pause_choice(self.v,self.img,7),((tier,1),(127,597)))
        self.assertIsNone(pause_choice(self.v,self.img,6))
        self.v.words.side_effect=lambda img,x,*_: {18:self.pause,27:self.pause[-1:]}.get(x,self.options)
        self.assertIsNone(pause_choice(self.v,self.img,7))

    def test_slow_frames_do_not_renew_door_deadline_or_keep_pending_escape(self):
        h=Hotel()
        r=h.recovery
        r.watch(9,True,1,approaching=True,allow_unstuck=True)
        self.assertFalse(r.watch(9,True,31,allow_unstuck=True).action)
        h.interrupt(slow_frame=True)
        self.assertEqual(r.since,1)
        self.assertFalse(r.watch(9,True,33,allow_unstuck=True).action)
        self.assertEqual(r.watch(9,True,33.5,allow_unstuck=True).action,'menu')
        h.interrupt()
        self.assertIsNone(r.since)


    def test_approach_has_own_deadline_but_reacquiring_cannot_extend_it(self):
        r=DoorRecovery()
        self.assertIsNone(r.watch(7,True,0,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,9,approaching=True,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,11,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,18,approaching=True,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,19,allow_unstuck=True))
        self.assertIsNone(r.watch(7,True,38.9,approaching=True,allow_unstuck=True))
        self.assertFalse(r.watch(7,True,39,allow_unstuck=True).action)
        self.assertEqual(r.watch(7,True,39.4,approaching=True,allow_unstuck=True).action,'menu')
        self.assertIsNone(r.watch(None,True,39.5,approaching=True,allow_unstuck=True))
        self.assertFalse(r.watch(7,True,40,approaching=True,allow_unstuck=True).action)
        self.assertEqual(r.watch(7,True,40.3,approaching=True,allow_unstuck=True).action,'menu')
        self.assertIsNone(r.watch(8,True,51,approaching=True,allow_unstuck=True))

    def test_recent_approach_earns_a_bounded_extension_and_resets_on_next_floor(self):
        r=DoorRecovery()
        self.assertIsNone(r.watch(4,True,0,approaching=True,allow_unstuck=True))
        self.assertIsNone(r.watch(4,True,16,approaching=True,progress=True,allow_unstuck=True))
        for t in (20,26,30.1):
            self.assertIsNone(r.watch(4,True,t,approaching=True,progress=t>20,allow_unstuck=True))
        self.assertTrue(r.extended)
        self.assertIn('过门超时',r.watch(4,True,60,progress=True,allow_unstuck=True).label)
        self.assertEqual(r.watch(4,True,60.4,progress=True,allow_unstuck=True).action,'menu')
        self.assertIsNone(r.watch(5,True,65,allow_unstuck=True))
        self.assertFalse(r.extended)
        self.assertIn('找门超时',r.watch(5,True,75,progress=True,allow_unstuck=True).label)

    def test_brief_objective_flicker_during_crossing_does_not_restart_timer(self):
        r=DoorRecovery()
        r.watch(6,True,0,approaching=True,allow_unstuck=True)
        r.watch(6,True,29.8,allow_unstuck=True)
        self.assertIsNone(r.watch(6,False,30,allow_unstuck=True))
        self.assertIn('过门超时',r.watch(6,True,30.4,allow_unstuck=True).label)
        self.assertIsNone(r.watch(6,False,30.6,allow_unstuck=True))
        self.assertFalse(r.watch(6,True,30.9,allow_unstuck=True).action)
        self.assertEqual(r.watch(6,True,31.3,allow_unstuck=True).action,'menu')

    def test_stale_progress_and_late_detections_do_not_cancel_recovery(self):
        r=DoorRecovery()
        r.watch(4,True,0,approaching=True,allow_unstuck=True)
        r.watch(4,True,14,progress=True,allow_unstuck=True)
        self.assertIn('过门超时',r.watch(4,True,30,allow_unstuck=True).label)
        self.assertEqual(r.watch(4,True,30.3,progress=True,allow_unstuck=True).action,'menu')







    def test_recovery_restore_uses_last_idle_location_and_respects_user(self):
        import actions
        old,goal=(121,512),(254,1192)
        with patch('actions.w') as w,patch('actions.win32api.SetCursorPos') as move, \
                patch('actions.down',return_value=False),patch('actions.time.sleep'):
            w.ClientToScreen.return_value=goal
            for taken in (False,True):
                move.reset_mock()
                w.GetCursorPos.side_effect=[old,old,old,goal,(999,777) if taken else goal,old]
                attempt=actions.InputAttempt()
                self.assertTrue(actions.cursor_message(10,*goal,0,lambda:True,lambda:True,
                                                       lambda:True,True,attempt))
                self.assertEqual(attempt.cursor_restored,not taken)
                self.assertEqual([c.args[0] for c in move.call_args_list],[goal] if taken else [goal,old])

    def test_cancel_on_marker_or_floor_change(self):
        r=DoorRecovery()
        for now in (0,5,10):r.watch(2,True,now)
        self.assertIsNone(r.watch(2,False,11))
        self.assertIsNone(r.watch(2,True,12))
        self.assertIsNone(r.watch(3,True,24))
        r.interrupt()
        self.assertIsNone(r.watch(3,True,37))


    def test_confirmed_pause_allows_cursor_wait_but_still_times_out(self):
        r=DoorRecovery()
        r.floor=2
        r.last=('pause',2)
        r.record(1.)
        r.unstuck_allowed=r.unstuck_permitted=True
        self.v.words.side_effect=lambda img,x,*_:({
            18:self.pause,27:[self.pause[-1]],
            1107:[('脱离卡死',1202,660)]}.get(x,self.options))
        self.assertFalse(r.observe(self.v,self.img,None,'',2.).action)
        self.assertEqual(r.observe(self.v,self.img,None,'',13.).action,'click')
        self.assertIn('未能确认暂停页',r.observe(self.v,self.img,None,'',21.).label)
        self.assertTrue(r.halted)

    def test_pause_menu_without_recovery_and_active_combat_do_not_save(self):
        h=Hotel()
        with patch('hotel.room',return_value=''),patch.object(h.entry,'observe',return_value=None):
            for t in (0,1,2):
                self.assertFalse(h.observe(self.img,None,self.v,self.cfg,t).action)
        h.recovery.phase='pause'
        self.assertFalse(h.observe(self.img,('战斗中',(),''),self.v,self.cfg,3).action)
        self.assertTrue(h.recovery.halted)
