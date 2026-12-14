"""内置演示音轨：128 BPM 的底鼓 + 踩镲 + 铺底和弦，循环播放。

用途：没有网易云在放歌、或者还没连设备时，先看看强度曲线对不对。
它直接喂给 RhythmEngine，不经过扬声器，不会真的发出声音。
"""

from __future__ import annotations

import numpy as np


class DemoTrack:
    def __init__(self, samplerate: int = 48000, block: int = 1024, bpm: float = 128.0):
        self.sr = samplerate
        self.block = block
        self.beat = 60.0 / bpm
        bars = 4
        length = int(samplerate * self.beat * 4 * bars)
        buf = np.zeros(length, dtype=np.float32)

        # 底鼓：频率从 120Hz 扫到 48Hz，指数衰减
        kick_len = int(samplerate * 0.35)
        t = np.arange(kick_len) / samplerate
        sweep = 48.0 + 72.0 * np.exp(-t / 0.028)
        phase = 2 * np.pi * np.cumsum(sweep) / samplerate
        kick = (np.sin(phase) * np.exp(-t / 0.10)).astype(np.float32)

        # 踩镲：短促白噪
        hat_len = int(samplerate * 0.06)
        rng = np.random.default_rng(7)
        hat = (rng.standard_normal(hat_len) * np.exp(-np.arange(hat_len) / (samplerate * 0.012))
               ).astype(np.float32) * 0.22

        for i in range(bars * 4):
            at = int(i * self.beat * samplerate)
            self._add(buf, kick * 0.9, at)
            self._add(buf, hat, at + int(self.beat * samplerate / 2))
        for i in range(bars * 8):                                   # 八分音符轻踩镲
            at = int(i * self.beat * samplerate / 2)
            self._add(buf, hat * 0.35, at)

        # 铺底和弦：每小节音量不同，制造段落起伏
        for bar in range(bars):
            amp = 0.05 + 0.05 * (bar % 2)
            start = int(bar * 4 * self.beat * samplerate)
            dur = int(4 * self.beat * samplerate)
            tt = np.arange(dur) / samplerate
            pad = np.zeros(dur, dtype=np.float32)
            for f in (110.0, 164.8, 220.0, 277.2):
                pad += np.sin(2 * np.pi * f * tt).astype(np.float32)
            self._add(buf, pad * (amp / 4.0), start)

        peak = float(np.max(np.abs(buf))) or 1.0
        self.buffer = (buf / peak * 0.7).astype(np.float32)
        self._pos = 0

    @staticmethod
    def _add(buf: np.ndarray, chunk: np.ndarray, at: int) -> None:
        end = min(len(buf), at + len(chunk))
        if at < 0 or at >= len(buf):
            return
        buf[at:end] += chunk[: end - at]

    def take(self, count: int = 1) -> list[np.ndarray]:
        out = []
        for _ in range(count):
            end = self._pos + self.block
            if end <= len(self.buffer):
                out.append(self.buffer[self._pos:end])
            else:                                                    # 首尾拼接循环
                head = self.buffer[self._pos:]
                tail = self.buffer[: end - len(self.buffer)]
                out.append(np.concatenate([head, tail]))
            self._pos = end % len(self.buffer)
        return out
