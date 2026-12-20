"""Offline tests use only the bundled anonymous UI patches. No Win32 input."""
import unittest
from unittest.mock import patch
import cv2
import numpy as np

from hotel_route import Route, T
from hotel import Hotel
from actions import DEFAULTS


def put(g,key,dx=0,dy=0):
    x,y=T['xy_'+key]
    h,w=T[key].shape
    g[y+dy:y+dy+h,x+dx:x+dx+w]=T[key]


def draw(*keys):
    g=np.zeros((720,1280),np.uint8)
    for key in keys:put(g,key)
    return g


class TestRoute(unittest.TestCase):
    def setUp(self):
        self.route=Route()
        self.clock=0.

    def action(self,g,stage=''):
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        result=[]
        for _ in range(2):
            self.clock+=.3
            step=self.route.observe(img,g,stage,self.clock)
            if step and step.action:
                self.route.record(step.action,self.clock)
                result.append((step.action,step.point))
        return result

    def test_select_only_on_card_pages(self):
        # Card selection is now a fixed click-centre + F cycle; it no longer
        # inspects the three-card templates or the confirm brightness.
        g=draw()
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        for stage in ('shop','buy','result',''):
            route=Route()
            for t in (0.,.3):
                seen=route.observe(img,g,stage,t)
                self.assertFalse(seen and seen.action)
        # Both card pages dispatch the centre click (1280-space 640,360 x2).
        for stage in ('cards','gift'):
            route=Route()
            route.observe(img,g,stage,0.)
            self.assertEqual(route.observe(img,g,stage,.3).action,'click')

    def test_card_cycle_spans_both_pages_then_stops(self):
        # One round = centre click then F, repeated up to CARD_ROUNDS across
        # both card pages; the counter resets only when leaving card pages.
        from hotel_route import CARD_ROUNDS, CARD_POINT
        g=draw()
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        route=Route()
        t=0.
        clicks=fs=0
        for _ in range(CARD_ROUNDS*40):
            step=route.observe(img,g,'cards' if clicks%2==0 else 'gift',t)
            if step.action=='click':clicks+=1;route.record('click',t)
            elif step.action=='F':fs+=1;route.record('F',t)
            elif '请手动处理' in step.label:break
            t+=.1
        self.assertEqual(clicks,CARD_ROUNDS)
        self.assertEqual(fs,CARD_ROUNDS)
        self.assertEqual(route.card_rounds,CARD_ROUNDS)
        self.assertFalse(route.observe(img,g,'cards',t).action)
        route.observe(img,g,'doors',t)
        self.assertEqual(route.card_rounds,0)

    def test_recast_needs_the_arrow_and_enabled_button(self):
        g=draw('recast','recast_hint')
        g[646:670,1066:1106]=220
        put(g,'recast_ok')
        self.assertFalse(self.action(g,'cards'))
        put(g,'recast_arrow')
        self.assertFalse(self.action(g,'shop'))
        self.assertEqual(self.action(g,'cards'),[('click',(2292,1320))])
        self.assertFalse(self.action(g,'cards'))

    def test_background_hotel_setup_and_room_actions(self):
        from worker import Worker
        from simple_combat import Step
        from vision import Seen
        pic=np.zeros((720,1280,3),np.uint8)
        for auto,bg in ((True,True),(False,True),(False,False)):
            worker=Worker()
            worker.configure(dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                                  auto_combat=auto,background=bg),True)
            counter=iter(range(4))
            with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
                  patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
                  patch('worker.read_only',return_value=False),patch('worker.perform') as foreground,
                  patch('worker.background_input') as send,patch('worker.Setup') as setup,
                  patch.object(worker.exit,'wait',side_effect=lambda _:next(counter,4)==4),
                  patch('worker.Guard.observe',return_value=None),
                  patch('worker.verified_this_run',return_value=False),
                  patch('worker.Hotel.observe',return_value=Seen('希尔伯特旅馆 · 开启战斗','F')),
                  patch('worker.Hotel.record')):
                win.GetForegroundWindow.return_value=2
                win.IsIconic.return_value=False
                cam.return_value.grab.return_value=pic
                setup.return_value.ready=False
                setup.return_value.observe.return_value=setup.return_value.propose.return_value=Step('打开游戏菜单','menu')
                worker.loop()
                foreground.assert_not_called()
                if bg:
                    self.assertEqual(send.call_args.args[1],'menu' if auto else 'F')
                    self.assertTrue(send.call_args.args[3]['background'])
                else:send.assert_not_called()

    def test_checked_state_survives_restart(self):
        # 简化模式核对只在切换窗口或重新开始后重做，暂停再恢复不重做。
        from worker import Worker
        w=Worker()
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,auto_combat=True)
        w.configure(cfg,True)
        w.checked=1
        w.configure(cfg,False)
        w.configure(cfg,True)
        self.assertEqual(w.checked,1)
        w.configure(dict(cfg,auto_combat=False),True)
        self.assertIsNone(w.checked)

    def test_click_delay_and_duplicate_suppression(self):
        # Normal clicks still honour click_ms; card actions use their own delays.
        from hotel_route import CARD_PICK_DELAY, CARD_F_DELAY
        g=draw()
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        route=Route()
        # Card actions force the fixed delay regardless of click_ms.
        route.pending='card_pick'
        route.record('click',1.0)
        self.assertAlmostEqual(route.until,1.0+CARD_PICK_DELAY)
        route.pending='card_f'
        route.record('F',2.0)
        self.assertAlmostEqual(route.until,2.0+CARD_F_DELAY)

    def test_recast_wait_also_times_out(self):
        g=draw('recast','recast_hint')
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        self.assertIn('等待重塑结束',self.route.observe(img,g,'cards',0).label)
        self.assertIn('已停滞，请手动处理',self.route.observe(img,g,'cards',3.0).label)

    def test_selected_card_clicks_then_f(self):
        # Each round is a centre click followed by F; no "confirm button lit"
        # wait any more. A round is spread over two propose() frames per action.
        from hotel_route import CARD_POINT, CARD_PICK_DELAY
        g=draw()
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        route=Route()
        pt=(CARD_POINT[0]*2,CARD_POINT[1]*2)
        self.assertFalse(route.observe(img,g,'cards',0).action)
        click=route.observe(img,g,'cards',.3)
        self.assertEqual((click.action,click.point),('click',pt))
        route.record('click',.3)
        self.assertEqual(route.card_action,'confirm')
        # After CARD_PICK_DELAY the F fires (first frame confirms, second dispatches).
        f_at=.3+CARD_PICK_DELAY+.1
        route.observe(img,g,'cards',f_at-.1)
        f=route.observe(img,g,'cards',f_at)
        self.assertEqual((f.action,f.point),('F',pt))
        route.record('F',f_at)
        self.assertEqual(route.card_rounds,1)
        self.assertEqual(route.card_action,'')

    def test_room_transition_and_focus(self):
        with patch('hotel_route.doorway',return_value=('event',640,86)) as marker:
            g=draw('floor6')
            self.assertEqual(self.action(g,'doors'),[('walk',(1280,172))])
            marker.return_value=('final',640,98)
            self.assertFalse(self.action(g,'doors'))
            self.assertEqual(self.action(draw('floor7'),'doors'),[('walk',(1280,196))])
            self.route.interrupt()
            marker.return_value=None
            self.assertFalse(self.action(draw('floor7'),'doors'))
            self.assertFalse(self.action(draw(),'doors'))


class HotelBattleHold(unittest.TestCase):
    """A live hotel fight must keep holding attack even when count/HP OCR fails."""

    def run_battle(self,hotel_seen,guard_seen):
        from unittest.mock import Mock
        from worker import Worker
        from vision import Seen

        worker=Worker()
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                 auto_combat=True,background=False,assume_combat=True)
        worker.configure(cfg,True)
        worker.attack=Mock()
        worker.attack.held=False
        worker.attack.posted=None
        worker.attack.update.return_value=True
        guard_frames=iter(list(guard_seen)+[None]*30)
        hotel_frames=iter(list(hotel_seen)+[Seen('希尔伯特旅馆 · 等待手动操作')]*30)
        waits={'n':0}
        def stop(_):
            waits['n']+=1
            return waits['n']>80
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.perform') as perform,
              patch('worker.background_input') as background,patch('worker.Setup'),
              patch('worker.CLOCK',return_value=100.),patch.object(worker.exit,'wait',side_effect=stop),
              patch('worker.Guard.observe',side_effect=lambda *a,**k: next(guard_frames,None)),
              patch('worker.Hotel.observe',
                    side_effect=lambda *a,**k: next(hotel_frames,Seen('希尔伯特旅馆 · 等待手动操作'))),
              patch('worker.Hotel.record'),patch('worker.verified_this_run',return_value=False)):
            win.GetForegroundWindow.return_value=1
            win.IsIconic.return_value=False
            win.IsWindow.return_value=True
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            worker.loop()
        return worker.attack,perform,background

    def test_hold_attack_while_hotel_waits_for_count_or_hp(self):
        from vision import Seen
        attack,perform,background=self.run_battle(
            [Seen('希尔伯特旅馆 · 等待确认击败计数'),
             Seen('希尔伯特旅馆 · 等待确认首领血条'),
             Seen('希尔伯特旅馆 · 等待限时击败目标'),
             Seen('希尔伯特旅馆 · 按键提示 · 右键化解','guard',(10,20))],
            [('战斗中',(),''),('战斗中',(),''),('战斗中',(),''),
             ('按键提示 · 右键化解',(10,20),'guard')])
        self.assertEqual(attack.update.call_count,4)
        self.assertEqual(perform.call_args.args[1],'guard')
        self.assertTrue(perform.call_args.args[3]['holding_attack'])
        background.assert_not_called()

    def test_hold_attack_stops_when_count_is_complete_or_room_proof_is_lost(self):
        from vision import Seen
        attack,perform,background=self.run_battle(
            [Seen('希尔伯特旅馆 · 等待确认击败计数'),
             Seen('希尔伯特旅馆 · 击败 3/3 · 已完成'),
             Seen('希尔伯特旅馆 · 请先显示旅馆房间进度')],
            [('战斗中',(),''),('战斗中',(),''),('战斗中',(),'')])
        self.assertEqual(attack.update.call_count,1)
        perform.assert_not_called()
        background.assert_not_called()
