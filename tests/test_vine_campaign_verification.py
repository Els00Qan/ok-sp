"""Closed-loop Red Vine tests with synthetic pages, no input devices or accounts."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

import vine
import vine_campaign as campaign
import vine_route as route
from spcoffee.coffee_bot import BotError


class SpeedEvidence(unittest.TestCase):
    def setUp(self):
        self.frame=np.zeros((720,1280,3),np.uint8)
        self.bridge=Mock()
        self.bridge.stop.wait.return_value=False
        self.notes=[]
        self.bot=vine.Vine(self.bridge,self.notes.append,vine.VinePlan(speed_2x=True),Mock())
        self.bot.running=True
        self.bot.sample=Mock(return_value=self.frame)
        self.bot.click=Mock(return_value=True)
        self.stage=self.enterContext(patch('vine.stage',return_value='table'))

    def speed(self,label):
        self.bot.v.words.return_value=[(label,137,39)]
        return self.bot.ensure_table_speed_2x(self.frame)

    def delay(self):
        self.bot.pause(1)
        return self.bridge.stop.wait.call_args.args[0]

    def test_refusal_never_speeds_up_or_repeats_the_toggle(self):
        self.bot.click.return_value=False
        self.assertEqual(self.delay(),1)
        for _ in range(3):
            self.assertFalse(self.speed('1.0x'))
        self.bot.click.assert_called_once()
        self.bot.sample.assert_not_called()
        self.assertFalse(self.bot.speed_2x_checked)
        self.assertEqual(self.delay(),1)
        self.assertEqual(self.notes,[])

    def test_unconfirmed_and_late_reply_never_toggle_twice(self):
        with patch.object(self.bot,'poll',return_value=None):
            self.assertTrue(self.speed('1.0x'))
            self.assertFalse(self.bot.speed_2x_checked)
            self.assertFalse(self.speed('1.0x'))
            self.assertEqual(self.delay(),1.)
        self.assertFalse(self.speed('2.0×'))
        self.assertEqual(self.delay(),.55)
        self.bot.click.assert_called_once()
        self.assertFalse(self.speed('1x'))
        self.assertEqual(self.delay(),1)

    def test_stale_one_x_cannot_toggle_a_now_two_x_table_or_a_menu(self):
        def check(*args,entry_check):
            self.bot.v.words.return_value=[('2x',137,39)]
            self.assertFalse(entry_check())
            self.bot.v.words.return_value=[('1x',137,39)]
            self.stage.return_value='shop'
            return entry_check()
        self.bot.click.side_effect=check
        self.assertFalse(self.speed('1.0x'))
        self.assertFalse(self.bot.speed_2x_checked)

    def test_missing_decimal_requires_independent_two_x_reading(self):
        def read(*args):
            return first if args[-1]==3.5 else [(other,137,39)]
        self.bot.v.words.side_effect=read
        for first in ([],[('20x',137,39)]):
            for other in ('1x','20x','2.0x'):
                self.assertFalse(self.bot.ensure_table_speed_2x(self.frame))
                self.assertEqual(self.bot.speed_2x_checked,other=='2.0x')
        self.bot.click.assert_not_called()

    def test_ambiguous_multipliers_and_off_control_text_are_not_clicks(self):
        for rows in ([('12x',137,39)],[('20x',137,39)],[('2x',1050,510)],
                     [('1x',137,39),('2x',139,39)],[('1x',37,39)],
                     [('1x',137,39),('购买',140,39)]):
            with self.subTest(rows=rows):
                self.bot.v.words.return_value=rows
                self.assertFalse(self.bot.ensure_table_speed_2x(self.frame))
        self.bot.click.assert_not_called()
        self.bot.sample.assert_not_called()
        self.assertEqual(self.delay(),1)


class CampaignPages(unittest.TestCase):
    """Click callbacks must recheck the current page before moving to the next."""
    def setUp(self):
        self.frame=np.zeros((12,12,3),np.uint8)
        self.notes=[]
        self.bot=vine.Vine(Mock(),self.notes.append,vine.VinePlan(all_roles=True,advance=True),Mock())
        self.bot.sample=Mock(return_value=self.frame)
        self.bot.wait=self.wait
        self.bot.click=self.click
        self.role=6
        self.progress={i:(8,8) for i in range(1,7)}
        self.page='hero'
        self.active=0
        self.clicks=[]
        self.switched=None
        self.refuse=None
        self.locked=False
        for name,target in (
                ('overview',self.overview),
                ('challenge_point',lambda reader,a:(1107,632) if self.page=='hero' else None),
                ('match',lambda g,k: k in ({'start','level_back'} if self.page=='start' else {'role_next'})),
                ('actor',lambda *args:self.role),
                ('cleared',lambda g:self.progress[self.role][0]),
                ('locked',lambda g,i:self.locked)):
            self.enterContext(patch.object(route,name,side_effect=target))

    def overview(self,reader,a,g,*,require_actor):
        self.assertTrue(require_actor)
        if self.page=='hero':return self.role,*self.progress[self.role]

    def wait(self,probe,reason,*args,**kwargs):
        first=probe(self.frame,self.frame[:,:,0])
        if not first or first!=probe(self.frame,self.frame[:,:,0]):raise BotError(reason)
        return first,self.frame

    def click(self,x,y,delay,*,entry_check):
        if self.refuse==(x,y):
            self.page='other'
        if not entry_check():return False
        self.clicks.append((x,y))
        if (x,y)==(1230,40):self.page='hero'
        elif (x,y)==route.arrow_point():
            self.role=(self.role%6+1) if self.switched is None else self.switched
        elif (x,y)==(1107,632):self.page='start'
        elif x==106:self.active=next(i for i in range(8) if route.level_y(i)==y)
        elif (x,y)==(1118,660):self.page='playing'
        else:self.fail((x,y))
        return True

    def advance(self):
        return route.start_next(self.bot,self.page,lambda g:self.page,
                                lambda g:self.active if self.page=='start' else None)

    def test_role_six_wraps_to_the_unfinished_fourth_tier_of_one(self):
        self.progress[1]=(3,8)
        self.bot.campaign_cleared={1:3,6:8}
        self.bot.current_level=(6,7)
        self.assertTrue(self.advance())
        self.assertEqual(self.bot.current_level,(1,3))
        self.assertEqual(self.clicks,[route.arrow_point(),(1107,632),(106,route.level_y(3)),(1118,660)])
        self.assertEqual(self.bot.campaign_cleared[1],3)
        with self.assertRaises(BotError):
            self.bot.progression_end()

    def test_short_track_at_start_cannot_open_nonexistent_fourth_tier(self):
        self.page='start'
        self.active=2
        self.progress[6]=(3,3)
        self.progress[1]=(1,3)
        self.assertTrue(self.advance())
        self.assertEqual(self.clicks[:2],[(1230,40),route.arrow_point()])
        self.assertEqual(self.bot.current_level,(1,1))
        self.assertEqual(self.bot.campaign_totals,{6:3,1:3})

    def test_only_observed_complete_counts_finish_the_campaign(self):
        self.progress[6]=(3,3)
        self.assertFalse(self.advance())
        self.assertEqual(self.clicks,[route.arrow_point()]*5)
        self.assertIn('已完成',self.bot.progression_end())
        self.bot.campaign_totals.pop(4)
        with self.assertRaises(BotError):self.bot.progression_end()

    def test_partial_role_known_from_an_earlier_menu_has_priority(self):
        self.progress[1]=(3,8)
        self.progress[2]=(2,3)
        self.bot.campaign_cleared={2:2}
        self.bot.campaign_totals={2:3}
        self.assertTrue(self.advance())
        self.assertEqual(self.bot.current_level,(2,2))
        self.assertEqual(self.clicks[:2],[route.arrow_point()]*2)

    def test_unconfirmed_arrow_or_out_of_order_page_cannot_signal_a_clear(self):
        for role in (6,3):
            self.switched=role
            self.role=6
            with self.assertRaisesRegex(BotError,'未确认下一名角色'):self.advance()
        self.assertEqual(self.clicks,[route.arrow_point()]*2)

    def test_do_not_send_when_the_hero_page_changes_before_the_gesture(self):
        self.refuse=route.arrow_point()
        with self.assertRaisesRegex(BotError,'未切换'):self.advance()
        self.assertEqual(self.clicks,[])

    def test_refused_start_keeps_previous_level_and_no_new_clear(self):
        self.progress[6]=(2,3)
        self.refuse=(1118,660)
        with self.assertRaisesRegex(BotError,'未开局'):self.advance()
        self.assertIsNone(self.bot.current_level)
        self.assertNotIn((1118,660),self.clicks)
        self.assertEqual(self.bot.campaign_cleared,{6:2})

    def test_locked_level_is_not_accepted(self):
        self.progress[6]=(3,8)
        self.locked=True
        with self.assertRaisesRegex(BotError,'未开局'):self.advance()
        self.assertEqual(self.clicks,[(1107,632)])

    def test_changed_or_decreasing_count_requires_review(self):
        self.bot.campaign_cleared={6:4}
        self.progress[6]=(3,8)
        with self.assertRaisesRegex(BotError,'进度矛盾'):self.advance()
        self.bot.campaign_cleared={6:2}
        self.bot.campaign_totals={6:3}
        with self.assertRaisesRegex(BotError,'进度矛盾'):self.advance()
        self.assertEqual(self.clicks,[])

    def test_invalid_data_cannot_complete_or_clamp_to_the_maximum(self):
        planner=campaign.VineCampaignPlanner()
        for count in (True,-1,9,'8',None):
            self.assertFalse(planner.verified_complete({1:count},{1:8}))
            with self.assertRaises(ValueError):planner.next_target({1:count})
            with self.assertRaises(ValueError):planner.record_clear({},1,count)
