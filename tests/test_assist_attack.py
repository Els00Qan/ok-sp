"""Offline checks for the slot-2 assist ready ring."""
import unittest
import numpy as np
import cv2

from assist_attack import AssistRing, CENTRE, RING_ROI


def frame(kind):
    img=np.zeros((720,1280,3),np.uint8)
    if kind=='ring':
        cv2.circle(img,CENTRE,27,(80,150,235),4)
    elif kind=='pale':
        # The quiet HUD shows only a pale trim around the portrait.
        cv2.circle(img,CENTRE,27,(160,205,235),2)
    elif kind=='fire':
        # A flame wash fills the ring and the control annulus alike.
        cv2.circle(img,CENTRE,27,(80,150,235),6)
        cv2.circle(img,CENTRE,42,(80,150,235),10)
    elif kind=='badge':
        cv2.circle(img,CENTRE,27,(80,150,235),4)
        cv2.circle(img,CENTRE,42,(80,150,235),4)
    return img


class AssistRingTest(unittest.TestCase):
    def test_saturated_ring_fires_once_then_rearms_after_quiet(self):
        assist=AssistRing()
        self.assertFalse(assist.observe(frame('ring'),1.))
        self.assertTrue(assist.observe(frame('ring'),1.2))
        self.assertFalse(assist.observe(frame('ring'),1.4))
        self.assertFalse(assist.observe(frame('ring'),8.))
        self.assertFalse(assist.observe(frame('pale'),12.))
        self.assertFalse(assist.observe(frame('ring'),12.2))
        self.assertTrue(assist.observe(frame('ring'),12.4))

    def test_pale_trim_and_background_fire_never_fire(self):
        assist=AssistRing()
        for t in (1.,1.2,3.,6.,9.,20.,25.):
            self.assertFalse(assist.observe(frame('pale'),t))
        assist=AssistRing()
        for t in (1.,1.2,3.,6.,9.,20.,25.):
            self.assertFalse(assist.observe(frame('fire'),t))

    def test_other_frames_are_ignored(self):
        assist=AssistRing()
        self.assertFalse(assist.observe(None,1.))
        self.assertFalse(assist.observe(np.zeros((360,640,3),np.uint8),1.))


if __name__=='__main__':
    unittest.main()
