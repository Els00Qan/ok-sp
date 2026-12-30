"""Hilbert's Hotel OCR from 720p Agenda frames. No live input."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

import hotel_entry as entry
import hotel_setup
import hotel_resume
import hotel_sprint


TITLE = "Hilbert's Hotel"
TAB = (565,135,740,185)
NAME = (50,34,184,70)
TILE = (207,419,536,497)


class HotelAgenda(unittest.TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.img[369:383,(678,692)]=220
        self.img[385,678:693]=220
        self.rows={TAB:[("Hilbert'sHotel",648,159)],
                   NAME:[("Hilbert'sHotel",120,52)],
                   TILE:[("Hilbert'sHotel",383,462)]}
        self.reader=Mock()
        self.reader.words.side_effect=lambda img,x,y,r,b,*args:self.rows.get((x,y,r,b),[])

    @patch('hotel_entry.dv.navigation',return_value='todo')
    def test_tab_and_card_require_their_own_titles(self,_):
        self.assertEqual(entry.hotel_tab(self.img,self.reader),(648,159))
        self.assertEqual(entry.hotel_tile(self.img,self.reader),(383,462))
        self.rows[NAME]=[("CityRoaming",120,52)]
        self.assertIsNone(entry.hotel_tile(self.img,self.reader))
        self.rows[NAME]=[("Hilbert’s Hotel",120,52)]
        self.rows[TILE]=[(TITLE,383,506)]
        self.assertIsNone(entry.hotel_tile(self.img,self.reader))
        self.rows[TILE]=[(TITLE,383,462),(TITLE,384,464)]
        self.assertIsNone(entry.hotel_tile(self.img,self.reader))

    @patch('hotel_entry.dv.navigation',return_value='training')
    def test_tab_filters_fragments_and_duplicate_candidates(self,_):
        for text in ('Hotel',"Hilbert'sHote","Hilber'sHotel","Clear Hilbert’s Hotel 1 time."):
            self.rows[TAB]=[(text,649,159)]
            self.assertIsNone(entry.hotel_tab(self.img,self.reader),text)
        self.rows[TAB]=[(TITLE,648,159),(TITLE,645,162)]
        self.assertIsNone(entry.hotel_tab(self.img,self.reader))

    @patch('hotel_entry.dv.navigation',return_value='training')
    def test_tab_doubled_l_needs_a_unique_exact_reread_at_the_same_location(self,_):
        self.rows[TAB]=[("Hillbert'sHotel",649,159)]
        narrow=(570,138,740,182)
        self.assertIsNone(entry.hotel_tab(self.img,self.reader))
        self.rows[narrow]=[(TITLE,648,158)]
        self.assertEqual(entry.hotel_tab(self.img,self.reader),(648,158))
        for bad in [[(TITLE,611,158)],[("Hillbert'sHotel",648,158)],
                    [(TITLE,648,158),('Purchase',671,166)]]:
            self.rows[narrow]=bad
            self.assertIsNone(entry.hotel_tab(self.img,self.reader))

    @patch('hotel_entry.dv.navigation',return_value='world')
    def test_same_name_outside_agenda_cannot_select_card_or_enter_without_key(self,_):
        self.assertIsNone(entry.hotel_tab(self.img,self.reader))
        self.assertIsNone(entry.hotel_tile(self.img,self.reader))
        self.rows[(603,356,820,398)]=[(TITLE,748,375)]
        with patch('hotel_entry.interaction_badge',return_value=False), \
                patch('hotel_entry.interaction_key',return_value=False):
            self.assertIsNone(entry.interaction(self.img,self.reader))
        with patch('hotel_entry.interaction_badge',return_value=True):
            self.assertTrue(entry.interaction(self.img,self.reader))
            self.rows[(603,356,820,398)]=[("Go to Hilbert's Hotel",748,375)]
            self.assertIsNone(entry.interaction(self.img,self.reader))

    @patch('hotel_entry.interaction_badge',return_value=True)
    @patch('hotel_entry.dv.navigation',return_value='world')
    def test_duplicate_l_only_requests_an_exact_reread(self,*_):
        self.rows[(603,356,820,398)]=[("Hillbert's Hotel",747,376)]
        self.assertIsNone(entry.interaction(self.img,self.reader))
        self.rows[(701,357,817,396)]=[(TITLE,747,376)]
        self.assertTrue(entry.interaction(self.img,self.reader))
        clean=self.img.copy()
        self.img[369:387,676:695]=0
        self.assertIsNone(entry.interaction(self.img,self.reader))
        self.img=clean
        self.rows[(701,357,817,396)].append(('Purchase',720,368))
        self.assertIsNone(entry.interaction(self.img,self.reader))

    @patch('hotel_entry.dv.navigation',return_value='todo')
    def test_card_requires_exact_narrow_read_after_clipped_wide_read(self,_):
        self.rows[TILE]=[("Hilbert's Hotet",384,462)]
        self.assertIsNone(entry.hotel_tile(self.img,self.reader))
        self.rows[(280,431,501,484)]=[(TITLE,384,463)]
        self.assertEqual(entry.hotel_tile(self.img,self.reader),(384,463))
        self.rows[TILE].append(('Exchange',273,476))
        self.assertIsNone(entry.hotel_tile(self.img,self.reader))
        self.rows[TAB].append(('Purchase',695,161))
        self.assertIsNone(entry.hotel_tab(self.img,self.reader))
        self.rows[NAME]=[('ThoughtExperiment',127,53)]
        self.assertIsNone(entry.hotel_tile(self.img,self.reader))

    def test_only_settled_nameplates_supported(self):
        self.rows[(20,14,282,74)]=[(TITLE,120,45)]
        tiles=[('TiersofGlory',816,657),('TiersofHardship',1022,606),('TiersofModernity',1179,539)]
        self.rows[(682,497,1275,690)]=tiles
        for key,(_,x,y) in zip(hotel_setup.TIERS,tiles):
            self.assertEqual(hotel_setup.tier_target(self.reader,self.img,key),(x,y))
        tiles[0]=('TiersofGlory',939,647)
        self.assertIsNone(hotel_setup.tier_target(self.reader,self.img,hotel_setup.TIERS[0]))
        tiles.pop()
        self.assertIsNone(hotel_setup.tier_target(self.reader,self.img,hotel_setup.TIERS[1]))

    def test_lobby_fraction_has_its_own_heading(self):
        self.rows[(20,14,282,74)]=[(TITLE,120,45)]
        area=(35,190,159,248)
        self.rows[area]=[('WeeklyEarnings',102,210),('1200/3000',91,228)]
        self.assertEqual(hotel_sprint.hall_score(self.reader,self.img),(1200,3000))
        self.rows[area][0]=('MembershipPrivileges',102,210)
        self.assertIsNone(hotel_sprint.hall_score(self.reader,self.img))

    def test_progress_fill_can_hide_the_first_digit_of_a_cell(self):
        self.rows[(345,196,965,310)]=[('WeeklyEarnings',504,231),('5d15h',501,255),
            ('500',392,275),('1000',493,275),('500',598,275),('2000',692,275),
            ('2500',791,275),('3000',891,275)]
        self.rows[(994,469,1247,580)]=[('MeritProgress',1070,507)]
        narrow=(542,260,639,290)
        self.assertIsNone(hotel_resume.weekly_overlay(self.reader,self.img))
        self.rows[narrow]=[('1500',583,275)]
        self.assertEqual(hotel_resume.weekly_overlay(self.reader,self.img),(640,577))
        cells=self.rows[(345,196,965,310)]
        cells.append(('1',572,275))
        self.assertEqual(hotel_resume.weekly_overlay(self.reader,self.img),(640,577))
        cells[-1]=('1',470,275)
        self.assertIsNone(hotel_resume.weekly_overlay(self.reader,self.img))
        cells[-1]=('1',572,275)
        for token,x in [('500',598),('1500',632),('1000',583)]:
            self.rows[narrow]=[(token,x,275)]
            self.assertIsNone(hotel_resume.weekly_overlay(self.reader,self.img))

    def test_registration_requires_matching_level_tab_and_sole_action(self):
        self.rows[(20,14,282,74)]=[(TITLE,108,34),('TiersofGlory',116,52)]
        self.rows[(932,58,1190,123)]=[('TiersofGlory',1006,80),('DifficultyIV',994,102)]
        self.rows[(642,635,754,672)]=[('DifficultyIV',683,657)]
        self.img[630:655,640:675]=200
        self.img[670:679,672:692]=86
        controls=(705,590,1275,702)
        self.rows[controls]=[('MainCharacter',993,618),('CheckIn',1093,659)]
        def action():
            cfg={'hotel_level':hotel_setup.TIERS[0],'hotel_difficulty':4}
            return hotel_setup.StaySetup().choose(self.reader,self.img,self.img[:,:,0],cfg,set(),'')
        self.assertEqual(action(),('登记入住',(1093,659)))
        self.rows[controls].append(('IV',720,655))
        self.assertEqual(action(),('登记入住',(1093,659)))
        self.rows[controls][-1]=('III',720,655)
        self.assertIsNone(action())
        self.rows[controls].pop()
        for bad in ['Cost: 20','Resume','Terminate','IV']:
            self.rows[controls].append((bad,1111,653))
            self.assertIsNone(action())
            self.rows[controls].pop()
        self.img[670:679,482:502]=100
        self.assertIsNone(action())
        self.img[670:679,482:502]=0
        self.rows[(642,635,754,672)]=[('DifficultyIII',683,657)]
        self.assertIsNone(action())

    def test_named_lobby_is_not_registration_or_difficulty_evidence(self):
        self.rows[(20,14,282,74)]=[(TITLE,120,45)]
        self.assertEqual(hotel_setup.header(self.reader,self.img),['希尔伯特旅馆'])
        self.assertIsNone(hotel_setup.level_info(self.reader,self.img))
        self.assertIsNone(hotel_setup.tier_target(self.reader,self.img,hotel_setup.TIERS[0]))
