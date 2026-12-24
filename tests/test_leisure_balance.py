"""Leisure readout: the ceiling is raised by 行程梳理, so 300 is not the only one."""
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

import affairs


def frame(info_at=(1031,29),icon_at=(1069,26),plus_at=(1151,33)):
    """720p frame carrying the three real HUD markers at the given corners."""
    img=np.zeros((720,1280,3),np.uint8)
    for key,at in (('info',info_at),('leisure',icon_at),('plus',plus_at)):
        t=affairs.T[key]
        x,y=at
        for c in range(3):img[y:y+t.shape[0],x:x+t.shape[1],c]=t
    return img


def reader(text):
    """Only answer inside the window between the markers, as the OCR would."""
    r=Mock()
    def words(img,x,y,right,bottom,threshold=.83,scale=1.):
        return [(text,1110,41)] if text and 1090<=x<=1110 else []
    r.words.side_effect=words
    return r


class LeisureBalance(TestCase):
    def test_reads_every_ceiling_the_skill_can_reach(self):
        # 300 base, +25 a level, five levels available in this version.
        for cap in sorted(affairs.LEISURE_CAPS):
            self.assertEqual(affairs.balance(reader('172/%d'%cap),frame()),172,cap)

    def test_rejects_a_ceiling_the_skill_cannot_reach(self):
        for text in ('172/301','172/340','172/450','172/0','172/1000'):
            self.assertIsNone(affairs.balance(reader(text),frame()),text)

    def test_value_may_exceed_the_ceiling(self):
        # Same rule as the stamina HUD: an overshoot is legal, not a misread.
        self.assertEqual(affairs.balance(reader('320/300'),frame()),320)
        self.assertIsNone(affairs.balance(reader('1000/300'),frame()))

    def test_markers_must_all_be_present(self):
        # The city overview has the badge and the icon but no buy button, and
        # it is not an entry point; without all three the read is refused.
        self.assertIsNone(affairs.balance(reader('172/350'),frame(plus_at=(1031,400))))
        self.assertIsNone(affairs.balance(reader('172/350'),frame(plus_at=(1240,33))))

    def test_second_candidate_is_a_failed_read(self):
        r=Mock()
        r.words.return_value=[('172/350',1110,41),('99/350',1110,60)]
        self.assertIsNone(affairs.balance(r,frame()))

    def test_falls_back_to_the_fixed_box_without_a_frame(self):
        # Existing callers pass a Mock/None image; the old crop still applies.
        for cap in sorted(affairs.LEISURE_CAPS):
            v=Mock()
            v.words.return_value=[('172/%d'%cap,1194,41)]
            self.assertEqual(affairs.balance(v,None),172,cap)
        v=Mock()
        v.words.return_value=[('172/450',1194,41)]
        self.assertIsNone(affairs.balance(v,None))

    def test_menu_flag_uses_the_same_rule(self):
        self.assertEqual(affairs.balance(reader('172/350'),frame(),menu=True),172)
        self.assertIsNone(affairs.balance(reader('172/450'),frame(),menu=True))
