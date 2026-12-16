"""Replay coffee navigation, interaction and no-claim boundaries without desktop input."""
import unittest
from unittest.mock import Mock,call,patch

import cv2
from affairs import Affairs,T,counter_ahead,screen_name,core
from simple_combat import T as SIMPLE
from test_vine_entry import canvas,world_frame,paste
from vine_entry import UI
from vision import ANCHORS


def scene(*keys,world=False):
    g=world_frame() if world else canvas()
    for k in keys:
        paste(g,T[k],*T['xy_'+k])
    return g


def approach():
    return scene('cup_sign','sign',world=True)


def counter():
    g=scene('counter','cup_sign','sign',world=True)
    paste(g,cv2.resize(ANCHORS['f'],(19,19),interpolation=cv2.INTER_AREA),621,366)
    return g


class CoffeeEntry(unittest.TestCase):
    def setUp(self):
        self.b=Mock()
        self.b.config.baseline=(1280,720)
        self.bot=Mock()
        self.bot.analyzer.analyze.return_value.step=None
        self.bot.analyzer.detect_entry.return_value.is_menu=False
        self.task=Affairs(self.b,self.bot,Mock(),None,None)

    def feed(self,*frames):
        self.b.grab.side_effect=[g for g in frames for _ in range(2)]

    def test_full_route_with_one_short_step(self):
        menu=canvas()
        for k,x,y in (('menu',238,202),('gear',1039,217)):
            h,w=SIMPLE[k].shape
            paste(menu,SIMPLE[k],x-w//2,y-h//2)
        paste(menu,UI['city_icon'],205,362)
        paste(menu,UI['city_menu'],271,389)
        city=canvas()
        paste(city,UI['affairs'],609,259)
        paste(city,UI['city_title'],68,30)
        self.feed(world_frame(),menu,city,scene('heading','card'),scene('map','travel'),
                  approach(),counter(),scene('cafe','peak','peak_start'))
        self.assertIn('未领取',self.task.run())
        self.assertEqual(self.b.interact.call_args_list,[call('menu'),call('near'),call()])
        self.assertEqual(self.b.click.call_count,4)
        self.assertEqual(self.b.click.call_args_list[-2:],[call((127,521)),call((1079,657))])
        self.bot._enter_from_menu.assert_called_once()
        self.bot._run_session.assert_called_once()
        self.assertEqual(self.task.spent,0)

    def test_sign_and_cup_require_each_other_and_world_hud(self):
        self.assertTrue(counter_ahead(approach()))
        for g in (scene('sign',world=True),scene('cup_sign',world=True),
                  scene('sign','cup_sign'),world_frame()):
            self.assertFalse(counter_ahead(g))
        self.assertEqual(screen_name(counter()),'counter')

    def test_no_extra_step_at_counter(self):
        self.feed(counter(),scene('cafe','daily','start'))
        self.task.run()
        self.b.interact.assert_called_once_with()
        self.b.click.assert_not_called()

    def test_steps_capped(self):
        self.feed(*([approach()]*5))
        with self.assertRaisesRegex(core.BotError,'已停止前进'):
            self.task.run()
        self.assertEqual(self.b.interact.call_args_list,[call('near')]*4)
        self.bot._run_session.assert_not_called()

    def test_lost_marker_does_not_reopen_menu_or_send_f(self):
        self.feed(approach(),world_frame())
        with patch('affairs.time.monotonic',side_effect=[0,0,1,2,3,4,5,9]):
            with self.assertRaisesRegex(core.BotError,'未找到柜台标记'):
                self.task.run()
        self.b.interact.assert_called_once_with('near')

    def test_resume_order_and_never_touch_settlement(self):
        self.feed(canvas())
        self.bot.analyzer.analyze.return_value.step='step2'
        self.task.run()
        self.bot._enter_from_menu.assert_not_called()
        for end in (scene('complete','chest','claim'),scene('complete','exit','retry','obtained')):
            self.feed(end)
            self.task.run()
        self.bot._run_session.assert_called_once()
        self.b.interact.assert_not_called()
        self.b.click.assert_not_called()

    def test_two_unpaid_rounds(self):
        from affairs import Plan
        self.task.plan=Plan('daily',2,0)
        self.bot.analyzer.detect_entry.return_value.is_menu=True
        self.bot.analyzer.analyze.return_value.step='step1'
        end=scene('complete','chest','claim')
        paste(end,T['retry'],582,645)
        self.feed(scene('cafe','daily','start','lesson'),end,canvas())
        with patch('affairs.balance',side_effect=AssertionError('unpaid run checked balance')):
            self.task.run()
        self.assertEqual((self.task.done,self.task.spent),(2,0))
        self.assertEqual(self.bot._run_session.call_count,2)
        self.assertEqual(self.b.click.call_args_list,[call(self.b.config.entry.click),call((640,659))])
        self.bot.analyzer.clear_recorded_order_row.assert_called_once()
        with self.assertRaises(core.BotError):
            self.task.collect()

    def test_unpaid_switches_mode_and_preserves_last_reward(self):
        from affairs import Plan
        self.task.plan=Plan('peak',1,0)
        self.bot.analyzer.detect_entry.return_value.is_menu=True
        self.feed(scene('cafe','daily','start'),scene('cafe','peak','peak_start'))
        self.task.run()
        self.assertEqual(self.b.click.call_args_list,[call((278,82)),call(self.b.config.entry.click)])
        self.bot._run_session.assert_called_once()

    def test_never_retry_unrelated_or_unverified_settlement(self):
        from affairs import Plan
        self.task.plan=Plan('daily',2,0)
        end=scene('complete','chest','claim')
        self.feed(end)
        self.task.run()
        self.bot._run_session.assert_not_called()
        self.feed(end)
        with self.assertRaisesRegex(core.BotError,'重新挑战'):
            self.task.replay()
        self.b.click.assert_not_called()
