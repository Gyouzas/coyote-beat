"""后台引擎桥。

界面是主线程的 Qt 事件循环，采集/节奏分析/设备通信要一直跑，所以放进
独立线程里的 asyncio 循环，两边只通过 Qt 信号（线程安全，自动排队）和
run_coroutine_threadsafe 交互。
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QObject, Signal

from audio_capture import LoopbackCapture
from coyote_link import CoyoteLink
from demo_audio import DemoTrack
from rhythm import RhythmConfig, RhythmEngine

if TYPE_CHECKING:                    # 仅类型标注用，真正导入放到引擎线程里
    import smtc


class MockLink:
    """预览模式：不走真实扫码流程，delay 秒后假装连上，用来单独看界面。"""

    def __init__(self, on_qr, on_status, on_connected, delay: float = 2.5):
        self.on_qr, self.on_status, self.on_connected = on_qr, on_status, on_connected
        self.delay = delay
        self.connected = False
        self.last_error = None

    async def start(self) -> None:
        self.on_qr("ws://192.168.1.100:5678/preview-mode")
        self.on_status("预览模式：未连接真实设备")
        asyncio.create_task(self._connect())

    async def _connect(self) -> None:
        await asyncio.sleep(self.delay)
        self.connected = True
        self.on_connected(True)

    async def set_strength(self, value: int) -> None:
        await asyncio.sleep(0)

    async def close(self) -> None:
        self.connected = False


class EngineBridge(QObject):
    qrReady = Signal(str)                  # 连接地址
    connectedChanged = Signal(bool)
    trackUpdated = Signal(dict)
    levelUpdated = Signal(int, float, float)   # 强度 / 比例 / BPM
    notice = Signal(str)
    failed = Signal(str)

    def __init__(self, port: int = 5678, host_ip: Optional[str] = None,
                 source: str = "smtc", mock: bool = False, mock_delay: float = 2.5):
        super().__init__()
        self.port = port
        self.host_ip = host_ip
        self.source = {"smtc": "netease", "any": "all"}.get(source, source)
        self._source_dirty = False
        self.mock = mock
        self.mock_delay = mock_delay

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._engine: Optional[RhythmEngine] = None
        self._watcher: Optional[smtc.MediaWatcher] = None
        self._link = None
        self._stop = threading.Event()
        self._last_track: Optional[tuple] = None

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> None:
        self._thread = threading.Thread(target=self._thread_main, name="engine", daemon=True)
        self._thread.start()

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._pipeline())
        except Exception as exc:                     # 后台崩了要让界面知道
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                loop.close()

    def shutdown(self) -> None:
        """退出时先停流水线，等它把强度归零、断开连接后再走（最多等 2 秒）。"""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _submit(self, coro) -> None:
        if self._loop is not None and not self._loop.is_closed():
            asyncio.run_coroutine_threadsafe(coro, self._loop)

    # ------------------------------------------------------------------ 界面指令
    def media(self, action: str) -> None:
        self._submit(self._do_media(action))

    async def _do_media(self, action: str) -> None:
        if self._watcher is None:
            return
        ok = await self._watcher.command(action)
        if not ok:
            self.notice.emit("网易云没有响应该操作")

    def seek(self, seconds: float) -> None:
        self._submit(self._do_seek(seconds))

    async def _do_seek(self, seconds: float) -> None:
        if self._watcher is not None and not await self._watcher.seek(seconds):
            self.notice.emit("这首歌不支持拖动进度")

    def set_param(self, name: str, value: float) -> None:
        if self._engine is not None:
            setattr(self._engine.cfg, name, value)

    def set_source(self, kind: str) -> None:
        """切换"听谁的"：netease / browser / all。引擎线程下一轮会重建会话监听。"""
        if kind == self.source:
            return
        self.source = kind
        self._source_dirty = True

    # ------------------------------------------------------------------ 主流水线
    async def _pipeline(self) -> None:
        # 注意：winrt 会在导入时把当前线程的 COM 设为 MTA，所以只能在引擎线程里导入，
        # 否则主线程的 Qt（需要 STA）会跟它打架，音量接口也会失效。
        import smtc

        cfg = RhythmConfig()
        engine = RhythmEngine(cfg)
        self._engine = engine

        demo = DemoTrack(cfg.samplerate, cfg.block) if self.mock else None
        capture = None
        if demo is None:
            capture = LoopbackCapture(cfg.samplerate, cfg.block)
            capture.start()

        if self.mock:
            link = MockLink(self.qrReady.emit, self.notice.emit,
                            self.connectedChanged.emit, delay=self.mock_delay)
        else:
            link = CoyoteLink(port=self.port, host_ip=self.host_ip,
                              on_qr=self.qrReady.emit,
                              on_status=lambda msg: self.notice.emit(msg),
                              on_connected=self.connectedChanged.emit)
        self._link = link
        await link.start()

        keywords = {
            "netease": smtc.NETEASE_KEYWORDS,
            "browser": smtc.BROWSER_KEYWORDS,
            "all": smtc.ALL_KEYWORDS,
        }
        if not self.mock:
            self._watcher = smtc.MediaWatcher(
                keywords.get(self.source, smtc.NETEASE_KEYWORDS))

        loop = asyncio.get_running_loop()
        next_media = 0.0
        next_level = 0.0
        mock_pos = 0.0

        try:
            while not self._stop.is_set():
                tick = loop.time()

                if self._source_dirty and not self.mock:
                    self._source_dirty = False
                    self._watcher = smtc.MediaWatcher(
                        keywords.get(self.source, smtc.NETEASE_KEYWORDS))
                    next_media = 0.0
                elif self.mock:
                    self._source_dirty = False

                blocks = demo.take(1) if demo is not None else capture.drain(48)
                for block in blocks:
                    engine.update(block)

                if self.mock:
                    mock_pos += 0.02
                    self._emit_track({
                        "playing": True, "found": True,
                        "title": "演示曲目（128 BPM）", "artist": "内置音轨",
                        "album": "预览模式", "position": mock_pos % 214, "duration": 214.0,
                        "art": None,
                    })
                elif self._watcher is not None and tick >= next_media:
                    state = await self._watcher.poll()
                    engine.music_active = state.playing
                    self._emit_track(state.as_dict())
                    next_media = tick + 0.5

                await link.set_strength(engine.intensity)

                if tick >= next_level:
                    self.levelUpdated.emit(engine.intensity, engine.ratio, engine.bpm)
                    next_level = tick + 0.05

                await asyncio.sleep(0.02)
        finally:
            # 退出前一定先把强度归零再断开，别把设备挂在半路
            try:
                await link.close()
            except Exception:
                pass
            if capture is not None:
                capture.stop()

    def _emit_track(self, payload: dict) -> None:
        """位置每 0.5 秒变一次，但标题/封面没变时不必重建界面，这里只判重关键字段。"""
        key = (payload.get("title"), payload.get("artist"), payload.get("playing"),
               payload.get("duration"), id(payload.get("art")))
        self.trackUpdated.emit(payload)
        self._last_track = key

