"""A lit card is only accepted if the very same icon remains under the pointer."""
import unittest
from unittest.mock import Mock

import numpy as np

from training_inventory import _grid_count, _same_icon


class InventoryCount(unittest.TestCase):
    def test_blank_count_retries_only_the_same_box_with_more_zoom(self):
        image=np.zeros((720,1280,3),dtype=np.uint8)
        reader=Mock()
        reader.words.side_effect=[[],[('19',268,397)]]
        self.assertEqual(_grid_count(image,reader,268,355,.83),19)
        self.assertEqual([c.args[1:] for c in reader.words.call_args_list],
                         [(229,389,307,408,.83,3),(229,389,307,408,.83,5)])

    def test_do_not_reread_ambiguous_or_neighbor_counts(self):
        image=np.zeros((720,1280,3),dtype=np.uint8)
        for result in [[('19',288,397)],[('1',261,397),('9',273,397)],[('19?',268,397)]]:
            with self.subTest(result=result):
                reader=Mock()
                reader.words.return_value=result
                self.assertIsNone(_grid_count(image,reader,268,355,.83))
                reader.words.assert_called_once()


class InventoryHover(unittest.TestCase):
    def setUp(self):
        self.icon=np.random.default_rng(123).integers(0,256,(42,42,3),dtype=np.uint8)
        self.lit=np.minimum(255,self.icon.astype(np.int16)+41).astype(np.uint8)

    def test_hover_and_release_match_original_card(self):
        self.assertTrue(_same_icon(self.lit,self.icon))
        self.assertTrue(_same_icon(self.icon,self.lit))
        self.assertTrue(_same_icon(self.icon,self.icon.copy()))
        self.assertTrue(_same_icon(np.maximum(self.lit,2)-2,self.icon))

    def test_reject_replaced_moved_or_occluded_card(self):
        masked=self.lit.copy()
        masked[:10]=0
        for other in [self.lit[::-1],np.roll(self.lit,1,axis=1),self.lit[:,:,::-1],
                      masked,self.lit[:-1],self.icon//2,
                      np.minimum(255,self.icon.astype(np.int16)+24).astype(np.uint8)]:
            self.assertFalse(_same_icon(other,self.icon))
        self.assertFalse(_same_icon(np.full_like(self.icon,91),np.full_like(self.icon,50)))
