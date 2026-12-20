"""仅观察游戏进程音频的统计组件。

采集由 ``game_loopback.capture`` 负责，使用
Windows WASAPI Process Loopback 只采集指定游戏 PID，并将单声道 PCM 交给
``feed()``。本模块不打开音频设备、不读写音频文件、不发送按键。
"""

from __future__ import annotations

import math
import threading

import numpy as np

__all__ = ["SoundObserver"]


class SoundObserver:
    """把音频峰值事件与画面提示时间对齐，只做观察统计。"""

    ACTIONS = ("guard", "dodge")
    ALIGN_WINDOW_S = 0.35
    PEAK_THRESHOLD = 0.20
    RELEASE_RATIO = 0.55
    FRAME_S = 0.010
    HOP_S = 0.005
    MIN_PEAK_GAP_S = 0.08
    MIN_MARKS = 5
    MIN_AUDIO_S = 2.0

    def __init__(self, *, align_window=ALIGN_WINDOW_S, threshold=PEAK_THRESHOLD):
        self._align_window = float(align_window)
        self._threshold = float(threshold)
        if not (math.isfinite(self._align_window) and self._align_window > 0):
            raise ValueError("align_window 必须是正数")
        if not (math.isfinite(self._threshold) and 0 < self._threshold <= 1):
            raise ValueError("threshold 必须在 (0, 1] 内")
        self._lock = threading.RLock()
        self._pid = None
        self._running = False
        self._stopped = False
        self._reset_locked()

    @property
    def pid(self):
        with self._lock:
            return self._pid

    @property
    def running(self):
        with self._lock:
            return self._running

    def _reset_locked(self):
        self._marks = []
        self._peaks = []
        self._audio_seconds = 0.0
        self._armed = True
        self._last_peak = -math.inf

    def start(self, pid: int):
        """开始一次观察；采集线程随后把目标 PID 的 PCM 喂给 feed()。"""
        if isinstance(pid, bool) or not isinstance(pid, (int, np.integer)):
            raise TypeError("pid 必须是正整数")
        pid = int(pid)
        if pid <= 0:
            raise ValueError("pid 必须是正整数")
        with self._lock:
            self._reset_locked()
            self._pid = pid
            self._running = True
            self._stopped = False

    def stop(self):
        """停止观察；保留已有统计供 summary() 查看。"""
        with self._lock:
            self._running = False
            self._stopped = True

    def mark(self, action: str):
        """记录 guard/dodge 画面提示出现的时刻（当前音频流时间）。"""
        if not isinstance(action, str):
            raise ValueError("action 仅支持 guard 或 dodge")
        move = action.strip().lower()
        if move not in self.ACTIONS:
            raise ValueError("action 仅支持 guard 或 dodge")
        with self._lock:
            if self._stopped:
                return
            self._marks.append((self._audio_seconds, move))

    @staticmethod
    def _sample_rate(value):
        if isinstance(value, bool) or not isinstance(
            value, (int, float, np.integer, np.floating)
        ):
            raise TypeError("sample_rate 必须是正数")
        rate = float(value)
        if not (math.isfinite(rate) and rate > 0):
            raise ValueError("sample_rate 必须是正数")
        return rate

    @staticmethod
    def _mono(pcm):
        if pcm is None:
            raise ValueError("pcm 不能为空")
        if isinstance(pcm, (bytes, bytearray, memoryview)):
            raw = bytes(pcm)
            arr = np.frombuffer(
                raw,
                dtype=np.float32 if len(raw) % 4 == 0 else np.int16,
            )
        else:
            arr = np.asarray(pcm)
        if arr.size == 0:
            return np.zeros(0, dtype=np.float32)
        if arr.dtype.kind in "iu":
            info = np.iinfo(arr.dtype)
            scale = float(max(abs(info.min), info.max))
            arr = arr.astype(np.float32) / scale
        elif arr.dtype.kind == "b":
            arr = arr.astype(np.float32)
        elif arr.dtype.kind == "f":
            arr = arr.astype(np.float32, copy=False)
        else:
            raise TypeError("pcm 必须是数值数组")
        if arr.ndim > 1:
            if arr.shape[0] <= 8 and arr.shape[1] > arr.shape[0]:
                arr = arr.mean(axis=0)
            else:
                arr = arr.mean(axis=1)
        arr = np.nan_to_num(arr.reshape(-1), nan=0.0, posinf=1.0, neginf=-1.0)
        return arr

    def feed(self, pcm, sample_rate):
        """喂入外部采集的单声道/立体声 PCM；不保存原始音频。"""
        rate = self._sample_rate(sample_rate)
        mono = self._mono(pcm)
        with self._lock:
            if self._stopped or mono.size == 0:
                return
            started = self._audio_seconds
            frame = max(1, int(round(rate * self.FRAME_S)))
            hop = max(1, int(round(rate * self.HOP_S)))
            release = self._threshold * self.RELEASE_RATIO
            for offset in range(0, mono.size, hop):
                segment = mono[offset : offset + frame]
                peak_at = int(np.argmax(np.abs(segment)))
                level = float(abs(segment[peak_at]))
                when = started + (offset + peak_at) / rate
                if level >= self._threshold:
                    if self._armed:
                        self._armed = False
                        if when - self._last_peak >= self.MIN_PEAK_GAP_S:
                            self._peaks.append(when)
                            self._last_peak = when
                elif level < release:
                    self._armed = True
            self._audio_seconds = started + mono.size / rate

    def _stats(self):
        pairs = []
        for mark_index, (mark_at, _action) in enumerate(self._marks):
            for peak_index, peak_at in enumerate(self._peaks):
                delta = abs(peak_at - mark_at)
                if delta <= self._align_window + 1e-9:
                    pairs.append((delta, mark_index, peak_index))
        pairs.sort()
        mark_hit = [False] * len(self._marks)
        peak_used = [False] * len(self._peaks)
        for _delta, mark_index, peak_index in pairs:
            if not mark_hit[mark_index] and not peak_used[peak_index]:
                mark_hit[mark_index] = True
                peak_used[peak_index] = True
        per_action = {action: [0, 0] for action in self.ACTIONS}
        for (mark_at, action), hit in zip(self._marks, mark_hit):
            per_action[action][0] += 1
            if hit:
                per_action[action][1] += 1
        hits = sum(mark_hit)
        return {
            "peaks": len(self._peaks),
            "marks": len(self._marks),
            "hits": hits,
            "misses": len(self._marks) - hits,
            "false_positives": len(self._peaks) - sum(peak_used),
            "per_action": per_action,
            "audio_seconds": self._audio_seconds,
        }

    def summary(self) -> str:
        """返回中文统计；样本不足时明确提示。"""
        with self._lock:
            stats = self._stats()
            pid = self._pid
            if self._running:
                state = f"观察中（PID={pid}）"
            elif self._stopped:
                state = "已停止"
            else:
                state = "未启动"
            enough = (
                stats["marks"] >= self.MIN_MARKS
                and stats["audio_seconds"] >= self.MIN_AUDIO_S
            )
        lines = [
            "音频观察（仅记录，不发键）",
            f"状态：{state}",
            (
                f"音频时长：{stats['audio_seconds']:.2f} 秒；"
                f"峰值事件：{stats['peaks']} 次；视觉提示：{stats['marks']} 次"
            ),
            (
                f"统计：命中 {stats['hits']} 次，"
                f"误报候选 {stats['false_positives']} 次，"
                f"漏报 {stats['misses']} 次"
            ),
        ]
        for action, label in (("guard", "化解"), ("dodge", "闪避")):
            total, hit = stats["per_action"][action]
            lines.append(
                f"{label}({action})：提示 {total} 次，命中 {hit} 次，漏报 {total - hit} 次"
            )
        lines.append(f"对齐窗口：±{self._align_window * 1000:.0f} 毫秒")
        if not enough:
            lines.append(
                f"样本不足：至少需要 {self.MIN_MARKS} 次提示和 "
                f"{self.MIN_AUDIO_S:.0f} 秒音频，当前结论仅供参考"
            )
        return "\n".join(lines)
