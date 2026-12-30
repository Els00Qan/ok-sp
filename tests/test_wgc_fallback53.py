"""Offline checks for #53: WGC failures fall back to RenderFull within backoff."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from screen import Capture, CaptureHealth, CaptureUnavailable, StaleFrame


class Clock:
    def __init__(self, value=1000.):
        self.now = value

    def __call__(self):
        return self.now


def frame(value=40, height=80, width=120):
    return np.full((height, width, 3), value, np.uint8)


class WgcFallback53(unittest.TestCase):
    def make_camera(self, *, validator=True, sticky=False):
        valid = (lambda _: True) if validator else None
        cam = Capture(validator=valid, health=CaptureHealth(),
                      sticky_fallback=sticky)
        wgc, hdr, render = Mock(), Mock(), Mock()
        cam.backends = (('WGC', lambda _: wgc),
                        ('WGC HDR', lambda _: hdr),
                        ('窗口 RenderFull', lambda _: render))
        wgc.get_frame_for_probe.return_value = None
        hdr.get_frame_for_probe.return_value = None
        return cam, wgc, hdr, render

    def patches(self, clock, rect=(0, 0, 120, 80), pid=(1, 123)):
        return (
            patch('screen.time.monotonic', side_effect=clock),
            patch('screen.w.GetClientRect', return_value=rect),
            patch('screen.win32process.GetWindowThreadProcessId',
                  return_value=pid),
            patch('screen.u.GetDpiForWindow', return_value=96),
            patch('screen.wgc_supported', return_value=True),
        )

    def test_wgc_failure_falls_back_to_renderfull_and_logs(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera()
        render.get_frame_for_probe.return_value = frame(40)
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5, self.assertLogs(level='WARNING') as logs:
            out = cam.grab(12)
        np.testing.assert_array_equal(out, frame(40))
        self.assertEqual(cam.method, '窗口 RenderFull')
        self.assertEqual(cam.health.snapshot()['backend'], '窗口 RenderFull')
        wgc.get_frame_for_probe.assert_called_once_with(1.5)
        hdr.get_frame_for_probe.assert_called_once_with(1.5)
        render.get_frame_for_probe.assert_called_once_with(1.5)
        self.assertTrue(any('RenderFull' in line and '回退' in line
                            for line in logs.output))
        cam.close()

    def test_renderfull_in_backoff_is_not_reopened_while_wgc_fails(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera()
        render.get_frame_for_probe.return_value = frame(40)
        cam.backoff['窗口 RenderFull'] = clock.now + 120
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5, patch('screen.logging.warning') as warning:
            with self.assertRaises(CaptureUnavailable):
                cam.grab(12)
        render.get_frame_for_probe.assert_not_called()
        self.assertIsNone(cam.cam)
        self.assertFalse(any('回退' in str(call)
                             for call in warning.call_args_list))

    def test_fallback_diagnostic_is_rate_limited_not_per_frame(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera()
        render.get_frame_for_probe.side_effect = [frame(40), frame(41),
                                                  frame(42), frame(43)]
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5, patch('screen.logging.warning') as warning:
            cam.grab(12)
            fallback_logs = [call for call in warning.call_args_list
                             if '回退' in str(call)]
            self.assertEqual(len(fallback_logs), 1)
            opens = cam.health.snapshot()['opens']
            cam.grab(12)
            self.assertEqual(cam.health.snapshot()['opens'], opens)
            self.assertEqual(len([call for call in warning.call_args_list
                                  if '回退' in str(call)]), 1)
            # Past the preferred retry deadline but inside the notice interval:
            # RenderFull is reopened, yet the diagnostic is not repeated.
            clock.now += 5.
            cam.grab(12)
            self.assertEqual(cam.method, '窗口 RenderFull')
            self.assertEqual(len([call for call in warning.call_args_list
                                  if '回退' in str(call)]), 1)
            clock.now += 40.
            cam.grab(12)
            self.assertEqual(len([call for call in warning.call_args_list
                                  if '回退' in str(call)]), 2)
        cam.close()

    def test_all_backends_in_cooldown_wait_without_reopening_or_log_flood(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera()
        render.get_frame_for_probe.return_value = None
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5, patch('screen.logging.warning') as warning:
            with self.assertRaises(CaptureUnavailable):
                cam.grab(12)
            openings = cam.health.snapshot()['opens']
            calls = (wgc.get_frame_for_probe.call_count,
                     hdr.get_frame_for_probe.call_count,
                     render.get_frame_for_probe.call_count)
            logged = warning.call_count
            self.assertFalse(any('回退' in str(call) for call in warning.call_args_list))
            for _ in range(20):
                clock.now += .04
                with self.assertRaises(CaptureUnavailable):
                    cam.grab(12)
            self.assertEqual(cam.health.snapshot()['opens'], openings)
            self.assertEqual((wgc.get_frame_for_probe.call_count,
                              hdr.get_frame_for_probe.call_count,
                              render.get_frame_for_probe.call_count), calls)
            self.assertEqual(warning.call_count, logged)
            self.assertIsNone(cam.cam)

    def test_renderfull_recovers_after_all_backend_cooldown(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera()
        render.get_frame_for_probe.side_effect = [None, frame(45)]
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5:
            with self.assertRaises(CaptureUnavailable):
                cam.grab(12)
            openings = cam.health.snapshot()['opens']
            clock.now += .5
            with self.assertRaises(CaptureUnavailable):
                cam.grab(12)
            self.assertEqual(cam.health.snapshot()['opens'], openings)
            clock.now += 2.
            out = cam.grab(12)
        np.testing.assert_array_equal(out, frame(45))
        self.assertEqual(cam.method, '窗口 RenderFull')
        self.assertGreater(cam.health.snapshot()['opens'], openings)
        cam.close()

    def test_black_renderfull_frame_is_rejected_without_fallback(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera()
        render.get_frame_for_probe.return_value = np.zeros((80, 120, 3),
                                                           np.uint8)
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5, self.assertLogs(level='WARNING') as logs:
            with self.assertRaises(CaptureUnavailable):
                cam.grab(12)
        self.assertGreaterEqual(
            cam.health.snapshot()['rejected'].get('black', 0), 1)
        self.assertTrue(any('窗口 RenderFull' in line for line in logs.output))
        self.assertIsNone(cam.cam)

    def test_empty_renderfull_is_rejected_and_reported(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera()
        render.get_frame_for_probe.return_value = None
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5, self.assertLogs(level='WARNING') as logs:
            with self.assertRaises(CaptureUnavailable):
                cam.grab(12)
        self.assertGreaterEqual(
            cam.health.snapshot()['rejected'].get('no_frame', 0), 1)
        self.assertTrue(any('窗口 RenderFull' in line and '未返回有效帧' in line
                            for line in logs.output))

    def test_wrong_or_stale_window_after_fallback_is_not_returned(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera()
        valid = Mock(side_effect=[True, False])
        cam.validator = valid
        render.get_frame_for_probe.return_value = frame(50)
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5:
            with self.assertRaises(StaleFrame):
                cam.grab(12)
        render.get_frame_for_probe.assert_called_once_with(1.5)
        self.assertGreaterEqual(
            cam.health.snapshot()['rejected'].get('stale', 0), 1)
        self.assertIsNone(cam.cam)

    def test_healthy_preferred_wgc_does_not_touch_renderfull(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera(validator=False)
        cam.preferred = 'WGC HDR'
        hdr.get_frame_for_probe.return_value = frame(60)
        p1, p2, p3, p4, p5 = self.patches(clock)
        with p1, p2, p3, p4, p5, patch('screen.is_game', return_value=True):
            out = cam.grab(12)
        np.testing.assert_array_equal(out, frame(60))
        self.assertEqual(cam.method, 'WGC HDR')
        hdr.get_frame_for_probe.assert_called_once_with(1.5)
        wgc.get_frame_for_probe.assert_not_called()
        render.get_frame_for_probe.assert_not_called()
        cam.close()


if __name__ == '__main__':
    unittest.main()
