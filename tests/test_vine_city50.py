"""The English City Affairs tile is common to coffee and Red Vine."""
import unittest
from unittest.mock import Mock

import game_text
from simple_combat import T
from tests.test_vine_entry import canvas,paste
from vine_entry import UI,entrance,menu_target,affairs_target,card_target,travel_target
from affairs import cafe_entry
from daily_vision import T as DAILY


class CityMenu(unittest.TestCase):
    def setUp(self):
        self.reader=Mock()
        self.reader.words.return_value=[('City Affairs',300,400),('Inve',354,401)]
        self.g=canvas()
        for key,x,y in (('menu',238,202),('gear',1039,217)):
            h,w=T[key].shape
            paste(self.g,T[key],x-w//2,y-h//2)
        self.g[391:409,278:323:2]=235
        self.paste_icon()

    def paste_icon(self):
        h,w=UI['city_icon'].shape
        paste(self.g,UI['city_icon'],228-w//2,383-h//2)

    def test_city_events_is_not_city_affairs(self):
        self.reader.words.return_value=[('City Events',300,321),('City Affairs',300,400)]
        rows=game_text.MenuReader(self.reader).words(self.g)
        self.assertEqual(rows,[('城中大事',300,321),('城中动向',300,400)])
        self.assertEqual(menu_target(self.g,self.reader),(300,400))
        self.reader.words.return_value=[('City Events',300,400)]
        self.assertIsNone(menu_target(self.g,self.reader))

    def test_tile_and_adjacent_inventory_are_not_confused(self):
        self.assertEqual(menu_target(self.g,self.reader),(300,400))
        self.assertEqual(entrance(self.g,self.reader),'game_menu')
        for label in ('City Events','Go to City Affairs','Affairs','City Affair','Inventory'):
            self.reader.words.return_value=[(label,300,400)]
            self.assertIsNone(menu_target(self.g,self.reader),label)

    def test_recreational_pursuits_requires_title_home_and_lit_control(self):
        g=canvas()
        rows={(41,20,184,67):[('CityAffairs',110,45)],
              (554,242,728,282):[('R.ecreationalPursuits',641,268)]}
        self.reader.words.side_effect=lambda img,x,y,r,b,*args:rows.get((x,y,r,b),[])
        g[37:54,88:133:2]=255
        g[260:278,619:664:2]=255
        self.assertIsNone(affairs_target(g,self.reader))
        paste(g,DAILY['home'],*DAILY['xy_home'])
        self.assertEqual(affairs_target(g,self.reader),(641,268))
        rows[(554,242,728,282)]=[('Recreational Pursuits',641,266)]
        self.assertEqual(affairs_target(g,self.reader),(641,266))
        rows[(41,20,184,67)]=[('City Events',110,45)]
        self.assertIsNone(affairs_target(g,self.reader))
        rows[(41,20,184,67)]=[('CityAffairs',110,45)]
        g[260:278,619:664]=100
        self.assertIsNone(affairs_target(g,self.reader))

    def test_activity_directory_needs_two_headings_and_its_own_tile(self):
        g=canvas()
        paste(g,DAILY['home'],*DAILY['xy_home'])
        heads=(43,14,241,77)
        coffee=(46,490,195,548)
        vine=(449,491,595,548)
        rows={heads:[('City Affairs',101,34),('Recreational Pursuits',139,52)],
              coffee:[('Coffeehouse',122,522)],vine:[('Scarlet Gambit',527,522)]}
        self.reader.words.side_effect=lambda img,x,y,r,b,*args:rows.get((x,y,r,b),[])
        g[609:646,70:580]=232
        g[514:531,100:145:2]=255
        g[514:531,505:550:2]=255
        self.assertEqual(card_target(g,self.reader),(527,522))
        self.assertEqual(cafe_entry(g,self.reader),('affairs',(122,522)))
        rows[heads].pop(0)
        self.assertIsNone(card_target(g,self.reader))
        self.assertEqual(cafe_entry(g,self.reader),('',None))
        rows[heads].append(('City Affairs',101,34))
        rows[coffee]=[('Scarlet Gambit',122,522)]
        rows[vine]=[('Coffeehouse',527,522)]
        self.assertIsNone(card_target(g,self.reader))
        self.assertEqual(cafe_entry(g,self.reader),('',None))

    def test_maps_need_matching_destination_and_fast_travel(self):
        g=canvas()
        g[640,975:1184]=g[677,975:1184]=200
        left=(74,158,229,201)
        right=(938,16,1137,69)
        button=(977,636,1186,685)
        rows={(42,83,220,129):[('Activity Location',105,105)],
              left:[('Scarlet Gambit',127,181)],right:[('Scarlet Gambit',1005,42)],
              button:[('FastTravel',1078,659)]}
        self.reader.words.side_effect=lambda img,x,y,r,b,*args:rows.get((x,y,r,b),[])
        for (_,x,y), in rows.values():g[y-8:y+9,x-22:x+23:2]=238
        self.assertEqual(travel_target(g,self.reader),(1078,659))
        self.assertEqual(cafe_entry(g,self.reader),('',None))
        rows[left]=[('Coffeehouse',120,181)]
        self.assertIsNone(travel_target(g,self.reader))
        self.assertEqual(cafe_entry(g,self.reader),('',None))
        rows[right]=[('Coffeehouse',997,42)]
        self.assertEqual(cafe_entry(g,self.reader),('map',(1078,659)))
        self.assertIsNone(travel_target(g,self.reader))
        rows[button].append(('Buy',1092,665))
        self.assertEqual(cafe_entry(g,self.reader),('',None))
        rows[button]=[('Fast Travel',1078,659)]
        g[640,:]=25
        self.assertEqual(cafe_entry(g,self.reader),('',None))

    def test_bright_background_does_not_invoke_map_ocr(self):
        g=canvas()
        g[635:685,955:1200]=191
        self.assertIsNone(travel_target(g,self.reader))
        self.assertEqual(cafe_entry(g,self.reader),('',None))
        self.reader.words.assert_not_called()

    def test_reject_ambiguous_risky_and_unanchored_labels(self):
        for row in [('CityAffairs',309,400),('Purchase',303,399)]:
            self.reader.words.return_value=[('City Affairs',300,400),row]
            self.assertIsNone(menu_target(self.g,self.reader))
        self.reader.words.return_value=[('City Affairs',300,400)]
        self.g[360:406,202:253]=45
        self.assertIsNone(menu_target(self.g,self.reader))
        self.paste_icon()
        self.g[390:410,278:323]=45
        self.assertIsNone(menu_target(self.g,self.reader))
