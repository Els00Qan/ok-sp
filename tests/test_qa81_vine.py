"""Offline corner-proof regressions for Red Vine issues #68 and #71.

All samples are synthetic crops built from the packaged rank templates. No
window, game process or personal data is touched.
"""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from vine_vision import RANK_TEMPLATES, _corner_proof, read_rank, read_hand


def template(name):
    return next(t for key, t in RANK_TEMPLATES if key == name)


def corner(name, covered=False):
    crop = np.full((30, 29), 240, np.uint8)
    if name:
        crop[4:25, 3:25] = template(name)
    if covered:
        crop[:, :14] = 230
    return crop


def occluded_eight_part():
    # Right neighbour hides the left side of the rotated lower corner. The
    # surviving strokes cross thresholds for a whole 3 while the exposed half
    # still proves an 8 (the sample from tests/test_vine_corners.py).
    part = np.full((30, 29), 235, np.uint8)
    part[4:25, 5:27] = template('8')
    part[:, :17] = 225
    part[:, 16:17] = 185
    return part


def packed(top, bottom):
    face = np.full((115, 76), 240, np.uint8)
    face[:30, :29] = top
    face[-30:, -29:] = bottom[::-1, ::-1]
    return cv2.cvtColor(face, cv2.COLOR_GRAY2BGR)


def check(top, bottom, covered, top_read=None):
    return _corner_proof(packed(top, bottom),
                         read_rank(top) if top_read is None else top_read,
                         covered=covered)


class Qa81CornerProof(unittest.TestCase):
    def test_slots_3_4_5_lift_with_occluded_eight_recovers_both_lookalike_corners(self):
        # Slot 4 is an 8 whose two raised neighbours hide both outer corners.
        # Both full corners read '3'; the untouched exposed halves still prove
        # '8'. This used to return the lookalike '3' (observed mismatch/None)
        # or False on the opposite score ordering.
        part = occluded_eight_part()
        rank, score, margin = read_rank(part)
        self.assertEqual(rank, '3')
        self.assertGreaterEqual(score, .76)
        self.assertGreaterEqual(margin, .05)
        result = check(part.copy(), part.copy(), (True, True))
        self.assertNotIsInstance(result, bool)
        self.assertEqual(result[0], '8')
        self.assertGreaterEqual(result[1], .90)

    def test_clear_and_obscured_corners_are_not_chosen_by_full_score_order(self):
        clear = corner('8')
        part = occluded_eight_part()
        # The clear corner was slightly clipped (lower score) while the
        # occluded lookalike scored higher. Both orientations are now checked.
        with patch('vine_vision.read_rank', return_value=('3', .86, .10)):
            result = check(clear, part, (True, True),
                           top_read=('8', .84, .11))
        self.assertNotIsInstance(result, bool)
        self.assertEqual(result[0], '8')
        with patch('vine_vision.read_rank', return_value=('8', .84, .11)):
            result = check(part, clear, (True, True),
                           top_read=('3', .86, .10))
        self.assertNotIsInstance(result, bool)
        self.assertEqual(result[0], '8')

    def test_lookalike_recovery_requires_geometry_evidence_and_clean_strip(self):
        clear = corner('8')
        part = occluded_eight_part()
        # Wrong/absent covered side cannot explain the lookalike.
        self.assertIs(check(clear, part, (False, False)), False)
        self.assertIs(check(clear, part, (True, False)), False)
        self.assertIs(check(part, part, (False, True)), False)
        self.assertIs(check(part, part, (False, False)), False)
        # An unrelated full rank is an obvious contradiction, not an 8.
        self.assertIs(check(corner('6'), part, (False, True)), False)
        # Ink left in the hidden strip must still reject the occlusion claim.
        dirty = part.copy()
        dirty[7, 12] = 100
        self.assertIs(check(clear, dirty, (True, True)), False)

    def test_all_clear_prints_survive_and_narrow_slivers_cannot_authorize_wrong_ranks(self):
        for name, glyph in RANK_TEMPLATES:
            with self.subTest(name=name):
                clean=corner(None)
                clean[4:25,3:25]=glyph
                self.assertEqual(check(clean,clean,(True,True))[0],name)
                if name not in ('2','8','T'):continue
                for blur in (0,.9):
                    part=cv2.GaussianBlur(clean,(3,3),blur) if blur else clean.copy()
                    part[:,:16]=228
                    result=check(part,part,(True,True))
                    if result and result[1]>=.76 and result[2]>=.05:
                        self.assertEqual(result[0],name)

    def test_corner_proof_failure_cannot_be_filled_from_known_hand(self):
        from tests.test_ui_guard import CARDS, cards_frame
        frame = cards_frame(8, dx=0, dy=0, pitch=0, picked=(2, 3, 4, 5, 6))
        cards = CARDS[:8]
        self.assertEqual(read_hand(frame, allow_selected=True, known=cards), cards)
        with patch('vine_vision._corner_proof', return_value=False):
            for _ in range(3):
                self.assertEqual(read_hand(frame, allow_selected=True, known=cards), ())


if __name__ == '__main__':
    unittest.main()
