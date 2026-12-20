import unittest
from unittest.mock import patch,Mock
import numpy as np
from hotel import Hotel
from hotel_resume import DoorRecovery, pause_choice, renew
from actions import DEFAULTS


class RecoveryTests(unittest.TestCase):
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

    def test_two_verified_frames_and_preserved_budget(self):
        h=Hotel()
        h.chest.spent=60
        with patch('hotel.room',return_value='doors'),patch('hotel.score',return_value=.96), \
                patch('hotel_route.floor_number',return_value=2),patch('hotel_route.doorway',return_value=None):
            for i in range(21):
                s=h.observe(self.img,None,self.v,self.cfg,i/2)
                self.assertNotEqual(s.action,'menu')
            s=h.observe(self.img,None,self.v,self.cfg,10.4)
            self.assertEqual(s.action,'menu')
            h.record(s,10.5)
        self.assertFalse(h.observe(self.img,None,self.v,self.cfg,11.1).action)
        s=h.observe(self.img,None,self.v,self.cfg,11.4)
        self.assertEqual((s.action,s.point),('click',(254,1194)))
        self.assertTrue(h.recovery.still_valid(self.v,self.img))
        self.options[1]=('退出战斗',127,597)
        self.assertFalse(h.recovery.still_valid(self.v,self.img))
        h.record(s,11.5)
        self.options[:]=[('终止并结算',802,650),('续订客房',1120,651)]
        with patch('hotel_resume.level_info',return_value=self.context):
            self.assertFalse(h.observe(self.img,None,self.v,self.cfg,13.).action)
            s=h.observe(self.img,None,self.v,self.cfg,13.3)
            self.assertEqual(s.point,(2240,1302))
            self.assertTrue(h.recovery.still_valid(self.v,self.img))
            h.record(s,13.4)
        with patch('hotel.room',return_value='doors'),patch('hotel_resume.floor_number',return_value=2):
            for t in (15.,15.3):self.assertFalse(h.observe(self.img,None,self.v,self.cfg,t).action)
        self.assertFalse(h.recovery.phase)
        self.assertEqual(h.chest.spent,60)
        h.recovery.watch(2,True,16)
        self.assertFalse(h.recovery.watch(2,True,27).action)
        self.assertTrue(h.recovery.halted)

    def test_resumed_fight_restarts_at_hourglass(self):
        h=Hotel()
        r=h.recovery
        r.floor=2
        r.phase='renew'
        r.deadline=60
        self.options[:]=[('开启战斗',80,204)]
        with patch('hotel.room',return_value='lobby'),patch('hotel_resume.floor_number',return_value=2), \
                patch('hotel.find_glass',return_value=(570,344,112)):
            for now in (33,33.3):
                self.assertFalse(h.observe(self.img,None,self.v,self.cfg,now).action)
            self.assertFalse(r.phase)
            self.assertFalse(h.observe(self.img,None,self.v,self.cfg,34).action)
            self.assertEqual(h.observe(self.img,None,self.v,self.cfg,34.3).action,'near')
            with patch('hotel.score',side_effect=lambda g,k: .95 if k in ('start','key') else 0):
                self.assertFalse(h.observe(self.img,None,self.v,self.cfg,34.6).action)
                self.assertEqual(h.observe(self.img,None,self.v,self.cfg,34.9).action,'F')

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

    def test_never_settle_or_restart(self):
        self.assertIsNone(pause_choice(self.v,self.img,1))
        self.options.append(('保留进度',128,598))
        self.assertIsNone(pause_choice(self.v,self.img,2))
        self.options[:]=[('终止并结算',968,650),('登记入住',1120,651)]
        with patch('hotel_resume.level_info',return_value=self.context):
            self.assertIsNone(renew(self.v,self.img,self.context))
            self.options[1]=('续订客房',1120,651)
            self.assertIsNone(renew(self.v,self.img,('辉煌岁月层级',3)))
            self.assertEqual(renew(self.v,self.img,self.context),(1120,651))

    def test_pause_menu_without_recovery_and_active_combat_do_not_save(self):
        h=Hotel()
        with patch('hotel.room',return_value=''),patch.object(h.entry,'observe',return_value=None):
            for t in (0,1,2):
                self.assertFalse(h.observe(self.img,None,self.v,self.cfg,t).action)
        h.recovery.phase='pause'
        self.assertFalse(h.observe(self.img,('战斗中',(),''),self.v,self.cfg,3).action)
        self.assertTrue(h.recovery.halted)
