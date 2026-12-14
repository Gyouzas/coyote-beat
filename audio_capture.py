"""系统声音回环采集（WASAPI loopback）。

抓的是"扬声器正在播放的声音"，所以不需要任何虚拟声卡、也不需要改系统播放设备。
音乐暂停时读到的是纯静音，由 RhythmEngine 判定为静音并回落强度。
"""

from __future__ import annotations

import queue
import threading
import time
from typing import List, Optional

import numpy as np

# 注意：soundcard 在导入时会把当前线程的 COM 设为 MTA。GUI 主线程需要 STA
# （Qt 和音量接口都依赖），所以这里只在采集线程里懒加载，不在模块顶层 import。
_sc = None


def _soundcard():
    global _sc
    if _sc is None:
        import soundcard as soundcard_module
        _sc = soundcard_module
    return _sc


class LoopbackCapture:
    def __init__(self, samplerate: int = 48000, block: int = 1024,
                 device_name: Optional[str] = None, max_queue: int = 64):
        self.samplerate = samplerate
        self.block = block
        self.device_name = device_name
        self.frames: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=max_queue)
        self.running = False
        self.last_error: Optional[str] = None
        self.device_label = ""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ---------------------------------------------------------------- 生命周期
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="loopback", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    # -------------------------------------------------------------------- 内部
    def _pick_device(self, sc):
        if self.device_name:
            key = self.device_name.lower()
            for spk in sc.all_speakers():
                if key in spk.name.lower():
                    return spk
        return sc.default_speaker()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                sc = _soundcard()
                speaker = self._pick_device(sc)
                mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
                with mic.recorder(samplerate=self.samplerate, channels=2,
                                  blocksize=self.block) as rec:
                    self.device_label = str(speaker.name)
                    self.running = True
                    self.last_error = None
                    while not self._stop.is_set():
                        data = rec.record(numframes=self.block)
                        mono = data.mean(axis=1) if data.ndim > 1 else data
                        self._push(mono.astype(np.float32))
            except Exception as exc:                    # 设备被拔、被独占、被切默认输出
                self.running = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                if self._stop.wait(1.5):
                    return

    def _push(self, block: np.ndarray) -> None:
        try:
            self.frames.put_nowait(block)
        except queue.Full:                              # 处理慢了就丢最旧的，保证实时性
            try:
                self.frames.get_nowait()
            except queue.Empty:
                pass
            try:
                self.frames.put_nowait(block)
            except queue.Full:
                pass

    # -------------------------------------------------------------------- 消费
    def drain(self, limit: int = 40) -> List[np.ndarray]:
        out: List[np.ndarray] = []
        while len(out) < limit:
            try:
                out.append(self.frames.get_nowait())
            except queue.Empty:
                break
        return out

    def wait_ready(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.running:
                return True
            time.sleep(0.05)
        return self.running
