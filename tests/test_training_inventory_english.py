"""Inventory stacks in the English game, including transient and tiny counts."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import silver_match as sm
import training_inventory as bag


TAB=[('Inventory',96,34),('Enhancement Materials',146,52)]
BOOK=[('The Science of All Things:',1013,107),('Volume IV',972,125),
      ('Enhancement',984,143),('Materials',969,160)]
GUARD=[("Guardian's Gauntlet",1011,109),('Enhancement',985,128),('Materials',969,145)]


class EnglishInventory(TestCase):
    def setUp(self):
        self.reader=Mock()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.enterContext(patch.object(bag.dv,'has',return_value=True))

    def detail(self,text,digits,edge):
        self.img[195:220,938:1036]=0
        self.img[206:213,942:947]=235
        self.img[200:214,950:edge]=235
        self.reader.ocr.ocr.return_value=[[(text,.98)]]
        self.reader.read_digits.return_value=digits

    def test_material_tab_needs_inventory_heading_and_complete_type(self):
        for words,want in [(TAB,bag.MATERIALS),([TAB[0],('Motives',98,52)],'动机'),
                           ([TAB[0],('Enhancement',126,52)],None),
                           ([TAB[0],('Enhancement Materials',146,70)],None),
                           ([('Store',96,34),TAB[1]],None),(TAB+[('Use',180,52)],None)]:
            self.reader.words.return_value=words
            self.assertEqual(bag.tab(self.img,self.reader),want)
            if want!=bag.MATERIALS:self.assertIsNone(bag.slots(self.img,self.reader))

    def test_two_scales_must_agree_on_complete_title_tier_and_stack(self):
        self.detail('x122','122',982)
        self.reader.words.side_effect=[TAB,BOOK,BOOK]
        self.assertEqual(sm.read_inventory(self.reader,self.img),('11201004',122))
        for title in ([BOOK[0],('Volume III',972,125),*BOOK[2:]],
                      [BOOK[0],*BOOK[2:]],BOOK[:2],BOOK+[('Owned',1002,192)],
                      [BOOK[0],('Volume IV',972,173),*BOOK[2:]],GUARD):
            self.reader.words.side_effect=[TAB,BOOK]+[title]*4
            self.assertIsNone(sm.read_inventory(self.reader,self.img))
        for text,num,edge in (('×121','122',982),('122','122',982),('x0','0',958),
                              ('x122','122',970),('x122 Owned','122',982)):
            self.detail(text,num,edge)
            self.reader.words.side_effect=[TAB,BOOK,BOOK]
            self.assertIsNone(sm.read_inventory(self.reader,self.img))

    def test_grid_must_confirm_inventory_count_even_if_goal_has_another_amount(self):
        self.detail('×21','21',970)
        split=[("Guardian's",976,109),('Gauntlet',1049,109),*GUARD[1:]]
        with patch.object(bag,'marked',return_value=True):
            for grid,want in (('21',('11402003',21)),('25',()),('66',())):
                self.reader.words.side_effect=[TAB,TAB,GUARD,split,[(grid,364,397)]]
                self.assertEqual(bag.selected(self.img,self.reader,(364,355)),want)

    def test_tiny_stack_needs_a_single_full_glyph_and_independent_detail(self):
        self.img[281:293,458:462]=235
        self.reader.read_digits.side_effect=['1','1']
        self.assertEqual(bag._grid_count(self.img,self.reader,460,245,.83),1)
        self.reader.read_digits.side_effect=['1','7']
        self.assertIsNone(bag._grid_count(self.img,self.reader,460,245,.83))
        self.img[281:293,451:453]=235
        self.reader.words.return_value=[('11',460,287)]
        self.assertEqual(bag._grid_count(self.img,self.reader,460,245,.83),11)
        # The complete count must still include x. A bare grid digit never
        # authorizes replacing an unreadable item quantity.
        self.reader.read_digits.side_effect=None
        for text,want in [('x1',('11402003',1)),('1',None),('x11',None)]:
            self.detail(text,'1',957)
            self.reader.words.side_effect=[TAB,GUARD,GUARD]
            self.assertEqual(sm.read_inventory(self.reader,self.img),want)

    def test_fade_must_wait_for_the_original_grid_twice(self):
        normal=self.img.copy()
        points=((76,135),(172,245))
        for x,y in points:normal[y+36:y+46,x-2:x+2]=230
        dark=normal//2
        self.reader.words.return_value=TAB
        route=Mock(reader=self.reader)
        route.frame.side_effect=[dark,normal,dark,normal,normal]
        with patch.object(bag,'slots',return_value=points):
            self.assertIs(bag._material_frame(route,points),normal)
        self.assertEqual(route.wait.call_count,4)
        route.send.assert_not_called()
        route.frame.side_effect=[dark]*6
        with self.assertRaises(RuntimeError):bag._material_frame(route,points)
        route.send.assert_not_called()
