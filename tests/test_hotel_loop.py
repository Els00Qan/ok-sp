"""Hotel loop hand-off from the selection lobby."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import app


def fake_panel(*, total, done):
    p=SimpleNamespace(
        running=True,hotel_active=True,
        hotel_loop_total=total,hotel_loop_done=done,hotel_loop_pending=False,
        hotel_loop_timer=Mock(),hotel_go=Mock(),suite=Mock(),
        toggle_hotel=Mock(),set_hotel_status=Mock(),set_status=Mock(),
        refresh_power=Mock(),note=Mock(),notify_paused=Mock(),
        task_stopped=Mock(),sync_task_awake=Mock())
    return p


class HotelLoopHandoff(unittest.TestCase):
    def test_intermediate_run_counts_and_restarts_from_lobby(self):
        p=fake_panel(total=3,done=0)
        app.Panel.halt(p,'希尔伯特旅馆 · 已退房并返回旅馆大厅选关界面')
        self.assertEqual(p.hotel_loop_done,1)
        self.assertTrue(p.hotel_loop_pending)
        p.hotel_loop_timer.start.assert_called_once_with(1500)
        p.toggle_hotel.assert_called_once_with(automatic=True)
        text=p.set_hotel_status.call_args.args[0]
        self.assertIn('已到选关界面',text)
        self.assertIn('1.5 秒后开始下一轮',text)

    def test_final_run_returns_to_world_and_resets_loop(self):
        p=fake_panel(total=2,done=1)
        app.Panel.halt(p,'希尔伯特旅馆 · 已退房并返回大世界')
        self.assertFalse(p.hotel_loop_pending)
        self.assertEqual((p.hotel_loop_total,p.hotel_loop_done),(0,0))
        text=p.set_hotel_status.call_args.args[0]
        self.assertIn('循环完成 2/2 次',text)
        self.assertIn('已退房返回大世界',text)
        p.hotel_loop_timer.stop.assert_called()

    def test_continue_flag_is_true_only_while_an_intermediate_round_remains(self):
        def remains(total,done):
            return app.Panel._hotel_continue_after(
                SimpleNamespace(hotel_loop_total=total,hotel_loop_done=done))
        self.assertFalse(remains(1,0))
        self.assertTrue(remains(2,0))
        self.assertFalse(remains(2,1))
        self.assertTrue(remains(5,3))
        self.assertFalse(remains(5,4))

    def test_failure_does_not_advance_a_loop(self):
        p=fake_panel(total=3,done=1)
        app.Panel.halt(p,'希尔伯特旅馆 · 第 4 间未确认房间，已停止')
        self.assertFalse(p.hotel_loop_pending)
        self.assertEqual((p.hotel_loop_total,p.hotel_loop_done),(0,0))

if __name__=='__main__':
    unittest.main()
