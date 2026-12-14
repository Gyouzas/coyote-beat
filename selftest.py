"""离线自检：用内置音轨验证节奏分析和强度映射，不需要设备、不出声。

python selftest.py
"""

from __future__ import annotations

import numpy as np

from demo_audio import DemoTrack
from rhythm import RhythmConfig, RhythmEngine


def run(seconds: float = 12.0, bpm: float = 128.0) -> None:
    cfg = RhythmConfig()
    engine = RhythmEngine(cfg)
    track = DemoTrack(cfg.samplerate, cfg.block, bpm)

    values: list[int] = []
    steps: list[int] = []
    prev = None
    beats = 0
    prev_onset = 0.0

    for _ in range(int(seconds * cfg.samplerate / cfg.block)):
        for block in track.take(1):
            engine.update(block)
        v = engine.intensity
        values.append(v)
        if prev is not None:
            steps.append(abs(v - prev))
        prev = v
        if engine.onset > 0 and engine._clock - prev_onset > 0.2:
            beats += 1
            prev_onset = engine._clock

    values_arr = np.array(values)
    body = values_arr[len(values_arr) // 4:]        # 去掉启动阶段
    detected_bpm = 60.0 / (seconds / max(beats, 1))

    print(f"块数            : {len(values)}（{seconds:.0f}s @ {cfg.samplerate/1000:.0f}kHz/{cfg.block}）")
    print(f"强度区间        : {body.min()} ~ {body.max()}（要求 20~80）")
    print(f"强度均值        : {body.mean():.1f}")
    print(f"单步最大变化    : {max(steps)}（限制 {cfg.max_step}）")
    print(f"检出节拍        : {beats} 次，约 {detected_bpm:.0f} BPM（音轨 {bpm:.0f}）")

    checks = {
        "强度不低于 20": body.min() >= cfg.floor_strength,
        "强度不超过 80": body.max() <= cfg.ceiling_strength,
        "强度有起伏": body.max() - body.min() >= 10,
        "单步不越界": max(steps) <= cfg.max_step,
        "节拍检测有效": beats >= seconds * bpm / 60 * 0.5,
    }
    for name, ok in checks.items():
        print(f"  [{'通过' if ok else '失败'}] {name}")

    # 静音 -> 回落
    engine.music_active = False
    for _ in range(120):
        engine.update(np.zeros(cfg.block, dtype=np.float32), dt=cfg.block / cfg.samplerate)
    print(f"暂停后 2.4s 强度: {engine.intensity}（期望 0）")
    checks["暂停回落"] = engine.intensity == 0

    if all(checks.values()):
        print("\n全部自检通过 ✔")
    else:
        raise SystemExit("自检未通过")


if __name__ == "__main__":
    run()
