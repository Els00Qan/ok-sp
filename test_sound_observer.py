"""SoundObserver 的离线观察统计测试，不采集设备、不写文件、不发键。"""
import unittest

import numpy as np

from sound_observer import SoundObserver

RATE = 48000


def silence(seconds):
    return np.zeros(int(RATE * seconds), dtype=np.float32)


def pulse(seconds=0.02, amplitude=0.9):
    t = np.arange(int(RATE * seconds), dtype=np.float32) / RATE
    return (amplitude * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)


class SoundObserverTests(unittest.TestCase):
    def test_hit_aligns_peak_with_visual_mark(self):
        observer = SoundObserver()
        observer.start(1234)
        observer.mark("guard")
        observer.feed(np.concatenate([silence(0.10), pulse()]), RATE)
        text = observer.summary()
        self.assertIn("命中 1 次", text)
        self.assertIn("漏报 0 次", text)
        self.assertIn("误报候选 0 次", text)
        self.assertIn("观察中（PID=1234）", text)
        self.assertIn("不发键", text)

    def test_peak_without_mark_is_false_positive_candidate(self):
        observer = SoundObserver()
        observer.start(1)
        observer.feed(pulse(), RATE)
        text = observer.summary()
        self.assertIn("峰值事件：1 次", text)
        self.assertIn("误报候选 1 次", text)
        self.assertIn("命中 0 次", text)

    def test_mark_without_peak_is_miss(self):
        observer = SoundObserver()
        observer.start(1)
        observer.mark("dodge")
        observer.feed(silence(0.50), RATE)
        text = observer.summary()
        self.assertIn("漏报 1 次", text)
        self.assertIn("闪避(dodge)：提示 1 次，命中 0 次，漏报 1 次", text)

    def test_peak_outside_window_is_miss_and_false_positive(self):
        observer = SoundObserver()
        observer.start(1)
        observer.mark("guard")
        observer.feed(silence(0.50), RATE)
        observer.feed(pulse(), RATE)
        text = observer.summary()
        self.assertIn("命中 0 次", text)
        self.assertIn("误报候选 1 次", text)
        self.assertIn("漏报 1 次", text)

    def test_sample_shortage_hint_clears_with_enough_marks_and_audio(self):
        observer = SoundObserver()
        self.assertIn("样本不足", observer.summary())
        observer.start(1)
        for _ in range(5):
            observer.mark("guard")
            # Peak near the start of each 0.52 s chunk; trailing silence re-arms.
            observer.feed(
                np.concatenate([silence(0.20), pulse(), silence(0.30)]), RATE
            )
        text = observer.summary()
        self.assertIn("命中 5 次", text)
        self.assertIn("漏报 0 次", text)
        self.assertNotIn("样本不足", text)

    def test_accepts_stereo_and_int16_pcm(self):
        mono = np.concatenate([silence(0.10), pulse()])
        stereo = np.column_stack([mono, mono])
        pcm16 = (mono * 32767).astype(np.int16)
        for pcm in (stereo, pcm16):
            with self.subTest(dtype=pcm.dtype, shape=pcm.shape):
                observer = SoundObserver()
                observer.start(1)
                observer.mark("guard")
                observer.feed(pcm, RATE)
                self.assertIn("命中 1 次", observer.summary())

    def test_stop_keeps_stats_and_ignores_later_feed_or_mark(self):
        observer = SoundObserver()
        observer.start(1)
        observer.mark("guard")
        observer.feed(silence(0.50), RATE)
        observer.stop()
        before = observer.summary()
        observer.feed(pulse(), RATE)
        observer.mark("guard")
        after = observer.summary()
        self.assertIn("已停止", after)
        self.assertIn("峰值事件：0 次", after)
        self.assertEqual(before.count("漏报 1 次"), after.count("漏报 1 次"))
        self.assertFalse(observer.running)
        observer.start(2)
        self.assertIn("视觉提示：0 次", observer.summary())
        self.assertEqual(observer.pid, 2)

    def test_invalid_inputs_are_rejected(self):
        observer = SoundObserver()
        for pid in (0, -1):
            with self.assertRaises(ValueError):
                observer.start(pid)
        for pid in (True, "123", 1.5):
            with self.assertRaises(TypeError):
                observer.start(pid)
        with self.assertRaises(ValueError):
            observer.mark("attack")
        with self.assertRaises(ValueError):
            observer.mark(None)
        for rate in (0, -48000, float("nan")):
            with self.assertRaises(ValueError):
                observer.feed(pulse(), rate)
        with self.assertRaises(TypeError):
            observer.feed(pulse(), "48000")
        with self.assertRaises(ValueError):
            observer.feed(None, RATE)
        with self.assertRaises(ValueError):
            SoundObserver(align_window=0)
        with self.assertRaises(ValueError):
            SoundObserver(threshold=1.5)


if __name__ == "__main__":
    unittest.main()
