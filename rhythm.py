"""节奏分析引擎。

把系统声音切成 ~21ms 的频率块，算出两路驱动量：
1. level —— 短时响度（经过滚动分位数自适应校准，不受音量大小影响）
2. beat  —— 低频（35~180Hz，底鼓/贝斯）能量的突增，即"节拍脉冲"

两者加权后映射到 [floor_strength, ceiling_strength]，再做快升慢降的平滑，
保证感觉是"跟着鼓点在起伏"，而不是抖动或迟钝。

实现有两套，接口完全一致：
- rhythm_core（Rust 编译的扩展）：默认走这条，逐块计算全在原生代码里
- numpy 版本：扩展没编译好时自动回退，功能一模一样
"""

from __future__ import annotations

import math
from bisect import bisect_left, insort
from collections import deque
from dataclasses import dataclass

import numpy as np

try:                                    # Rust 内核（可选）
    import rhythm_core as _rust
except Exception:                       # 没编译 / 架构不对 / 缺依赖
    _rust = None


@dataclass
class RhythmConfig:
    samplerate: int = 48000
    block: int = 1024

    floor_strength: int = 20        # 强度下限
    ceiling_strength: int = 80      # 强度上限（硬顶）
    idle_strength: int = 0          # 音乐停止 / 静音时的强度

    sensitivity: float = 1.0        # 节拍灵敏度，越大越容易判定为节拍
    beat_gain: float = 0.35         # 节拍在驱动量中的占比，0.5 以上会更有"打击感"
    attack: float = 0.55            # 上升平滑系数（越大反应越快）
    release: float = 0.12           # 回落平滑系数（越小回落越缓）
    max_step: int = 16              # 单次更新允许的最大变化量，防止突然惊吓

    silence_db: float = -55.0       # 低于该响度视为静音
    silence_hold: float = 0.6       # 静音持续多久后回到 idle_strength

    beat_decay: float = 0.16        # 节拍脉冲的衰减时间常数（秒）
    beat_refractory: float = 0.11   # 两次节拍的最小间隔（秒）


class RhythmEngine:
    def __init__(self, cfg: RhythmConfig | None = None):
        self.cfg = cfg or RhythmConfig()
        c = self.cfg

        # numpy 版本的准备（Rust 内核在时会跳过，省点启动时间）
        self._window = None
        self._low_mask = None
        if _rust is None:
            self._window = np.hanning(c.block).astype(np.float32)
            freqs = np.fft.rfftfreq(c.block, d=1.0 / c.samplerate)
            self._low_mask = (freqs >= 35.0) & (freqs <= 180.0)

        self._fast: float | None = None     # 低频能量的短时均值（dB）
        self._slow: float | None = None     # 低频能量的长时均值（dB）
        self._hist: deque[float] = deque(maxlen=int(15 * c.samplerate / c.block))
        # 与 _hist 同步的有序副本：分位数从它上面直接取，省掉每块都排序
        self._hist_sorted: list[float] = []

        self._beat_env = 0.0
        self._last_onset = -1e9
        self._value = float(c.floor_strength)
        self._silent_for = 0.0
        self._onsets: deque[float] = deque(maxlen=8)
        self._clock = 0.0
        self._env: deque[float] = deque(maxlen=int(3.5 * c.samplerate / c.block))
        self._next_bpm = 0.9

        self._music_active = True       # False 时强制回落到 idle_strength
        self.level = 0.0                # 0~1 响度
        self.onset = 0.0                # 最近一次节拍强度 0~1
        self.bpm = 0.0
        self.db = -90.0
        self.silent = True

        # Rust 内核
        self._core = None
        self._tuning: tuple | None = None
        if _rust is not None:
            try:
                self._core = _rust.Core(
                    float(c.samplerate), c.block, float(c.floor_strength),
                    float(c.ceiling_strength), float(c.idle_strength),
                    c.sensitivity, c.beat_gain, c.attack, c.release,
                    float(c.max_step), c.silence_db, c.silence_hold,
                    c.beat_decay, c.beat_refractory)
                self._sync_tuning()
            except Exception:
                self._core = None

    # ------------------------------------------------------------------ 后端
    @property
    def backend(self) -> str:
        return "rust" if self._core is not None else "numpy"

    @property
    def music_active(self) -> bool:
        return self._music_active

    @music_active.setter
    def music_active(self, value: bool) -> None:
        self._music_active = bool(value)
        if self._core is not None:
            self._core.music_active = bool(value)

    def _sync_tuning(self) -> None:
        c = self.cfg
        tuning = (c.sensitivity, c.beat_gain, float(c.ceiling_strength),
                  float(c.floor_strength), float(c.max_step), c.attack, c.release)
        self._tuning = tuning
        self._core.set_tuning(*tuning)

    # ------------------------------------------------------------------ 分析
    def update(self, block, dt: float | None = None) -> None:
        if self._core is None:
            self._update_numpy(block, dt)
            return

        c = self.cfg
        tuning = (c.sensitivity, c.beat_gain, float(c.ceiling_strength),
                  float(c.floor_strength), float(c.max_step), c.attack, c.release)
        if tuning != self._tuning:          # 界面滑杆改了就同步下去
            self._tuning = tuning
            self._core.set_tuning(*tuning)

        # 传 float32 的裸字节，省掉逐元素跨语言转换
        x = block if isinstance(block, np.ndarray) else np.asarray(block, dtype=np.float32)
        if (x.dtype != np.float32 or x.ndim != 1 or x.size != c.block
                or not x.flags["C_CONTIGUOUS"]):
            x = np.ascontiguousarray(np.ravel(x), dtype=np.float32)
            if x.size < c.block:
                x = np.pad(x, (0, c.block - x.size))
            elif x.size > c.block:
                x = x[:c.block]

        try:
            out = self._core.update(x.tobytes(), dt)
        except Exception:                    # 内核出问题就退回 numpy，别让声音断掉
            self._core = None
            self._update_numpy(block, dt)
            return

        intensity, level, onset, bpm, db, silent, value = out
        self.level = level
        self.onset = onset
        self.bpm = bpm
        self.db = db
        self.silent = bool(silent)
        self._value = value

    def _update_numpy(self, block: np.ndarray, dt: float | None = None) -> None:
        c = self.cfg
        if self._window is None:
            self._window = np.hanning(c.block).astype(np.float32)
            freqs = np.fft.rfftfreq(c.block, d=1.0 / c.samplerate)
            self._low_mask = (freqs >= 35.0) & (freqs <= 180.0)

        dt = c.block / c.samplerate if dt is None else dt
        self._clock += dt

        x = np.asarray(block, dtype=np.float32).ravel()
        if x.size < c.block:
            x = np.pad(x, (0, c.block - x.size))
        elif x.size > c.block:
            x = x[: c.block]

        # 响度
        rms = float(np.sqrt(np.mean(x * x) + 1e-12))
        self.db = 20.0 * math.log10(rms + 1e-8)
        self.silent = self.db < c.silence_db
        self._silent_for = 0.0 if not self.silent else self._silent_for + dt
        self._push_hist(self.db)

        # 频谱
        mag = np.abs(np.fft.rfft(x * self._window))
        low_db = 20.0 * math.log10(float(mag[self._low_mask].mean()) + 1e-9)

        if self._fast is None:
            self._fast = self._slow = low_db
        else:
            self._fast += (low_db - self._fast) * 0.35
            self._slow += (low_db - self._slow) * 0.02

        # 节拍检测：低频能量相对长时均值突然抬升
        delta = low_db - self._slow
        threshold = 6.0 / max(c.sensitivity, 0.2)
        self._env.append(max(0.0, delta) / 12.0)

        # 已知节拍速度时把最小间隔放到半拍，避免踩镲被当成鼓点连续触发
        refractory = c.beat_refractory
        if self.bpm:
            refractory = max(refractory, min(0.5 * 60.0 / self.bpm, 0.25))

        if (delta > threshold
                and self._clock - self._last_onset > refractory
                and low_db > c.silence_db + 6.0):
            self._last_onset = self._clock
            self.onset = min(1.0, delta / 12.0)
            self._beat_env = max(self._beat_env, self.onset)
            self._onsets.append(self._clock)
        else:
            self.onset = 0.0

        if self._clock >= self._next_bpm:
            self._estimate_bpm()
            self._next_bpm = self._clock + 0.9

        # 节拍脉冲衰减
        self._beat_env *= math.exp(-dt / max(c.beat_decay, 1e-3))
        if self._silent_for > 1.5:                  # 长时间静音就把 BPM 归零，HUD 不留旧值
            self.bpm = 0.0
            self._env.clear()
        if self.silent:
            self._beat_env *= 0.5

        # 响度归一化（滚动分位数，自适应不同曲目的音量）
        self.level = self._normalize(self.db)

        # 目标强度
        drive = (1.0 - c.beat_gain) * self.level + c.beat_gain * self._beat_env
        target = c.floor_strength + (c.ceiling_strength - c.floor_strength) * drive

        if (not self._music_active) or self._silent_for > c.silence_hold:
            target = float(c.idle_strength)

        # 快升慢降 + 变化率限制
        alpha = c.attack if target > self._value else c.release
        nxt = self._value + (target - self._value) * alpha
        step = nxt - self._value
        if abs(step) > c.max_step:
            nxt = self._value + math.copysign(c.max_step, step)

        self._value = float(np.clip(nxt, 0.0, c.ceiling_strength))

    def _push_hist(self, db: float) -> None:
        """把响度塞进滚动窗口，同时维护一份有序副本。"""
        cap = self._hist.maxlen
        if cap is not None and len(self._hist) >= cap:
            old = self._hist[0]
            i = bisect_left(self._hist_sorted, old)
            if i < len(self._hist_sorted) and self._hist_sorted[i] == old:
                del self._hist_sorted[i]
        self._hist.append(db)
        insort(self._hist_sorted, db)

    @staticmethod
    def _percentile(sorted_vals: list, q: float) -> float:
        """在已排序的列表上取分位数（与 numpy.percentile 的线性插值一致）。"""
        n = len(sorted_vals)
        if n == 0:
            return 0.0
        if n == 1:
            return sorted_vals[0]
        idx = (n - 1) * q / 100.0
        lo = int(math.floor(idx))
        hi = min(lo + 1, n - 1)
        return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)

    def _normalize(self, db: float) -> float:
        c = self.cfg
        if len(self._hist) >= 8:
            lo = self._percentile(self._hist_sorted, 20.0)
            hi = self._percentile(self._hist_sorted, 92.0)
        else:
            lo, hi = c.silence_db, c.silence_db + 28.0
        if hi - lo < 5.0:                       # 音量几乎恒定（电子乐/压缩很重的歌）
            hi, lo = hi, hi - 18.0
        n = (db - lo) / (hi - lo)
        return min(max(n, 0.0), 1.0) ** 1.15

    def _estimate_bpm(self) -> None:
        """用节拍强度包络的自相关估计 BPM —— 比"数相邻间隔"稳，踩镲/切音不会带偏。"""
        env = np.array(self._env, dtype=np.float64)
        if env.size < 40 or float(env.std()) < 1e-4:
            return
        a = env - env.mean()
        ac = np.correlate(a, a, mode="full")[a.size - 1:]
        if ac[0] <= 0:
            return
        ac /= ac[0]

        bps = self.cfg.samplerate / self.cfg.block
        lo = max(2, int(bps * 60.0 / 190.0))
        hi = min(ac.size - 1, int(bps * 60.0 / 55.0))
        if hi <= lo:
            return
        lag = lo + int(np.argmax(ac[lo:hi]))
        if ac[lag] < 0.22:
            return

        bpm = 60.0 * bps / lag
        if bpm < 70.0:
            bpm *= 2.0
        elif bpm > 185.0:
            bpm /= 2.0
        self.bpm = bpm if not self.bpm else self.bpm * 0.7 + bpm * 0.3

    # ------------------------------------------------------------------ 输出
    @property
    def intensity(self) -> int:
        return int(round(self._value))

    @property
    def ratio(self) -> float:
        span = max(self.cfg.ceiling_strength - self.cfg.floor_strength, 1)
        return float(np.clip((self._value - self.cfg.floor_strength) / span, 0.0, 1.0))
