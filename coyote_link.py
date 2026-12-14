"""郊狼（DG-LAB 3.0）连接层：走官方 Socket 协议，用 pydglab-ws 实现。

原理：
    本程序在电脑上起一个 WebSocket 服务端 -> 终端界面打印二维码
    -> 手机 DG-LAB App 扫码绑定 -> App 把强度指令转发给郊狼设备
所以手机和电脑要在同一个局域网里，且 App 需在 4.x 及以上。

对外只有三个动作：start() / set_strength(v) / close()，方便替换成别的实现。
"""

from __future__ import annotations

import asyncio
import socket
import sys
import time
from typing import Optional, Sequence

import qrcode

from pydglab_ws import (
    Channel,
    FeedbackButton,
    RetCode,
    StrengthData,
    StrengthOperationType,
)
from pydglab_ws.server import DGLabWSServer

MAX_HARD_LIMIT = 200          # 协议允许的强度上限
SAFE_CEILING = 80             # 本程序自设的硬顶，任何配置都不会突破


def lan_ip() -> str:
    """取本机在局域网里的地址，二维码里必须用它而不是 127.0.0.1。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def print_qrcode(url: str) -> None:
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    qr.print_ascii(invert=True, out=sys.stdout)


class BaseLink:
    connected = False

    async def start(self) -> None: ...
    async def set_strength(self, value: int) -> None: ...
    async def close(self) -> None: ...
    @property
    def limit(self) -> int:
        return SAFE_CEILING


class NullLink(BaseLink):
    """--no-device 时的空实现：只打印强度，用来先看效果、不接设备。"""

    def __init__(self, verbose: bool = True):
        self.verbose = verbose
        self.connected = True
        self._last = -1

    async def set_strength(self, value: int) -> None:
        if value != self._last and self.verbose:
            print(f"[DryRun] 强度 -> {value}")
        self._last = value


class CoyoteLink(BaseLink):
    def __init__(self, port: int = 5678, host: str = "0.0.0.0",
                 channels: Sequence[Channel] = (Channel.A,),
                 min_interval: float = 0.08, verbose: bool = True,
                 host_ip: Optional[str] = None,
                 on_qr=None, on_status=None, on_connected=None):
        self.host = host
        self.port = port
        self.public_ip = host_ip
        self.on_qr = on_qr
        self.on_status = on_status
        self.on_connected = on_connected
        self.channels = tuple(channels)
        self.min_interval = min_interval
        self.verbose = verbose

        self.url: Optional[str] = None
        self.connected = False
        self.app_limit = SAFE_CEILING      # App 上报的通道强度上限
        self.last_error: Optional[str] = None

        self._server = None
        self._server_ctx = None
        self._client = None
        self._last_send = 0.0
        self._last_value: Optional[int] = None
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------ 启动
    def _say(self, message: str) -> None:
        if self.on_status:
            try:
                self.on_status(message)
            except Exception:
                pass
        elif self.verbose:
            print(message)

    def _notify_connected(self, value: bool) -> None:
        self.connected = value
        if self.on_connected:
            try:
                self.on_connected(value)
            except Exception:
                pass

    async def start(self) -> None:
        self._server_ctx = DGLabWSServer(self.host, self.port, 60)
        self._server = await self._server_ctx.__aenter__()
        self._client = self._server.new_local_client()

        self.url = self._client.get_qrcode(f"ws://{self.public_ip or lan_ip()}:{self.port}")
        if self.on_qr:
            try:
                self.on_qr(self.url)
            except Exception:
                pass
        else:
            print("\n" + "=" * 56)
            print(" 手机打开 DG-LAB App -> Socket 控制 -> 扫描下方二维码")
            print(f" 连接地址：{self.url}")
            print("=" * 56)
            print_qrcode(self.url)
            print("（扫不到请确认手机与电脑同一 WiFi，并允许防火墙放行该端口）\n")

        self._tasks.append(asyncio.create_task(self._bind_forever(), name="bind"))
        self._tasks.append(asyncio.create_task(self._read_forever(), name="read"))

    async def _bind_forever(self) -> None:
        while True:
            try:
                ret = await self._client.bind()
                if ret == RetCode.SUCCESS and not self._client.not_bind():
                    self.last_error = None
                    self._notify_connected(True)
                    self._say(f"已与 App 绑定成功（target={self._client.target_id}）")
                    return
                self._say(f"绑定未完成：{ret}，2 秒后重试…")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._say(f"绑定时出错：{self.last_error}，2 秒后重试…")
            await asyncio.sleep(2.0)

    async def _read_forever(self) -> None:
        """读取 App 上行数据：强度上报、反馈按键、断开通知。"""
        while True:
            try:
                async for data in self._client.data_generator(StrengthData, FeedbackButton):
                    if isinstance(data, StrengthData):
                        self.app_limit = min(getattr(data, "a_limit", 200),
                                             getattr(data, "b_limit", 200))
                    elif isinstance(data, FeedbackButton):
                        self._say(f"App 反馈按键：{data.name}")
                    elif data is RetCode.CLIENT_DISCONNECTED:
                        self._notify_connected(False)
                        self._last_value = None
                        self._say("App 已断开，等待重新扫码…")
                        asyncio.create_task(self._rebind())
                        return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._say(f"读取上行数据出错：{type(exc).__name__}: {exc}")
                await asyncio.sleep(1.0)

    async def _rebind(self) -> None:
        try:
            await self._client.rebind()
            self._notify_connected(True)
            self._say("已重新绑定")
        except Exception:
            self._notify_connected(False)
        self._tasks = [t for t in self._tasks if t.get_name() != "read"]
        self._tasks.append(asyncio.create_task(self._read_forever(), name="read"))

    # ------------------------------------------------------------------ 控制
    async def set_strength(self, value: int) -> None:
        if self._client is None or not self.connected:
            return
        value = max(0, min(int(value), SAFE_CEILING, self.app_limit))
        now = time.monotonic()
        if value == self._last_value or now - self._last_send < self.min_interval:
            return
        self._last_send = now
        self._last_value = value
        for channel in self.channels:
            try:
                await self._client.set_strength(
                    channel, StrengthOperationType.SET_TO, value)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"

    @property
    def limit(self) -> int:
        return min(SAFE_CEILING, self.app_limit)

    async def close(self) -> None:
        try:
            await self.set_strength(0)          # 退出前先归零
        except Exception:
            pass
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if self._server_ctx is not None:
            try:
                await self._server_ctx.__aexit__(None, None, None)
            except Exception:
                pass
