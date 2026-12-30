"""Template and route replays, without sending any real input."""
import unittest
from unittest.mock import Mock, patch

import cv2

import daily
import daily_vision as dv
import queue_handoff
import return_navigation as nav
import simple_combat
from entry import Cue
from tests.test_vine_entry import canvas, paste, world_frame


def screen(*buttons):
    g = canvas()
    icons = {
        'home': (dv.T['home'], 1167, 26),
        'bright': (dv.T['estate_bright_home'], 1163, 24),
        'close': (simple_combat.T['close'], 1215, 27),
        'esc': (dv.T['weekly_esc'], 30, 54),
        'right': (simple_combat.T['esc'], 1207, 61),
    }
    for button in buttons:
        paste(g, *icons[button])
    return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)


def world():
    return cv2.cvtColor(world_frame(), cv2.COLOR_GRAY2BGR)


class ReturnNavigation(unittest.TestCase):
    def test_no_page_list_and_no_fixed_click(self):
        for name, expected in [('home', ('home', (1185,44))), ('close', ('close',(1233,45))),
                               ('esc', ('esc',(47,62))), ('right', ('esc',(1225,69)))]:
            frame = screen(name)
            for state in ('', 'future_page'):
                self.assertEqual(nav.observe(frame,state), expected)
            large = cv2.resize(frame, (1920,1080), interpolation=cv2.INTER_CUBIC)
            self.assertEqual(nav.observe(large),expected)
        self.assertEqual(nav.observe(screen('bright'))[1],(1181,42))

    def test_do_not_close_world_combat_rewards_or_dimmed_controls(self):
        frame = screen('home','close','esc')
        self.assertIsNone(nav.observe(frame // 2))
        self.assertIsNone(nav.observe(screen()))
        for state in ('got','result','claim','estate_report','detail'):
            self.assertFalse(nav.available(frame,state))
        for guard in ('active','service_screen','selection_page','match'):
            with patch.object(nav,guard,return_value=True):
                self.assertIsNone(nav.observe(frame))
        with patch('hotel.room',return_value='doors'):
            self.assertIsNone(nav.observe(frame))
        for key in ('weekly_done','mini_alt','mini_tab'):
            g = cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
            paste(g,dv.T[key],*dv.T['xy_'+key])
            self.assertFalse(nav.available(g))
        self.assertFalse(nav.available(world()))

    def test_fallback_order_and_double_read(self):
        frame = screen('esc','close','home')
        grab = Mock(side_effect=[frame]*6 + [world()]*2)
        sent = []
        def click(point,check):
            self.assertTrue(check(frame))
            self.assertFalse(check(world()))
            sent.append(point)
        self.assertEqual(nav.recover(grab, click, lambda:sent.append('esc'), Mock(), Mock()), 'world')
        self.assertEqual(sent, [(1185,44),(1233,45),'esc'])
        transient = Mock(side_effect=[frame,screen(),world(),world()])
        nav.recover(transient,click,lambda:sent.append('bad'),Mock(),Mock())
        self.assertEqual(len(sent),3)

    def test_named_corner_button_uses_latest_point_and_rechecks_the_page(self):
        origin=screen('home')
        shifted=screen('bright')
        world_img=world()
        # The two real home templates differ by 4 horizontal and 2 vertical pixels.
        grab=Mock(side_effect=[origin,shifted,world_img,world_img])
        click=Mock()
        self.assertEqual(nav.recover(grab,click,Mock(),Mock(),Mock()),'world')
        click.assert_called_once()
        point,check=click.call_args.args
        self.assertEqual(point,nav.observe(shifted)[1])
        self.assertTrue(check(origin))
        self.assertFalse(check(screen('close')))
        nested=origin.copy()
        nested[100:550,100:1000]=190
        self.assertFalse(check(nested))
        for protected in ('claim','result','got','pass_up','estate_report','detail'):
            with patch.object(nav.dv,'navigation',return_value=protected):
                self.assertFalse(check(origin))
        self.assertFalse(nav._same_target(('home',point),('close',point)))
        self.assertFalse(nav._same_target(('home',point),('home',(point[0]+6,point[1]))))
        self.assertFalse(nav._same_target(('esc',()),('esc',(1,2))))

    def test_capture_gap_starts_a_new_pair_without_repeating_previous_close(self):
        one=screen('close')
        grabbed=Mock(side_effect=[one,one,nav.CaptureUnavailable('黑帧'),one,one,
                                  world(),nav.StaleFrame('过期'),world(),world()])
        click,esc=Mock(),Mock()
        clock=[0,1,2,13,14,15,16,17,18,19]
        with patch.object(nav.time,'monotonic',side_effect=clock):
            self.assertEqual(nav.recover(grabbed,click,esc,Mock(),Mock()),'world')
        self.assertEqual(grabbed.call_count,9)
        click.assert_called_once()
        esc.assert_not_called()

    def test_capture_grace_cannot_extend_itself_or_cross_an_unknown_screen(self):
        grab=Mock(side_effect=nav.CaptureUnavailable('黑帧'))
        click,esc=Mock(),Mock()
        with patch.object(nav.time,'monotonic',side_effect=range(30)):
            with self.assertRaises(nav.ReturnBlocked):
                nav.recover(grab,click,esc,Mock(),Mock())
        self.assertEqual(grab.call_count,19)
        click.assert_not_called()
        esc.assert_not_called()

    def test_nested_close_only_after_the_page_changes(self):
        one=screen('close')
        two=one.copy()
        two[100:550,100:1000]=195
        click=Mock()
        grab=Mock(side_effect=[one,one,two,two,world(),world()])
        nav.recover(grab,click,Mock(),Mock(),Mock())
        self.assertEqual(click.call_count,2)
        check=click.call_args_list[0].args[1]
        self.assertTrue(check(one))
        self.assertFalse(check(two))

    def test_timeout_does_not_loop_or_press_escape_blindly(self):
        for frame,count in ((screen('close'),1),(screen(),0)):
            click,esc = Mock(),Mock()
            with patch.object(nav.time,'monotonic',side_effect=range(30)):
                with self.assertRaises(nav.ReturnBlocked):
                    nav.recover(lambda:frame,click,esc,Mock(),Mock())
            self.assertEqual(click.call_count,count)
            esc.assert_not_called()

    def test_daily_login_and_route(self):
        reader=Mock()
        reader.words.return_value=[]
        plan=dv.Plan()
        for name in ('home','close','esc'):
            frame=screen(name)
            self.assertEqual(daily.start_stage(frame,reader,plan),'return_ui')
            # The actual Daily detector must defer to entry cues first.
            with patch.object(daily.Entry,'detect',return_value=Cue('loading')):
                self.assertEqual(daily.Daily.detect(daily.Daily(),frame,False,reader).kind,'loading')
            route=Mock(reader=reader)
            route.frame.side_effect=[frame,frame,world(),world()]
            daily.Route.home(route)
            if name=='esc':
                route.send.assert_called_once_with('menu')
            else:
                self.assertEqual(route.send.call_args.args,('click',nav.observe(frame)[1]))
                check=route.send.call_args.kwargs['hotel_button']
                self.assertIsNone(check(world()))

    def test_character_sheet_prefers_escape_even_without_a_keycap(self):
        reader=Mock()
        for labels in [[('角色身份',110,41)], [('身份',70,210),('潜质突破',1050,630)]]:
            reader.words.return_value=labels
            for frame in (screen(),screen('home','close')):
                self.assertEqual(daily.start_stage(frame,reader,dv.Plan()),'return_ui')
                route=Mock(reader=reader)
                route.frame.side_effect=[frame,frame,world(),world()]
                daily.Route.home(route)
                route.send.assert_called_once_with('menu')
                route.click.assert_not_called()

    def test_character_labels_must_not_exit_dialogs_or_training_list(self):
        reader=Mock()
        for rows in [[('潜质突破材料',242,366),('行装',216,430)],
                     [('身份验证',200,220)], [('角色',40,50)],
                     [('角色身份',115,40),('确认',740,432)]]:
            reader.words.return_value=rows
            self.assertFalse(nav.available(screen(),reader=reader))
        self.assertFalse(nav.available(screen('home','close'),reader=reader))
        reader.words.return_value=[('角色身份',115,40)]
        self.assertFalse(nav.available(screen('home'),'claim',reader=reader))
        self.assertFalse(nav.available(world(),reader=reader))

    def test_english_character_sheet_yields_to_dialogs(self):
        reader=Mock()
        title=[('Character Identity',115,34)]
        reader.words.return_value=title
        self.assertEqual(nav.observe(screen('home','close'),'',reader=reader),('esc',()))
        for dialog in [[('Claim Rewards',694,432)], [('Confirm',749,654)],
                       [('Skip & Exit',432,658)], [('Are you',555,351),('sure?',611,352)],
                       [('Purchase',703,426)], [('Cancel',519,433)], [('Check In',810,445)]]:
            reader.words.return_value=title+dialog
            self.assertIsNone(nav.observe(screen('home','close'),'',reader=reader),dialog)
        reader.words.return_value=[('Character Identity',631,357)]
        self.assertIsNone(nav.observe(screen(),'',reader=reader))
        reader.words.return_value=title+[('Claims of theft were denied',501,303)]
        self.assertEqual(nav.observe(screen(),'',reader=reader),('esc',()))

    def test_hotel_and_queue_recheck_before_travel(self):
        route=Mock()
        route.reader.words.return_value=[]
        route.stable.side_effect=lambda read,*args,**kw: read(screen('close'))
        with patch.object(queue_handoff.hotel_entry,'at_desk',return_value=False), \
                patch.object(queue_handoff.hotel_entry,'travel') as travel:
            queue_handoff.navigate(route,'',False,'tier',initial=True)
        route.home.assert_called_once_with()
        travel.assert_called_once_with(route)
        route.reset_mock()
        frames=iter([screen('esc'),world()])
        route.stable.side_effect=lambda read,*args,**kw: read(next(frames))
        self.assertEqual(queue_handoff.return_world(route,'vine',False),'world')
        route.home.assert_called_once_with()
