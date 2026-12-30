"""Offline background path recovery and one-shot lodging debit checks."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from hotel import Hotel
from hotel_chest import DROP_PAIRS, optional_reward


class OptionalHint(unittest.TestCase):
    def test_blurred_hint_needs_exact_second_read_in_the_optional_row(self):
        reader=Mock()
        blur=[('（可选）消托描力换取奖励',136,222)]
        for row,expected in (([('（可选）消耗精力换取奖励',136,222)],True),
                             ([('（可选）消托描力换取奖励',136,222)],False),
                             ([('购买精力换取奖励',136,222)],False),([],False)):
            reader.words.side_effect=[blur,row]
            self.assertEqual(optional_reward(reader,None),expected)
        reader.words.reset_mock()
        reader.words.side_effect=[[('精力不足',136,222)]]
        self.assertFalse(optional_reward(reader,None))
        reader.words.assert_called_once()


class ChestPathRetry(unittest.TestCase):
    def setUp(self):
        self.hotel=Hotel()
        self.chest=self.hotel.chest
        self.pair=next(iter(DROP_PAIRS))
        self.chest.new_stay(self.pair)
        self.chest.spent=60
        self.chest.done.add('5/12')
        self.cfg=dict(background=True,hotel=True,hotel_start=True,hotel_route=True,
                      hotel_claim=True,hotel_budget=120,hotel_drops=self.pair)
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()
        self.reader.words.return_value=[('12/12',61,110)]
        for name,result in [('hotel_chest.optional_reward',True),('hotel_chest.chest_prompt',False),
                            ('hotel_chest.marker',(420,180)),('vision.locate',None)]:
            p=patch(name,return_value=result)
            setattr(self,name.split('.')[-1],p.start())
            self.addCleanup(p.stop)

    def frame(self,now,stage='finish'):
        return self.chest.observe(self.reader,self.img,self.img[:,:,0],stage,self.cfg,now)

    def move(self,now,expected):
        self.assertFalse(self.frame(now).action)
        self.assertEqual(self.frame(now+.3).action,expected)
        self.chest.record(now+.3)

    def paused(self,decision):
        self.assertFalse(decision.action)
        self.assertTrue(self.chest.halt)
        self.assertEqual(self.chest.retry_kind,'chest_path')
        self.assertIsNone(self.chest.last)
        self.assertIsNone(self.chest.pending)
        self.assertEqual(self.chest.payment(decision),0)

    def test_missing_chest_does_not_scan_a_static_room_until_timeout(self):
        self.marker.return_value=None
        self.reader.words.return_value=[('6/12',61,110)]
        self.img[:]=np.random.default_rng(7).integers(30,170,self.img.shape,dtype=np.uint8)
        for i in range(2):
            self.assertFalse(self.frame(i,'doors').action)
            self.assertEqual(self.frame(i+.3,'doors').action,'turn_right')
            self.chest.record(i+.3)
        for now in (2.,2.4,3.,3.8):
            held=self.frame(now,'doors')
            self.assertFalse(held.action or self.chest.pending or self.chest.halt)
            self.assertIn('停止转向',held.label)
        self.assertEqual((self.chest.turns,self.chest.spent,self.chest.done),(2,60,{'5/12'}))
        self.marker.return_value=(582,201)
        self.assertFalse(self.frame(4.,'doors').action)
        self.assertEqual(self.frame(4.3,'doors').action,'near')

    def test_frozen_chest_caption_in_foreground_stops_alignment(self):
        self.cfg['background']=False
        self.move(0.,'turn_left')
        self.move(1.,'turn_left')
        self.paused(self.frame(2.))

    def test_chest_scans_only_measure_sent_turns_with_lighting_changes(self):
        self.marker.return_value=None
        self.reader.words.return_value=[('6/12',61,110)]
        wall=np.random.default_rng(7).integers(30,170,self.img.shape,dtype=np.uint8)
        self.img[:]=wall
        self.assertFalse(self.frame(0.,'doors').action)
        for i in range(1,5):
            self.img[:]=wall+8*(i%2)
            self.assertEqual(self.frame(i,'doors').action,'turn_right')
        self.assertEqual(self.chest.turns,0)
        for i in range(5,10):
            self.img[:]=np.roll(wall,-88*i,axis=1)
            self.assertEqual(self.frame(i,'doors').action,'turn_right')
            self.chest.record(i)
            self.img[:]=np.roll(wall,-88*(i+1),axis=1)
            self.assertFalse(self.frame(i+.4,'doors').action)

    def test_slow_room_samples_keep_only_scan_evidence_not_pending_input(self):
        self.marker.return_value=None
        self.reader.words.return_value=[('6/12',61,110)]
        self.img[:]=np.random.default_rng(7).integers(30,170,self.img.shape,dtype=np.uint8)
        self.hotel.route.background=True
        def see(t):
            return self.hotel.observe(self.img,False,self.reader,self.cfg,t)
        with patch('hotel.room',return_value='doors'),patch('hotel.door_objective',return_value=False):
            for i in (0.,3.):
                self.assertFalse(see(i).action)
                self.assertFalse(see(i+1.35).action)
                seen=see(i+1.65)
                self.assertEqual(seen.action,'turn_right')
                self.hotel.record(seen,i+1.65)
            held=see(6.)
            self.assertIn('停止转向',held.label)
            self.assertFalse(held.action or self.chest.pending or self.hotel.recovery.phase)
            # A genuine gap or interruption discards even suppressive evidence.
            self.assertFalse(see(8.2).action)
            self.assertEqual(see(8.5).action,'turn_right')
            self.hotel.interrupt()
            self.assertIsNone(self.chest.scan_watch)

    def test_chest_scan_stops_on_a_return_but_keeps_polling_for_the_prompt(self):
        from tests.test_hotel_sweep33 import texture
        self.marker.return_value=None
        self.reader.words.return_value=[('6/12',61,110)]
        wall=texture(40)
        for i in range(8):
            self.img[:]=np.roll(wall,-160*i,axis=1)[:,:,None]
            self.assertFalse(self.frame(i,'doors').action)
            self.assertEqual(self.frame(i+.3,'doors').action,'turn_right')
            self.chest.record(i+.3)
            # A delayed copy of the outgoing image is not a failed turn.
            self.assertFalse(self.frame(i+.62,'doors').action)
        self.img[:]=wall[:,:,None]
        self.assertIn('停止转向',self.frame(8.,'doors').label)
        self.assertFalse(self.frame(8.3,'doors').action)
        self.chest_prompt.return_value=True
        self.assertFalse(self.frame(9.,'doors').action)
        self.assertEqual(self.frame(9.3,'doors').action,'F')
        self.assertEqual(self.chest.spent,60)

    def test_stalled_scan_retries_navigation_without_paying_or_saving(self):
        self.marker.return_value=None
        self.reader.words.return_value=[('6/12',61,110)]
        self.img[:]=np.random.default_rng(7).integers(30,170,self.img.shape,dtype=np.uint8)
        for i in range(2):
            self.assertFalse(self.frame(i,'doors').action)
            self.assertEqual(self.frame(i+.3,'doors').action,'turn_right')
            self.chest.record(i+.3)
        self.assertIn('停止转向',self.frame(2.,'doors').label)
        self.paused(self.frame(18.,'doors'))
        self.assertTrue(self.chest.resume_path())
        self.assertFalse(self.frame(19.,'doors').action)
        self.assertEqual(self.frame(19.3,'doors').action,'turn_right')
        self.assertEqual((self.chest.spent,self.chest.done),(60,{'5/12'}))

    def test_timeout_restarts_from_fresh_frames_preserving_stay_and_previous_debit(self):
        self.move(1,'left')
        stopped=self.frame(72)
        self.paused(stopped)
        self.hotel.stage='chest'
        self.hotel.reward_page=True
        self.hotel.bill=(object(),60)
        self.assertFalse(self.hotel.retry_reason(stopped,72))
        self.hotel.bill=None
        self.assertEqual(self.hotel.retry_reason(stopped,72),'chest_path')
        self.hotel.resume_stage('chest_path',200)
        self.assertFalse(self.chest.halt or self.chest.retry_kind)
        self.assertEqual((self.chest.floor,self.chest.pair,self.chest.spent,self.chest.done),
                         ('12/12',self.pair,60,{'5/12'}))
        self.assertFalse(self.chest.resume_path())
        self.assertIsNone(self.chest.last_marker)
        self.move(220,'left')
        self.assertEqual(self.chest.steps,1)
        self.paused(self.frame(291))

    def test_final_scan_restarts_without_stale_sidestep_or_click(self):
        self.marker.return_value=None
        for i,move in enumerate(['turn_right']*2+['back']*14+['left']*10+['right']*16):
            self.move(i,move)
        self.paused(self.frame(43))
        self.assertTrue(self.chest.resume_path())
        self.assertEqual((self.chest.widen_steps,self.chest.scans),(0,0))
        self.move(100,'turn_right')

    def test_repeated_strafe_and_bypass_stall_is_retryable(self):
        for i,move in enumerate((['left']*3+['near'])*5+['left']*3):
            self.move(i,move)
        self.paused(self.frame(23))
        self.assertTrue(self.chest.resume_path())
        self.assertEqual((self.chest.still_strafes,self.chest.bypasses),(0,0))
        self.move(24,'left')

    def test_mid_stay_retry_discards_old_open_confirmation_and_rechecks_budget(self):
        self.reader.words.return_value=[('7/12',61,110)]
        self.chest_prompt.return_value=True
        self.assertFalse(self.frame(1,'doors').action)
        self.paused(self.frame(72,'doors'))
        self.assertTrue(self.chest.resume_path())
        self.assertFalse(self.frame(100,'doors').action)
        self.assertEqual(self.frame(100.3,'doors').action,'F')
        self.chest.record(100.3)
        self.cfg['hotel_double']=True
        with patch('hotel_chest.panel',return_value=True),patch('hotel_chest.price_page',return_value=200):
            self.assertFalse(self.frame(101,'').action)
            self.assertEqual(self.chest.payment(self.frame(101.3,'')),60)

    def test_reset_or_late_room_debit_invalidates_retry(self):
        self.move(0,'left')
        self.paused(self.frame(71))
        self.chest.done.add('12/12')
        self.assertFalse(self.chest.resume_path())
        self.chest.reset_room()
        self.assertFalse(self.chest.retry_kind or self.chest.resume_path())
        self.assertIsNone(self.chest.floor)
        self.assertEqual(self.chest.done,{'5/12','12/12'})

    def test_protected_reward_page_or_drop_mismatch_cancels_old_retry(self):
        self.move(1,'left')
        self.paused(self.frame(72))
        self.cfg['hotel_drops']='other'
        self.frame(73)
        self.assertTrue(self.chest.halt)
        self.assertFalse(self.chest.retry_kind or self.chest.resume_path())
        with patch('hotel_chest.panel',return_value=True):
            self.frame(74,'')
        self.assertTrue(self.chest.halt)
        self.assertFalse(self.chest.retry_kind or self.chest.resume_path())

    def test_open_timeout_and_payment_proposal_are_never_path_retries(self):
        self.chest_prompt.return_value=True
        self.move(1,'F')
        with patch('hotel_chest.panel',return_value=True),patch('hotel_chest.price_page',return_value=120):
            self.frame(2,'')
            seen=self.frame(2.3,'')
        self.assertEqual(self.chest.payment(seen),60)
        self.assertFalse(self.chest.resume_path())
        self.assertEqual(self.chest.payment(seen),60)
        self.frame(13,'')
        self.assertTrue(self.chest.halt)
        self.assertFalse(self.chest.resume_path() or self.chest.retry_kind)
        self.assertEqual(self.chest.spent,60)

    def test_payment_timeout_keeps_charge_and_done_room(self):
        self.chest_prompt.return_value=True
        self.move(1,'F')
        with patch('hotel_chest.panel',return_value=True),patch('hotel_chest.price_page',return_value=120):
            self.frame(2,'')
            self.assertEqual(self.chest.payment(self.frame(2.3,'')),60)
        self.chest.record(2.3)
        self.frame(18,'')
        self.assertTrue(self.chest.halt)
        self.assertFalse(self.chest.resume_path() or self.chest.retry_kind)
        self.assertEqual((self.chest.spent,self.chest.done),(120,{'5/12','12/12'}))
