//! 节奏分析内核（Rust 版）：与 rhythm.py 的 numpy 实现同语义，逐块处理。
//!
//! 输入是一块 21ms 的 float32 单声道采样（bytes，小端），输出这一块的
//! (强度, 响度归一化, 节拍脉冲, BPM, dB, 是否静音, 原始强度值)。
//!
//! 之所以用 bytes 而不是 buffer 协议：abi3 模式下拿不到 PyBuffer，
//! 而 1024 个 float 的拷贝只有 4KB，比跨语言调用本身还便宜。

use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rustfft::num_complex::Complex32;
use rustfft::{FftPlanner, RealFft};
use std::f64::consts::PI;
use std::sync::Arc;

const HISTORY_SEC: f64 = 15.0;
const ENV_SEC: f64 = 3.5;

struct Ring {
    data: Vec<f64>,
    cap: usize,
    head: usize,
    len: usize,
}

impl Ring {
    fn new(cap: usize) -> Self {
        Ring { data: vec![0.0; cap.max(1)], cap: cap.max(1), head: 0, len: 0 }
    }
    fn push(&mut self, v: f64) {
        if self.len < self.cap {
            let idx = (self.head + self.len) % self.cap;
            self.data[idx] = v;
            self.len += 1;
        } else {
            self.data[self.head] = v;
            self.head = (self.head + 1) % self.cap;
        }
    }
    fn clear(&mut self) {
        self.head = 0;
        self.len = 0;
    }
    fn iter(&self) -> impl Iterator<Item = f64> + '_ {
        (0..self.len).map(move |i| self.data[(self.head + i) % self.cap])
    }
    fn to_vec(&self) -> Vec<f64> {
        self.iter().collect()
    }
}

/// numpy.percentile 默认的线性插值分位
fn percentile(values: &mut [f64], q: f64) -> f64 {
    if values.is_empty() {
        return 0.0;
    }
    values.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let n = values.len();
    if n == 1 {
        return values[0];
    }
    let idx = (n - 1) as f64 * q / 100.0;
    let lo = idx.floor() as usize;
    let hi = idx.ceil() as usize;
    let frac = idx - lo as f64;
    values[lo] + (values[hi] - values[lo]) * frac
}

#[pyclass]
pub struct Core {
    samplerate: f64,
    block: usize,

    // 可调参数
    floor: f64,
    ceiling: f64,
    idle: f64,
    sensitivity: f64,
    beat_gain: f64,
    attack: f64,
    release: f64,
    max_step: f64,
    silence_db: f64,
    silence_hold: f64,
    beat_decay: f64,
    beat_refractory: f64,
    music_active: bool,

    // 预计算
    window: Vec<f32>,
    fft: Arc<dyn RealFft>,
    low_bins: Vec<usize>,

    // 运行状态
    fast: Option<f64>,
    slow: Option<f64>,
    hist: Ring,
    env: Ring,
    beat_env: f64,
    last_onset: f64,
    value: f64,
    silent_for: f64,
    clock: f64,
    next_bpm: f64,
    bpm: f64,
    level: f64,
    onset: f64,
    db: f64,
    silent: bool,
}

#[pymethods]
impl Core {
    #[new]
    #[pyo3(signature = (samplerate=48000, block=1024, floor=20.0, ceiling=80.0, idle=0.0,
                        sensitivity=1.0, beat_gain=0.35, attack=0.55, release=0.12,
                        max_step=16.0, silence_db=-55.0, silence_hold=0.6,
                        beat_decay=0.16, beat_refractory=0.11))]
    fn new(
        samplerate: f64, block: usize, floor: f64, ceiling: f64, idle: f64,
        sensitivity: f64, beat_gain: f64, attack: f64, release: f64,
        max_step: f64, silence_db: f64, silence_hold: f64,
        beat_decay: f64, beat_refractory: f64,
    ) -> Self {
        // np.hanning(n): 0.5 - 0.5*cos(2πi/(n-1))
        let denom = (block as f64 - 1.0).max(1.0);
        let window: Vec<f32> = (0..block)
            .map(|i| (0.5 - 0.5 * (2.0 * PI * i as f64 / denom).cos()) as f32)
            .collect();

        let mut planner = FftPlanner::<f32>::new();
        let fft = planner.plan_fft_real(block);

        // rfft 的第 k 个 bin 对应 k*sr/N 赫兹
        let bins = block / 2 + 1;
        let low_bins: Vec<usize> = (0..bins)
            .filter(|k| {
                let f = *k as f64 * samplerate / block as f64;
                (35.0..=180.0).contains(&f)
            })
            .collect();

        let hist_cap = (HISTORY_SEC * samplerate / block as f64) as usize;
        let env_cap = (ENV_SEC * samplerate / block as f64) as usize;

        Core {
            samplerate, block,
            floor, ceiling, idle,
            sensitivity, beat_gain, attack, release, max_step,
            silence_db, silence_hold, beat_decay, beat_refractory,
            music_active: true,
            window, fft, low_bins,
            fast: None, slow: None,
            hist: Ring::new(hist_cap),
            env: Ring::new(env_cap),
            beat_env: 0.0,
            last_onset: -1e9,
            value: floor,
            silent_for: 0.0,
            clock: 0.0,
            next_bpm: 0.9,
            bpm: 0.0,
            level: 0.0,
            onset: 0.0,
            db: -90.0,
            silent: true,
        }
    }

    /// 界面滑杆改了参数后同步进来
    fn set_tuning(
        &mut self, sensitivity: f64, beat_gain: f64, ceiling: f64, floor: f64,
        max_step: f64, attack: f64, release: f64,
    ) {
        self.sensitivity = sensitivity;
        self.beat_gain = beat_gain;
        self.ceiling = ceiling;
        self.floor = floor;
        self.max_step = max_step;
        self.attack = attack;
        self.release = release;
    }

    #[setter]
    fn set_music_active(&mut self, value: bool) {
        self.music_active = value;
    }

    /// 处理一块采样，返回 (intensity, level, onset, bpm, db, silent, value)
    #[pyo3(signature = (block, dt=None))]
    fn update(
        &mut self, py: Python<'_>, block: &PyBytes, dt: Option<f64>,
    ) -> PyResult<(i32, f64, f64, f64, f64, bool, f64)> {
        let raw = block.as_bytes();
        let n = self.block;
        let mut buf: Vec<f32> = vec![0.0; n];
        let avail = raw.len() / 4;
        let take = avail.min(n);
        for i in 0..take {
            let b = [raw[i * 4], raw[i * 4 + 1], raw[i * 4 + 2], raw[i * 4 + 3]];
            buf[i] = f32::from_le_bytes(b);
        }
        let _ = py;

        let dt = dt.unwrap_or(n as f64 / self.samplerate);
        self.clock += dt;

        // ---- 响度
        let mut sumsq = 0.0f64;
        for &v in buf.iter() {
            sumsq += (v as f64) * (v as f64);
        }
        let rms = (sumsq / n as f64 + 1e-12).sqrt();
        self.db = 20.0 * (rms + 1e-8).log10();
        self.silent = self.db < self.silence_db;
        self.silent_for = if self.silent { self.silent_for + dt } else { 0.0 };
        self.hist.push(self.db);

        // ---- 频谱：加窗 → 实数 FFT → 低频段幅度均值
        let mut buffer: Vec<Complex32> = (0..n)
            .map(|i| Complex32::new(buf[i] * self.window[i], 0.0))
            .collect();
        self.fft.process(&mut buffer);

        let mut low_sum = 0.0f64;
        for &k in self.low_bins.iter() {
            low_sum += buffer[k].norm() as f64;
        }
        let low_mean = if self.low_bins.is_empty() {
            0.0
        } else {
            low_sum / self.low_bins.len() as f64
        };
        let low_db = 20.0 * (low_mean + 1e-9).log10();

        match (self.fast, self.slow) {
            (Some(f), Some(s)) => {
                self.fast = Some(f + (low_db - f) * 0.35);
                self.slow = Some(s + (low_db - s) * 0.02);
            }
            _ => {
                self.fast = Some(low_db);
                self.slow = Some(low_db);
            }
        }
        let slow = self.slow.unwrap_or(low_db);

        let delta = low_db - slow;
        let threshold = 6.0 / self.sensitivity.max(0.2);
        self.env.push(delta.max(0.0) / 12.0);

        let mut refractory = self.beat_refractory;
        if self.bpm > 0.0 {
            refractory = refractory.max((0.5 * 60.0 / self.bpm).min(0.25));
        }

        if delta > threshold
            && self.clock - self.last_onset > refractory
            && low_db > self.silence_db + 6.0
        {
            self.last_onset = self.clock;
            self.onset = (delta / 12.0).min(1.0);
            self.beat_env = self.beat_env.max(self.onset);
        } else {
            self.onset = 0.0;
        }

        if self.clock >= self.next_bpm {
            self.estimate_bpm();
            self.next_bpm = self.clock + 0.9;
        }

        // ---- 脉冲衰减
        self.beat_env *= (-dt / self.beat_decay.max(1e-3)).exp();
        if self.silent_for > 1.5 {
            self.bpm = 0.0;
            self.env.clear();
        }
        if self.silent {
            self.beat_env *= 0.5;
        }

        // ---- 响度归一化
        self.level = self.normalize(self.db);

        // ---- 目标强度
        let drive = (1.0 - self.beat_gain) * self.level + self.beat_gain * self.beat_env;
        let mut target = self.floor + (self.ceiling - self.floor) * drive;
        if !self.music_active || self.silent_for > self.silence_hold {
            target = self.idle;
        }

        let alpha = if target > self.value { self.attack } else { self.release };
        let mut nxt = self.value + (target - self.value) * alpha;
        let step = nxt - self.value;
        if step.abs() > self.max_step {
            nxt = self.value + self.max_step.copysign(step);
        }
        self.value = nxt.clamp(0.0, self.ceiling);

        // Python 的 round() 是"四舍六入五取偶"，用 ties_even 保持一致
        let intensity = self.value.round_ties_even() as i32;
        Ok((intensity, self.level, self.onset, self.bpm, self.db, self.silent, self.value))
    }
}

impl Core {
    fn normalize(&self, db: f64) -> f64 {
        let (mut lo, mut hi);
        if self.hist.len >= 8 {
            let mut vals = self.hist.to_vec();
            lo = percentile(&mut vals, 20.0);
            hi = percentile(&mut vals, 92.0);
        } else {
            lo = self.silence_db;
            hi = self.silence_db + 28.0;
        }
        if hi - lo < 5.0 {
            lo = hi - 18.0;      // 音量几乎恒定（压缩很重的电子乐）
        }
        let n = ((db - lo) / (hi - lo)).clamp(0.0, 1.0);
        n.powf(1.15)
    }

    /// 节拍包络的自相关：比"数相邻间隔"稳，踩镲不会把 BPM 带偏
    fn estimate_bpm(&mut self) {
        if self.env.len < 40 {
            return;
        }
        let env = self.env.to_vec();
        let n = env.len();
        let mean = env.iter().sum::<f64>() / n as f64;
        let a: Vec<f64> = env.iter().map(|v| v - mean).collect();

        let var = a.iter().map(|v| v * v).sum::<f64>() / n as f64;
        if var.sqrt() < 1e-4 {
            return;
        }

        let max_lag = (n - 1).min((self.samplerate / self.block as f64 * 60.0 / 55.0) as usize + 2);
        let mut ac = vec![0.0f64; max_lag + 1];
        for lag in 0..=max_lag {
            let mut s = 0.0;
            for i in 0..(n - lag) {
                s += a[i] * a[i + lag];
            }
            ac[lag] = s;
        }
        if ac[0] <= 0.0 {
            return;
        }
        let scale = ac[0];
        for v in ac.iter_mut() {
            *v /= scale;
        }

        let bps = self.samplerate / self.block as f64;
        let lo = ((bps * 60.0 / 190.0) as usize).max(2);
        let hi = ((bps * 60.0 / 55.0) as usize).min(ac.len() - 1);
        if hi <= lo {
            return;
        }
        let mut best = lo;
        for k in lo..hi {
            if ac[k] > ac[best] {
                best = k;
            }
        }
        if ac[best] < 0.22 {
            return;
        }

        let mut bpm = 60.0 * bps / best as f64;
        if bpm < 70.0 {
            bpm *= 2.0;
        } else if bpm > 185.0 {
            bpm /= 2.0;
        }
        self.bpm = if self.bpm == 0.0 { bpm } else { self.bpm * 0.7 + bpm * 0.3 };
    }
}

#[pymodule]
fn rhythm_core(_py: Python<'_>, m: &PyModule) -> PyResult<()> {
    m.add_class::<Core>()?;
    Ok(())
}
