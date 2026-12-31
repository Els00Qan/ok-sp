"""Adjacent, raised eight-card hands can hide both rank corners."""
import unittest

import cv2
import numpy as np

from vine_vision import RANK_TEMPLATES, read_rank, _corner_proof


def corner(name,covered):
    crop=np.full((30,29),240,np.uint8)
    if name:crop[4:25,3:25]=next(t for k,t in RANK_TEMPLATES if k==name)
    if covered:crop[:,:14]=230
    return crop


def proof(left,right,*,covered):
    face=np.full((115,76),240,np.uint8)
    face[:30,:29]=top=corner(left,covered)
    face[-30:,-29:]=corner(right,covered)[::-1,::-1]
    return _corner_proof(cv2.cvtColor(face,cv2.COLOR_GRAY2BGR),read_rank(top))


class CoveredCorners(unittest.TestCase):
    def overlapped_ten(self,other='T',reverse=False,covered=(False,True)):
        # Right neighbour hides the 1. On the rotated bottom corner the
        # remaining 0 is just above the full-rank threshold for a 9.
        part=corner('T',False)
        part[:,:13]=np.linspace(235,225,13)
        part=cv2.addWeighted(part,.8,cv2.GaussianBlur(part,(3,3),.85),.2,0)
        rank,score,margin=read_rank(part)
        self.assertEqual(rank,'9')
        self.assertTrue(score>=.76 and margin>=.05)
        top,bottom=corner(other,False),part
        if reverse:top,bottom=bottom,top
        face=np.full((115,76),240,np.uint8)
        face[:30,:29],face[-30:,-29:]=top,bottom[::-1,::-1]
        return _corner_proof(cv2.cvtColor(face,cv2.COLOR_GRAY2BGR),
                             read_rank(top),covered=covered)

    def test_ten_obscured_by_neighbour_uses_both_exposed_corners(self):
        self.assertEqual(self.overlapped_ten()[0],'T')
        self.assertEqual(self.overlapped_ten(reverse=True,covered=(True,False))[0],'T')

    def test_wrong_side_or_conflicting_fragments_cannot_explain_another_rank(self):
        self.assertIs(self.overlapped_ten(covered=(True,False)),False)
        self.assertIs(self.overlapped_ten(covered=(False,False)),False)
        self.assertIs(self.overlapped_ten(other='6'),False)

    def test_occluded_nine_needs_matching_exposed_digits_and_blank_overlap(self):
        # As another lift leans left, the bottom stroke of 9 looks like a J.
        part=corner('9',False)
        part[:,:15]=230
        part=np.roll(part,-1,axis=1)
        rank,score,margin=read_rank(part)
        self.assertEqual(rank,'J')
        self.assertGreaterEqual(score,.76)
        self.assertGreaterEqual(margin,.05)
        def check(top,bottom,covered):
            face=np.full((115,76),240,np.uint8)
            face[:30,:29],face[-30:,-29:]=top,bottom[::-1,::-1]
            return _corner_proof(cv2.cvtColor(face,cv2.COLOR_GRAY2BGR),
                                 read_rank(top),covered=covered)
        clear=corner('9',False)
        self.assertEqual(check(clear,part,(False,True))[0],'9')
        self.assertEqual(check(part,clear,(True,False))[0],'9')
        self.assertIs(check(clear,part,(True,False)),False)
        self.assertIs(check(clear,corner('J',False),(False,True)),False)
        self.assertIs(check(corner('6',False),part,(False,True)),False)
        part[7,5]=100
        self.assertIs(check(clear,part,(False,True)),False)

    def test_two_exposed_strokes_confirm_six(self):
        # A full template on this partially hidden 6 resembles a 5.
        self.assertLess(read_rank(corner('6',True))[1],.76)
        rank,score,margin=proof('6','6',covered=True)
        self.assertEqual(rank,'6')
        self.assertGreaterEqual(score,.90)
        self.assertGreaterEqual(margin,.08)

    def test_occluded_eight_resembling_three_needs_exposed_half_and_blank_overlap(self):
        # Right neighbour hides the left half of a raised 8 (e.g. slot 4 when
        # slot 5 rises). Its exposed right half can cross the full-rank
        # threshold for a 3 while both exposed halves still prove 8.
        part=np.full((30,29),235,np.uint8)
        part[4:25,5:27]=next(t for k,t in RANK_TEMPLATES if k=='8')
        part[:,:17]=225
        part[:,16:17]=185
        rank,score,margin=read_rank(part)
        self.assertEqual(rank,'3')
        self.assertGreaterEqual(score,.76)
        self.assertGreaterEqual(margin,.05)
        def check(top,bottom,covered):
            face=np.full((115,76),240,np.uint8)
            face[:30,:29],face[-30:,-29:]=top,bottom[::-1,::-1]
            return _corner_proof(cv2.cvtColor(face,cv2.COLOR_GRAY2BGR),
                                 read_rank(top),covered=covered)
        clear=corner('8',False)
        self.assertEqual(check(clear,part,(False,True))[0],'8')
        self.assertEqual(check(clear,part,(True,True))[0],'8')
        self.assertEqual(check(part,clear,(True,False))[0],'8')
        self.assertIs(check(clear,part,(True,False)),False)
        self.assertIs(check(clear,corner('3',False),(False,True)),False)
        self.assertIs(check(corner('6',False),part,(False,True)),False)
        part[7,12]=100
        self.assertIs(check(clear,part,(False,True)),False)

    def test_one_half_or_two_contradictory_corners_do_not_recover_a_rank(self):
        self.assertIs(proof('6','9',covered=False),False)
        self.assertIs(proof('6','9',covered=True),False)
        guess=proof('6',None,covered=True)
        self.assertTrue(not guess or guess[1]<.76 or guess[2]<.05)
