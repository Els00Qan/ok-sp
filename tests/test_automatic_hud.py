"""Synthetic HUDs only. No player frames, user files, window capture or input."""
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from combat_party import PartyRecovery
from combat_resources import ammo_marks, bullets
from replay import Journal
from resource_marks import full_magazine
from rotation_driver import Director
from rotation_trial import CENTERS
from team_workshop import automatic_rotation


PARTY = ('1001', '1509', '1013', '1505')


def party_frame(*grey, seed=1, red=True):
    rng = np.random.default_rng(seed)
    frame = np.zeros((720, 1280, 3), np.uint8)
    for slot, (x,y) in enumerate(CENTERS, 1):
        patch = frame[y-26:y+27, x-26:x+27]
        values = rng.integers(30, 205, size=(53,53), dtype=np.uint8)
        patch[:] = values[...,None]
        if slot not in grey:
            patch[:,:,0] += 30
        if red:
            cv2.circle(patch, (26,26), 21, (15,38,163), 2)
    return frame


class PartyIdentity(unittest.TestCase):
    def setUp(self):
        self.party = PartyRecovery()
        a = patch('combat_party.active_slot', return_value=1)
        b = patch('combat_party.read_portrait',side_effect=lambda _,i:PARTY[i-1])
        self.active = a.start()
        self.portrait = b.start()
        self.addCleanup(a.stop)
        self.addCleanup(b.stop)
        self.normal = party_frame()
        self.down = party_frame(4)

    def test_partial_requires_an_established_bench_two_frames_and_reverification(self):
        p = self.party
        self.assertFalse(p.partial(self.down, 0., PARTY))
        self.assertFalse(p.partial(self.down, .2, PARTY))
        p.full(self.normal,.4)
        self.assertFalse(p.partial(self.down,.6,PARTY))
        self.assertFalse(p.partial(self.down,.6,PARTY))
        self.assertFalse(p.partial(self.down,1.3,PARTY))
        self.assertTrue(p.partial(self.down,1.4,PARTY))
        self.assertEqual(p.missing, 4)
        self.assertFalse(p.partial(party_frame(3),1.5,PARTY))
        self.assertFalse(p.partial(self.down,1.6,PARTY[::-1]))
        self.active.return_value = None
        self.assertFalse(p.partial(self.down,1.7,PARTY))
        self.active.return_value = 1
        p.full(self.normal,1.8)
        self.assertEqual(p.missing, 4)
        p.full(self.normal,2.)
        self.assertIsNone(p.missing)

    def test_no_false_recovery_on_unrelated_image_low_hp_recolored_or_missing_portraits(self):
        self.party.full(self.normal, .5)
        for bad in (None, self.down[:500], self.normal, np.zeros_like(self.down),
                    self.down.astype(float), party_frame(3,4), party_frame(4,seed=6),
                    party_frame(4,red=False), party_frame(1)):
            with self.subTest(type=type(bad)):
                self.assertFalse(self.party.partial(bad, 1., PARTY))
                self.assertFalse(self.party.partial(bad, 1.2, PARTY))
                self.assertIsNone(self.party.missing)

    def test_a_new_party_or_an_ambiguous_live_actor_is_not_a_continuation(self):
        self.party.full(self.normal, .1)
        self.assertFalse(self.party.partial(self.down,.2,PARTY))
        self.portrait.side_effect = lambda _,i: None if i == 3 else PARTY[i-1]
        self.assertFalse(self.party.partial(self.down,.3,PARTY))
        self.portrait.side_effect = lambda _,i: PARTY[i-1]
        self.assertFalse(self.party.partial(self.down,.4,PARTY))
        self.assertTrue(self.party.partial(self.down,.5,PARTY))

    def test_director_suspends_dead_target_then_restores_it_only_on_two_full_frames(self):
        dr = Director(automatic_rotation(),Journal(),Mock())
        with patch('rotation_driver.read_team', side_effect=lambda img: PARTY if img is self.normal else None):
            for stamp in (0.,.21,.42):
                dr.match(self.normal,stamp)
            r = dr.rotation
            r.target = 4
            self.assertFalse(dr.match(self.down,.6,fresh=True))
            self.assertTrue(dr.match(self.down,.81,fresh=True))
            self.assertEqual(r.exhausted, {4})
            self.assertIsNone(r.target)
            self.assertTrue(dr.match(self.normal,1.,fresh=True))
            self.assertIn(4,r.exhausted)
            self.assertTrue(dr.match(self.normal,1.2,fresh=True))
            self.assertNotIn(4,r.exhausted)
            dr.reset()
            self.assertFalse(dr.match(self.down,1.4,fresh=True))
            self.assertFalse(dr.match(self.down,1.6,fresh=True))
            self.assertIsNone(dr.rotation)


def magazine():
    img = np.full((720,1280,3), 204, np.uint8)
    for x in range(533,605,12):
        img[640:643, x+8:x+11] = 254
        img[645:648, x+3:x+6] = 245
    return img


class BrightFloor(unittest.TestCase):
    def test_six_tips_do_not_replace_the_gravity_track_or_verify_other_roles(self):
        img = magazine()
        self.assertTrue(full_magazine(img))
        self.assertEqual(ammo_marks(img),100)
        self.assertIsNone(bullets(img,'1001'))
        img[659,541:738] = (147,45,92)
        img[652:654,541:738] = (194,106,127)
        self.assertEqual(bullets(img,'1001'),100)
        self.assertEqual(bullets(img,'1002'),100)
        self.assertIsNone(bullets(img,'1509'))

    def test_missing_tip_missing_tail_and_flat_white_hud_do_not_grant_six_rounds(self):
        for i in range(6):
            img = magazine()
            img[640:643, 541+12*i:544+12*i] = 204
            self.assertIsNone(ammo_marks(img))
        img = magazine()
        img[645:648,533:605] = 204
        self.assertIsNone(ammo_marks(img))
        for bad in (None, img[:80], img.astype(float), np.full_like(img,255)):
            self.assertFalse(full_magazine(bad))
