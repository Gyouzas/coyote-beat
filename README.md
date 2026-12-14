# 郊狼 × 网易云音乐 节奏联动

[![Release](https://img.shields.io/github/v/release/Gyouzas/coyote-beat?label=release)](https://github.com/Gyouzas/coyote-beat/releases/latest)
[![Download](https://img.shields.io/badge/download-CoyoteBeat.exe-0078D4)](https://github.com/Gyouzas/coyote-beat/releases/download/v1.0/CoyoteBeat.exe)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

监听电脑上**网易云音乐**正在播放的歌，抓系统声音算出节拍，把节奏映射成郊狼（DG-LAB 3.0）的通道强度，强度在 **20~80** 之间随鼓点起伏。音乐一暂停就平滑回落。

两种用法：**图形客户端**（Win11 风格，推荐）和**命令行版本**（调试用）。

![扫码连接](界面-默认.png)

连接成功后二维码卡片收起，窗口自动变矮，显示「已连接」，下方开始显示正在播放的歌：

![播放中](界面-网页哔哩哔哩.png)

## 下载

现成版本在 Releases：**[郊狼节奏 1.0](https://github.com/Gyouzas/coyote-beat/releases/tag/v1.0)** → 下载 `CoyoteBeat.exe`（约 70 MB，单文件免安装）。

## 直接用 exe（免安装，推荐发给别人）

`dist\CoyoteBeat.exe` 是**单文件、免安装**版本，约 70 MB，不装 Python、不装任何依赖，拷到别的电脑双击就能跑。

- 首次启动要自解压，约 3~8 秒；之后热启动更快
- 目标机要求：Windows 10 1809 及以上 / Windows 11（64 位），Win11 下才有云母和圆角
- 程序没做数字签名，个别杀毒软件可能拦一下，选择"仍要运行"
- 自带郊狼图标，文件属性里能看到「郊狼节奏」和版本号
- 手机与电脑仍需**同一局域网**；换电脑后二维码里的 IP 会自动变成本机地址
- 换网络、换电脑后扫码连不上，可以给 exe 加参数指定 IP：`CoyoteBeat.exe --host-ip 192.168.x.x`

自己重新打包：

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm build_exe.spec
```

产物在 `dist\CoyoteBeat.exe`；`build_exe.spec` 里已经处理了 winrt / pycaw / soundcard 这些延迟导入，以及排除掉没用到的 Qt 模块（否则会到 200 MB）。

## 客户端（图形界面，从源码跑）

双击 **「启动客户端.vbs」** 即可。用 `pythonw.exe` 启动，全程**没有控制台窗口**，引擎在后台线程跑。

也可以双击 `run.bat`（首次运行会自动建虚拟环境、装依赖）。

界面从上到下：

| 区域 | 内容 |
| --- | --- |
| 连接卡片 | 未连接时显示二维码 + 连接地址；连上后二维码消失，显示「已连接 DG-LAB App」。App 断开会自动切回二维码 |
| 歌曲卡片 | 封面、歌名、歌手·专辑、进度条（可点击/拖动跳转）、上一首 / 播放暂停 / 下一首 |
| 强度卡片 | 实时强度（0~80）、BPM、节奏柱状图；灵敏度 / 节拍占比 / 强度上限三个滑杆 |
| 音量条 | 系统主音量，滑块 + 静音按钮 |

外观细节：Mica 云母背景、圆角窗口、自定义标题栏（按住可以拖动窗口）、跟随系统深浅色与强调色、Segoe Fluent Icons 图标。

> 无边框窗口的老毛病：开 Mica 后画面接近全透明，分层窗口里 alpha=0 的像素会被系统当作"点穿"，于是点标题栏会点到后面的程序、窗口也抬不到前台、更拖不动。现在整窗铺了一层 alpha=1 的底色（肉眼无差别），并自己算鼠标位移来拖动，不再依赖系统的 `startSystemMove`。

想先单独看看界面（不接设备、不依赖音乐）：

```powershell
.\.venv\Scripts\python.exe app.py --mock
```

客户端参数：

| 参数 | 说明 |
| --- | --- |
| `--mock` | 预览模式：2.5 秒后假装连接成功 |
| `--mock-delay N` | 预览模式的假装连接延时（秒） |
| `--port 5678` | WebSocket 端口 |
| `--host-ip 192.168.x.x` | 手动指定二维码里的本机 IP（扫码连不上时用） |
| `--source any` | 不限于网易云，响应系统里任何声音 |

## 性能

实测（24 核 Windows 11，150% 缩放，预览模式跑内置音轨）：

| 项目 | 优化前 | 优化后 |
| --- | --- | --- |
| 节奏分析 | 0.141 ms / 块 | **0.036 ms / 块**（3.9×） |
| 整进程 CPU | 3.9% 单核 | **1.0% 单核**（约 1/4） |

两个改动：

1. **滚动分位数不再每块重排**。原来每 21ms 都调两次 `np.percentile`，对 720 个历史值重新排序，占掉整段分析的 78%（0.110ms）。现在维护一份有序副本，插删各 O(n) 的极小常数，分位数直接按索引取。
2. **界面刷新合并成一帧一次**。半透明窗口每次重绘要将近 1ms，而引擎每块都想刷界面。现在攒到 45ms 再画一次，数字没变就不重绘，肉眼完全看不出差别。

## Rust 内核（可选，默认不启用）

`rust-core/` 是同一个算法的 Rust 实现（pyo3 + rustfft），接口与时序和 Python 版一致。`rhythm.py` 会先试着 `import rhythm_core`：导入了就走 Rust，没导入自动用 numpy 版，两者行为一致，功能不受影响。

编译方法（需要 Rust 工具链 + 一个 mingw 的 gcc 作为链接器）：

```powershell
# 1) 装工具链（Rust 本体 + 一个 mingw 的 gcc 当链接器）
winget install -e --id Rustlang.Rustup
winget install -e --id BrechtSanders.WinLibs.POSIX.UCRT
# 2) 编译
powershell -ExecutionPolicy Bypass -File build_rust.ps1
```

产物 `rhythm_core.pyd` 放在程序目录即可被自动加载，exe 也会一并打包进去。当前这台机器没能编译出来：这里访问 GitHub 超时（WinLibs 的 gcc 只能从 GitHub 下），所以实际跑的是 numpy 版——也就是上表里 0.036ms 那一行。

## 它是怎么做到的

| 环节 | 做法 | 对应文件 |
| --- | --- | --- |
| 识别是不是网易云在放 | Windows 自带的 SMTC 接口（网易云 9.x 原生支持），读播放状态、歌名、封面、进度，并下发播放/切歌指令 | `smtc.py` |
| 拿到声音 | WASAPI 回环采集，直接抓扬声器输出，不需要虚拟声卡 | `audio_capture.py` |
| 算节奏 | 21ms 一块做 FFT：低频（35~180Hz）能量的突增 = 鼓点；短时响度 = 整体力度 | `rhythm.py` |
| 控设备 | 官方 Socket 协议（`pydglab-ws`），电脑起 WebSocket 服务端，App 扫码接管 | `coyote_link.py` |
| 界面 | PySide6 + 自绘 Win11 控件，asyncio 引擎跑在独立线程，用 Qt 信号跨线程通信 | `app.py`、`engine_bridge.py`、`ui_theme.py` |

强度算法要点：

- 响度用**滚动分位数**自适应归一化，"小声的歌 / 大声的歌"不会一个没感觉、一个顶到上限
- 鼓点用一个独立的脉冲包络叠加（节拍占比滑杆控制），所以是"每下鼓点推一下"而不是整体平滑漂浮
- 快升慢降 + 限制单次变化量，不会突然跳变
- BPM 用节拍包络自相关估计，踩镲不会把读数带偏

## 分辨率与窗口自适应

- **界面缩放自动适配屏幕**：按屏幕逻辑宽度算（1920 → 1.0，2560×1440 / 2560×1600 在 100% 缩放下约 1.33，4K 封顶 1.35，小屏最小 0.92）。字号、圆角、滑块、按钮、间距一起缩放，不是简单放大字体。
- **手动指定**：`app.py --scale 1.25`（exe 同理，`CoyoteBeat.exe --scale 1.25`），范围 0.8 ~ 2.0。
- **窗口可自由拉伸**：拖左边、右边、下边、左下/右下角都能改大小（标题栏照旧拖动窗口）。窗口按比例调整布局：

| 拉伸方向 | 变化 |
| --- | --- |
| 变宽 | 二维码变大（最大 320px）、柱状图更宽、曲目标题少截断、封面变大 |
| 变高 | 曲目卡和强度卡分摊多出来的高度，柱状图变高（封顶 112px）、封面同步变大 |
| 变窄/变矮 | 二维码缩小（最小 96px），窗口有最小尺寸（约 400×714 @1.0），内容不会被切 |

- 窗口大小和位置会记住（注册表 `HKCU\Software\CoyoteBeat\CoyoteBeat` 的 `geometry`），下次打开还是上次的样子；第一次打开按屏幕宽度给初始尺寸。
- 500×790（1080p 默认）走到 900×840、640×1000 都不会出现卡片互相压住，`selftest_layout.py` 会把每种尺寸下的卡片几何打出来做重叠检查。

## 音源：网易云 / 浏览器 / 所有播放器

标题栏右边有个 `⋯` 按钮，点开可选三档，选完自动记住（下次启动沿用）：

| 选项 | 认谁 | 适用 |
| --- | --- | --- |
| 网易云音乐（默认） | AUMID 含 `cloudmusic` / `netease` 的会话 | 用网易云客户端听歌 |
| 浏览器（哔哩哔哩等） | AUMID 含 `msedge` / `chrome` / `firefox` / `brave` / `opera` / `vivaldi` / `bilibili` | 网页版哔哩哔哩、YouTube、网页播放器 |
| 所有播放器 | 不筛，谁在出声就认谁 | 本地播放器、QQ 音乐、PotPlayer 等 |

浏览器靠的是 Chromium 系的 SMTC 集成：每个出声的标签页会开一个媒体会话，标题就是标签页标题，封面通常取视频首帧。
实测（Edge + 网页版哔哩哔哩）能读到标题、封面、时长，进度条和"暂停自动归零"都正常；**上一首/下一首在浏览器里无效**（浏览器不实现该指令，会提示"没有响应该操作"），网页内切集请自己点网页。

命令行下等价参数：`--source smtc`（网易云）、`--source any`（所有播放器）。

## 环境要求

- Windows 10 / 11（Mica 只在 Win11 生效，Win10 退化为纯色背景）
- Python 3.9 ~ 3.13
- 手机 DG-LAB App **4.x 及以上**，手机与电脑**同一局域网**（同一 WiFi，或电脑开热点给手机连）
- 郊狼 3.0 设备已和 App 正常配对

## 安装

```powershell
cd coyote-beat
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

双击 `启动客户端.vbs` 或 `run.bat` 会自动完成这一步。

## 命令行版本（可选）

```powershell
# 1) 不连设备、不出声，先看强度曲线对不对
.\run.bat --demo --no-device

# 2) 真实音乐，但不连郊狼
.\run.bat --no-device

# 3) 正式开跑（终端里打印二维码）
.\run.bat
```

注意 `run.bat` 现在默认启动图形界面；命令行版本用 `main.py`：

```powershell
.\.venv\Scripts\python.exe main.py --demo --no-device
```

终端状态行长这样：

```
♪ JANE DOE - 米津玄师     | 播放中 | BPM 128.4 | [████████████░░░░░░░░]  56
```

## 参数

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--min-strength` | 20 | 强度下限（安静段落的下沿） |
| `--max-strength` | 80 | 强度上限，代码里另有 80 的硬顶，填再大也不会超 |
| `--idle-strength` | 0 | 暂停/静音时的强度 |
| `--sensitivity` | 1.0 | 鼓点灵敏度，电子乐糊成一片时可降到 0.7；慢歌打不上点时可加到 1.5 |
| `--beat-gain` | 0.35 | 鼓点权重，0.5~0.6 更"打击感"，0.2 更平滑 |
| `--release` | 0.12 | 回落速度，调到 0.06 会有明显的"拉长"余韵 |
| `--max-step` | 16 | 单次最大变化量，想更凶可调到 30 |
| `--channel` | A | `A` / `B` / `both`（命令行版） |
| `--source` | 上次选择 | `smtc`=网易云；`any`=所有播放器；不填则沿用界面上一次的选择 |
| `--scale` | 自动 | 界面缩放，`--scale 1.25`；不填按屏幕宽度自动算 |
| `--host-ip` | 自动 | 扫码连不上时手动指定本机局域网 IP |
| `--device` | 默认输出 | 指定抓哪个扬声器，例如 `--device "XIBERIA"`（命令行版） |

## 安全设计

- 强度上限在三处设卡：参数 / 界面滑杆、`SAFE_CEILING = 80`、以及 App 上报的通道上限，取最小值
- 音乐暂停、切歌间隙、电脑静音持续 0.6 秒 → 平滑回落到待机强度
- 单次变化量受限，不会从 20 一跳到 80
- 退出（关窗口 / Ctrl+C）时先发一次 0 再断开，最多等 2 秒确保送达
- 采集线程异常（切换输出设备、拔耳机）→ 喂静音而不是冻结旧值，并自动重连

## 排查

**扫码后 App 连不上**
1. 手机和电脑得在同一网段。校园网/公司网常开"客户端隔离"，这时用电脑开热点给手机连，再用 `--host-ip` 指定热点网卡的地址。
2. 第一次运行时 Windows 防火墙会弹窗，要允许"专用网络"访问。
3. 二维码里的 IP 如果是虚拟网卡地址，用 `ipconfig` 找到真实的那个，再加 `--host-ip 192.168.x.x`。

**界面起不来 / 一闪而过**
用 `run.bat` 的等价命令在控制台里跑，就能看到报错：

```powershell
.\.venv\Scripts\python.exe app.py
```

**有强度但和音乐对不上**
- 看 BPM 是否正确。如果明显翻倍，说明踩镲被算成鼓点了，把灵敏度降到 0.8。
- 强度几乎不动：先确认网易云在放歌（不是别的浏览器音源），命令行的 `main.py --list-sessions` 能看到当前会话列表。

**只戴蓝牙耳机**
蓝牙耳机在 Windows 上常常没有回环通道。改用 `--device` 指定另外一块声卡，或者临时把输出切到有线/板载扬声器。

## 文件说明

```
app.py             图形客户端：Win11 风格窗口、二维码、播放卡片、强度面板
engine_bridge.py   后台引擎桥：asyncio 流水线 ↔ Qt 信号
ui_theme.py        主题探测、强调色、Mica、全局样式表
main.py            命令行主循环（调试/无界面场景）
rhythm.py          节奏分析与强度映射（Rust 内核优先，自动回退 numpy）
rust-core/         同一算法的 Rust 实现（pyo3 + rustfft，可选编译）
build_rust.ps1     编译 Rust 内核：rust-core -> rhythm_core.pyd
audio_capture.py   WASAPI 回环采集线程
smtc.py            媒体会话读取与控制（音源白名单、封面、进度、播放/切歌/音量）
coyote_link.py     Socket 连接层（二维码、绑定、心跳、下发强度）
demo_audio.py      内置 128BPM 演示音轨
selftest.py        离线自检：不出声、不连设备，验证算法与边界
selftest_drag.py   自检：合成鼠标事件验证标题栏拖动
selftest_source.py 自检：音源菜单与底部文案切换
selftest_bili.py   自检：真机模式下音源=浏览器时能否显示网页播放内容
selftest_resize.py 自检：多种窗口尺寸下截图，并合成鼠标事件验证边缘缩放
selftest_layout.py 自检：多种窗口尺寸下检查卡片有没有互相压住
icon.png / app.ico 应用图标（png 是原图，ico 是多尺寸打包用）
file_version_info.txt exe 的版本信息（文件属性里显示的名字）
run.bat            启动图形界面（首次自动装依赖）
启动客户端.vbs      无控制台窗口启动
build_exe.spec     PyInstaller 打包配置（单文件 exe）
dist\CoyoteBeat.exe 打包产物：免安装单文件客户端
```


## 许可证

MIT License，见 [LICENSE](LICENSE)。可自由使用、修改、分发，包括商业用途，保留版权声明即可。
