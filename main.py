"""郊狼 × 网易云音乐：跟着节奏调强度。

用法（详细见 README.md）：
    python main.py                 # 正式运行，扫码连 App
    python main.py --demo          # 不接设备、不依赖音乐，用内置 128BPM 音轨演示
    python main.py --no-device     # 接真实音乐，但不连郊狼，只打印强度

安全设计：
    * 强度只会在 20~80 之间随音乐起伏，代码里另有 80 的硬顶（SAFE_CEILING）
    * 音乐暂停 / 停止 / 电脑静音超过 0.6 秒 -> 平滑回落到 idle（默认 0）
    * 单次变化量受限（--max-step），不会突然从 20 跳到 80
    * Ctrl+C 退出时先归零再断开
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

import numpy as np
from pydglab_ws import Channel

from audio_capture import LoopbackCapture
from coyote_link import CoyoteLink, NullLink, SAFE_CEILING
from demo_audio import DemoTrack
from rhythm import RhythmConfig, RhythmEngine
from smtc import MediaState, MediaWatcher

BAR = "█"
EMPTY = "░"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="郊狼 × 网易云音乐：根据节奏控制强度（20~80）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)

    g = p.add_argument_group("强度")
    g.add_argument("--min-strength", type=int, default=20, help="强度下限")
    g.add_argument("--max-strength", type=int, default=80, help=f"强度上限（最高 {SAFE_CEILING}）")
    g.add_argument("--idle-strength", type=int, default=0, help="音乐暂停/静音时的强度")
    g.add_argument("--max-step", type=int, default=16, help="单次允许的最大强度变化量")
    g.add_argument("--channel", choices=["A", "B", "both"], default="A", help="驱动哪个通道")

    g = p.add_argument_group("节奏手感")
    g.add_argument("--sensitivity", type=float, default=1.0, help="节拍灵敏度，越大越容易触发")
    g.add_argument("--beat-gain", type=float, default=0.35, help="节拍在驱动量中的占比 0~1")
    g.add_argument("--attack", type=float, default=0.55, help="上升快慢 0~1")
    g.add_argument("--release", type=float, default=0.12, help="回落快慢 0~1，越小越缓")
    g.add_argument("--beat-decay", type=float, default=0.16, help="节拍脉冲衰减时间（秒）")

    g = p.add_argument_group("音源")
    g.add_argument("--source", choices=["smtc", "any"], default="smtc",
                   help="smtc=只在网易云播放时响应；any=响应系统里任何声音")
    g.add_argument("--samplerate", type=int, default=48000)
    g.add_argument("--block", type=int, default=1024, help="分析块大小，越小越灵敏")
    g.add_argument("--device", default=None, help="指定输出设备名（默认跟随系统默认扬声器）")
    g.add_argument("--poll-interval", type=float, default=0.5, help="SMTC 轮询间隔（秒）")

    g = p.add_argument_group("设备")
    g.add_argument("--port", type=int, default=5678, help="WebSocket 端口")
    g.add_argument("--host-ip", default=None,
                   help="二维码里用的本机 IP（默认自动探测，扫不到时手动指定）")
    g.add_argument("--send-interval", type=float, default=0.08, help="最小发送间隔（秒）")
    g.add_argument("--fps", type=float, default=20.0, help="控制循环频率")

    g = p.add_argument_group("调试")
    g.add_argument("--no-device", action="store_true", help="不连接郊狼，只打印强度")
    g.add_argument("--demo", action="store_true", help="使用内置音轨演示（不采集系统声音）")
    g.add_argument("--demo-bpm", type=float, default=128.0, help="演示音轨 BPM")
    g.add_argument("--list-sessions", action="store_true", help="列出当前 SMTC 会话后退出")
    return p


async def list_sessions() -> None:
    watcher = MediaWatcher()
    state = await watcher.poll()
    print("当前 SMTC 会话：", MediaWatcher.format_sessions(watcher.sessions))
    if state.found:
        print(f"网易云会话：{state.app_id} | {'播放中' if state.playing else '未播放'} | {state.label}")
    else:
        print("没有发现网易云会话（先在网易云里播放一首歌再试）")


def render_hud(engine: RhythmEngine, media: MediaState, link, args, capture) -> None:
    ratio = engine.ratio
    filled = int(round(ratio * 20))
    bar = BAR * filled + EMPTY * (20 - filled)
    if args.demo:
        flag = "演示音轨"
    elif media.playing:
        flag = "播放中"
    elif media.found:
        flag = "已暂停"
    else:
        flag = "未检测到网易云"

    track = "内置演示音轨" if args.demo else (media.label if args.source == "smtc" else "系统声音")
    bpm = f"{engine.bpm:5.1f}" if engine.bpm else "  -- "
    line = (f"\r♪ {track[:34]:<34} | {flag} | BPM {bpm} | "
            f"[{bar}] {engine.intensity:>3d}")
    sys.stdout.write(line[:118].ljust(119))
    sys.stdout.flush()


async def run(args: argparse.Namespace) -> None:
    if args.min_strength >= args.max_strength:
        raise SystemExit("--min-strength 必须小于 --max-strength")
    ceiling = min(args.max_strength, SAFE_CEILING)
    if args.max_strength > SAFE_CEILING:
        print(f"注意：--max-strength 被限制为安全硬顶 {SAFE_CEILING}")

    config = RhythmConfig(
        samplerate=args.samplerate,
        block=args.block,
        floor_strength=args.min_strength,
        ceiling_strength=ceiling,
        idle_strength=max(0, min(args.idle_strength, ceiling)),
        sensitivity=args.sensitivity,
        beat_gain=max(0.0, min(args.beat_gain, 1.0)),
        attack=args.attack,
        release=args.release,
        beat_decay=args.beat_decay,
        max_step=args.max_step,
    )
    engine = RhythmEngine(config)

    demo = DemoTrack(config.samplerate, config.block, args.demo_bpm) if args.demo else None
    capture = None
    if demo is None:
        capture = LoopbackCapture(config.samplerate, config.block, args.device)
        capture.start()
        if capture.wait_ready(5.0):
            print(f"[音频] 正在采集：{capture.device_label}")
        else:
            print(f"[音频] 采集启动失败：{capture.last_error}（仍在重试）")

    channels = {"A": [Channel.A], "B": [Channel.B], "both": [Channel.A, Channel.B]}[args.channel]

    if args.no_device:
        link = NullLink(verbose=False)
        await link.start()
    else:
        link = CoyoteLink(port=args.port, channels=channels, min_interval=args.send_interval,
                          host_ip=args.host_ip)
        await link.start()

    watcher = None if (args.source == "any" or args.demo) else MediaWatcher()
    media = MediaState()

    print(f"[控制] 强度区间 {args.min_strength}~{ceiling}，待机 {config.idle_strength}，"
          f"音源={args.source}，通道={args.channel}")
    print("[控制] Ctrl+C 停止\n")

    interval = 1.0 / max(args.fps, 1.0)
    next_media = 0.0
    next_hud = 0.0
    last_block = time.monotonic()

    try:
        while True:
            tick = time.monotonic()

            blocks = demo.take(1) if demo is not None else capture.drain(48)
            if blocks:
                for b in blocks:
                    engine.update(b)
                last_block = tick
            elif tick - last_block > 0.5:      # 采集卡死时喂静音，避免强度停在旧值
                engine.update(np.zeros(config.block, dtype=np.float32), dt=interval)
                last_block = tick

            if watcher is not None and tick >= next_media:
                media = await watcher.poll()
                engine.music_active = media.playing
                next_media = tick + args.poll_interval

            await link.set_strength(engine.intensity)

            if tick >= next_hud:
                render_hud(engine, media, link, args, capture)
                next_hud = tick + 0.4

            await asyncio.sleep(max(0.0, interval - (time.monotonic() - tick)))
    finally:
        print("\n[退出] 强度归零并断开…")
        try:
            await link.close()
        finally:
            if capture is not None:
                capture.stop()


def main() -> None:
    args = build_parser().parse_args()
    try:
        if args.list_sessions:
            asyncio.run(list_sessions())
            return
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
