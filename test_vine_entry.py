"""Offline Red Vine route and input guards. No keyboard or cursor interaction."""
import unittest
from unittest.mock import Mock, patch
import numpy as np

import actions
from daily_vision import T
from vine import Vine, VinePlan, core, stage
from vine_entry import UI, entrance, marker, travel_target
from vine_vision import BANK


def canvas():
    return np.full((720,1280),45,np.uint8)


def paste(image,template,x,y):
    h,w=template.shape
    image[y:y+h,x:x+w]=template


def world_frame():
    g=canvas()
    for key in ('mini_h','mini_tab','mini_alt'):
        paste(g,T[key],*T['xy_'+key])
    return g


class Navigation(unittest.TestCase):
    def test_centered_menu_requires_icon_and_label(self):
        from simple_combat import T as simple
        g=canvas()
        for key,x,y in (('menu',238,202),('gear',1039,217)):
            h,w=simple[key].shape
            paste(g,simple[key],x-w//2,y+40-h//2)
        paste(g,UI['city_icon'],205,362)
        self.assertFalse(entrance(g))
        paste(g,UI['city_menu'],271,389)
        self.assertEqual(entrance(g),'game_menu')

    def test_challenge_waits_for_portrait_animation(self):
        g=canvas()
        for k in ('role_heading','role_next','challenge','hero','role_2'):
            paste(g,BANK[k],*BANK['xy_'+k])
        self.assertFalse(stage(g))
        paste(g,BANK['role_3'],*BANK['xy_role_3'])
        self.assertFalse(stage(g))
        paste(g,BANK['role_4'],*BANK['xy_role_4'])
        self.assertEqual(stage(g),'hero')

    def test_city_requires_heading_and_label(self):
        g=canvas()
        paste(g,UI['affairs'],609,259)
        self.assertFalse(entrance(g))
        paste(g,UI['city_title'],68,30)
        self.assertEqual(entrance(g),'city')

    def test_matching_map_destinations(self):
        g=canvas()
        paste(g,BANK['travel'],1029,640)
        paste(g,BANK['map'],939,27)
        self.assertFalse(travel_target(g))
        paste(g,UI['destination'],82,170)
        self.assertEqual(stage(g),'map')
        self.assertEqual(travel_target(g),(1073,658))
        g[0:125,850:]=0
        self.assertFalse(travel_target(g))

    def test_world_marker_and_combat(self):
        g=world_frame()
        self.assertEqual(entrance(g),'world')
        paste(g,UI['venue_far'],591,191)
        self.assertFalse(marker(g))
        paste(g,UI['far_icon'],611,155)
        self.assertEqual(marker(g),'near')
        self.assertEqual(entrance(g),'venue')
        with patch('vine_entry.active',return_value=True):
            self.assertFalse(entrance(g))
            self.assertFalse(marker(g))
        g=world_frame()
        paste(g,UI['venue_close'],415,33)
        self.assertEqual(marker(g),'close')

    def test_no_input_for_disabled_or_advice(self):
        for opt in (VinePlan(auto_enter=False),VinePlan(advice=True)):
            b=Mock()
            b.stop.wait.return_value=False
            g=canvas()
            paste(g,BANK['menu'],*BANK['xy_menu'])
            paste(g,BANK['card'],*BANK['xy_card'])
            b.raw.return_value=np.repeat(g[:,:,None],3,axis=2)
            bot=Vine(b,Mock(),opt,Mock())
            self.assertIn('请',bot.run())
            b.click.assert_not_called()
            b.interact.assert_not_called()
            self.assertEqual((bot.started,bot.spent),(0,0))

    def test_stuck_marker_bounds_movement(self):
        b=Mock()
        b.stop.wait.return_value=False
        bot=Vine(b,Mock(),VinePlan(),Mock())
        bot.wait=Mock(return_value=('near',None))
        with self.assertRaises(core.BotError):bot.approach()
        self.assertEqual([c.args for c in b.interact.call_args_list],[('near',)]*5)

    def test_menu_key_is_scoped_to_vine_navigation(self):
        with patch.object(actions,'w') as w,patch.object(actions,'win32process'), \
             patch.object(actions,'is_game',return_value=True),patch.object(actions,'send') as send, \
             patch.object(actions,'down',return_value=False):
            w.GetClientRect.return_value=(0,0,1280,800)
            w.GetForegroundWindow.return_value=7
            w.IsIconic.return_value=False
            def invoke(fn,**opts):
                return fn(7,'menu',None,dict(background=True,**opts),lambda:True,(800,1280))
            self.assertFalse(invoke(actions.perform))
            self.assertTrue(invoke(actions.perform,vine_entry=True))
            self.assertEqual([c.args for c in send.call_args_list],[('menu',False),('menu',True)])
            w.GetForegroundWindow.return_value=8
            self.assertFalse(invoke(actions.background_input))
            self.assertTrue(invoke(actions.background_input,vine_entry=True))
            self.assertEqual([(c.args[1],c.args[2]) for c in w.PostMessage.call_args_list
                              if c.args[1] in (256,257)],[(256,27),(257,27)])
            self.assertEqual(send.call_count,2)

    def test_stop_before_menu(self):
        bot=Vine(Mock(),Mock(),VinePlan(),Mock())
        bot.b.stop.wait.return_value=True
        with self.assertRaises(core.AbortRequested):bot.run()
        bot.b.interact.assert_not_called()
        bot.b.click.assert_not_called()
