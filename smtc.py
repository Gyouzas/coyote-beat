"""SMTC（System Media Transport Controls）媒体会话读取与控制。

Windows 10/11 会让播放器把"正在播放什么"交给系统，网易云音乐（cloudmusic.exe）
原生支持。通过它我们可以：
    - 判断当前是不是网易云在放、放的是哪首歌
    - 拿到封面、专辑、进度
    - 直接下发 播放/暂停/上一首/下一首/跳转 指令

只读元数据与发送媒体键，不碰音频流；音频由 audio_capture 从回环里取。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Tuple

try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as SessionManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
    )
    from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions
except ImportError:          # pragma: no cover
    SessionManager = None
    PlaybackStatus = None

NETEASE_KEYWORDS: Tuple[str, ...] = ("cloudmusic", "netease", "网易云")
# 浏览器里的哔哩哔哩/YouTube 等：Chromium 系会给每个出声的标签页开一个 SMTC 会话
BROWSER_KEYWORDS: Tuple[str, ...] = ("msedge", "chrome", "firefox", "brave",
                                     "opera", "vivaldi", "bilibili")
ALL_KEYWORDS: Tuple[str, ...] = ()          # 空 = 不筛选，任何播放器都认
MAX_ART_BYTES = 6 * 1024 * 1024


@dataclass
class MediaState:
    playing: bool = False
    title: str = ""
    artist: str = ""
    album: str = ""
    app_id: str = ""
    found: bool = False
    position: float = 0.0
    duration: float = 0.0
    art: Optional[bytes] = field(default=None, repr=False)

    @property
    def label(self) -> str:
        if self.playing:
            return f"{self.title or '未知曲目'}" + (f" - {self.artist}" if self.artist else "")
        return "未在播放"

    def as_dict(self) -> dict:
        return {
            "playing": self.playing,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "found": self.found,
            "position": self.position,
            "duration": self.duration,
            "art": self.art,
        }


async def read_thumbnail(info) -> Optional[bytes]:
    """把 SMTC 提供的封面读成 PNG/JPEG 字节。"""
    try:
        ref = info.thumbnail
        if ref is None:
            return None
        stream = await ref.open_read_async()
        size = int(stream.size)
        if size <= 0 or size > MAX_ART_BYTES:
            return None
        buf = Buffer(size)
        await stream.read_async(buf, size, InputStreamOptions.NONE)
        reader = DataReader.from_buffer(buf)
        data = bytearray(size)
        reader.read_bytes(data)
        return bytes(data)
    except Exception:
        return None


class MediaWatcher:
    """轮询 SMTC。poll() 建议 0.5s 调一次，开销很小。"""

    def __init__(self, keywords: Tuple[str, ...] = NETEASE_KEYWORDS):
        self.keywords = tuple(k.lower() for k in keywords)
        self._mgr = None
        self.sessions: list[str] = []
        self.session = None
        self._art_key: Optional[tuple] = None
        self._art: Optional[bytes] = None

    async def _manager(self):
        if self._mgr is None:
            self._mgr = await SessionManager.request_async()
        return self._mgr

    async def poll(self) -> MediaState:
        if SessionManager is None:
            return MediaState()
        try:
            mgr = await self._manager()
            sessions = list(mgr.get_sessions())
        except Exception:
            self._mgr = None
            return MediaState()

        self.sessions = [s.source_app_user_model_id or "?" for s in sessions]
        chosen = None
        best_state: Optional[MediaState] = None

        for session in sessions:
            app_id = (session.source_app_user_model_id or "").lower()
            if self.keywords and not any(k in app_id for k in self.keywords):
                continue
            state = await self._read(session, app_id)
            if state.playing:
                chosen, best_state = session, state
                break
            if best_state is None:
                chosen, best_state = session, state

        # 暂停状态也要记住会话，否则"播放"按钮发不出去
        self.session = chosen
        return best_state or MediaState()

    async def _read(self, session, app_id: str) -> MediaState:
        state = MediaState(app_id=app_id, found=True)
        info = None
        try:
            info = await session.try_get_media_properties_async()
            state.title = info.title or ""
            state.artist = info.artist or ""
            state.album = info.album_title or ""
        except Exception:
            pass
        try:
            state.playing = session.get_playback_info().playback_status == PlaybackStatus.PLAYING
        except Exception:
            state.playing = False
        try:
            tl = session.get_timeline_properties()
            start = tl.start_time.total_seconds()
            state.position = max(0.0, tl.position.total_seconds() - start)
            state.duration = max(0.0, tl.end_time.total_seconds() - start)
        except Exception:
            pass

        # 封面只在换歌时读一次，避免每 0.5 秒重复拉流
        key = (state.title, state.artist, state.album)
        if key != self._art_key:
            self._art_key = key
            self._art = await read_thumbnail(info) if info is not None else None
        state.art = self._art
        return state

    async def command(self, action: str) -> bool:
        """action: play / pause / toggle / next / prev"""
        session = self.session
        if session is None:
            return False
        funcs = {
            "play": session.try_play_async,
            "pause": session.try_pause_async,
            "toggle": session.try_toggle_play_pause_async,
            "next": session.try_skip_next_async,
            "prev": session.try_skip_previous_async,
        }
        fn = funcs.get(action)
        if fn is None:
            return False
        try:
            return bool(await fn())
        except Exception:
            return False

    async def seek(self, seconds: float) -> bool:
        session = self.session
        if session is None:
            return False
        try:
            from winrt.windows.foundation import TimeSpan
        except ImportError:
            return False
        try:
            span = TimeSpan(duration=int(max(0.0, seconds) * 10_000_000))
            return bool(await session.try_change_playback_position_async(span))
        except Exception:
            return False

    @staticmethod
    def format_sessions(app_ids) -> str:
        return "、".join(app_ids) if app_ids else "（无）"
