"""Distant exit cues can guide steering, never interaction or a chest claim."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import hotel


class DistantExit(TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.img[279:327,639:662]=[222,160,134]
        self.img[248,648:655]=self.img[257,648:655]=self.img[248:258,654]=220
        self.img[252:254,645:652]=self.img[251:255,646:648]=220
        for x in (637,644,651,658):
            self.img[264:267,x:x+5]=205
        self.reader=Mock()
        self.reader.words.return_value=[]

    def test_exit_only_steers_foreground_unchanged(self):
        self.assertEqual(hotel.checkout_portal(self.img),[(650,267)])
        for bg in (False,True):
            c=hotel.Checkout()
            c.background=bg
            c.begin('finish',1.)
            self.assertFalse(c.approach(self.reader,self.img,1.2).action)
            self.assertEqual(c.approach(self.reader,self.img,1.5).action,'near' if bg else 'turn_left')
            self.assertFalse(c.sent)

    def test_empty_portal_chest_lone_caption_or_displaced_arrow_are_not_enough(self):
        for index in (slice(248,258),slice(264,267),slice(279,327),slice(292,327)):
            test=self.img.copy()
            test[index]=0
            self.assertFalse(hotel.checkout_portal(test))
        test=self.img.copy()
        test[248:258]=np.roll(test[248:258],9,axis=1)
        self.assertFalse(hotel.checkout_portal(test))


class UndeliveredReset(TestCase):
    def setUp(self):
        self.c=hotel.Checkout()
        self.c.begin('finish',2.)
        self.reader=Mock()
        self.reader.words.return_value=[]
        self.assertEqual(self.c.reset_or_stop(5.).action,'menu')

    def observe(self,t):
        return self.c.reset_observe(self.reader,None,t)

    def test_only_while_undelivered_after_cooldown_and_bounded(self):
        with patch.object(hotel,'room_fraction',return_value='8/8'), patch.object(
                hotel,'finish_objective',return_value=True), patch.object(hotel,'reset_message',return_value=False):
            self.assertFalse(self.observe(5.7).action)
            self.assertEqual(self.observe(6.3).action,'menu')
            self.assertFalse(self.observe(6.5).action)
            self.assertEqual(self.observe(7.6).action,'menu')
            self.assertFalse(self.observe(9.).action)
            self.assertEqual(self.c.resets,0)

    def test_no_escape_when_pending_stage_changed_or_button_posted(self):
        with patch.object(hotel,'room_fraction',return_value='7/8') as fraction, patch.object(
                hotel,'finish_objective',return_value=False) as objective, patch.object(
                hotel,'reset_message',return_value=True):
            self.assertFalse(self.observe(6.3).action)
            fraction.return_value='12/12'
            self.assertFalse(self.observe(6.5).action)
            objective.return_value=True
            self.assertFalse(self.observe(6.9).action)
            self.reader.words.return_value=[('暂停中',90,45)]
            self.assertFalse(self.observe(7.3).action)
            self.assertEqual(self.c.reset_state,'verify')
            self.assertIsNone(self.c.last)
            self.c.reset_or_stop(8.)
            self.c.record(8.1)
            self.reader.words.return_value=[]
            self.assertFalse(self.observe(10.).action)
            self.assertEqual(self.c.reset_state,'verify')
