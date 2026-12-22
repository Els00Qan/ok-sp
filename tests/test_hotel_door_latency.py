"""Slow door OCR may move only after a fresh same_door_view check passes."""
import unittest
from unittest.mock import patch

import numpy as np

from actions import DEFAULTS
from vision import Seen
from worker import Worker


class HotelDoorLatency(unittest.TestCase):
    def run_door(self, latency, same_view):
        worker = Worker()
        worker.configure(dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True,
                              hotel_claim=False, assume_combat=True, background=True), True)
        checks = []

        def observe(hotel, *args):
            hotel.stage = 'doors'
            hotel.route.floor = 9
            checks.append(latency)
            clock.return_value += latency
            return Seen('希尔伯特旅馆 · 对准普通战斗门', 'turn_left', (938, 600))

        with (patch('worker.Capture') as cam, patch('worker.Vision'),
              patch('worker.w') as win, patch('worker.is_game', return_value=True),
              patch('worker.locate', return_value=1),
              patch('worker.read_only', return_value=False),
              patch('worker.CLOCK', return_value=1.) as clock,
              patch('worker.Guard.observe', return_value=None),
              patch('worker.Hotel.observe', observe), patch('worker.Hotel.record'),
              patch('worker.same_door_view', return_value=same_view) as same,
              patch('worker.perform') as front,
              patch('worker.background_input', return_value=True) as back,
              patch.object(worker.exit, 'wait',
                           side_effect=lambda _: back.called or len(checks) >= 2)):
            win.GetForegroundWindow.return_value = 2
            win.IsWindow.return_value = True
            win.IsIconic.return_value = False
            cam.return_value.grab.return_value = np.zeros((720, 1280, 3), np.uint8)
            worker.loop()
        return worker, front, back, same

    def test_diagnostic_delays_need_fresh_same_door_view(self):
        for delay in (.828, .89, 1.094):
            with self.subTest(delay=delay, same_view=True):
                worker, front, back, same = self.run_door(delay, True)
                self.assertTrue(same.called)
                back.assert_called_once()
                front.assert_not_called()
                self.assertEqual(back.call_args.args[1], 'turn_left')
            with self.subTest(delay=delay, same_view=False):
                worker, front, back, same = self.run_door(delay, False)
                front.assert_not_called()
                back.assert_not_called()
                self.assertFalse([r for r in worker.journal.snapshot()
                                  if r['kind'] == 'input'])

    def test_clearly_stale_door_move_is_never_sent(self):
        for same_view in (False, True):
            with self.subTest(same_view=same_view):
                worker, front, back, same = self.run_door(3., same_view)
                front.assert_not_called()
                back.assert_not_called()
                self.assertFalse([r for r in worker.journal.snapshot()
                                  if r['kind'] == 'input'])


if __name__ == '__main__':
    unittest.main()
