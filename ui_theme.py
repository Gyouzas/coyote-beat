"""Win11 外观：系统主题探测、强调色、Mica 背景、全局样式表。"""

from __future__ import annotations

import ctypes
import re
import sys
import winreg
from ctypes import wintypes
from typing import Tuple

# --- DWM 属性常量 ---------------------------------------------------------
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_MAINWINDOW = 2          # Mica

_dwmapi = ctypes.windll.dwmapi


def is_win11() -> bool:
    return sys.getwindowsversion().build >= 22000


def detect_dark() -> bool:
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return value == 0
    except OSError:
        return False


def system_accent() -> Tuple[int, int, int]:
    """读系统强调色（HKCU\\...\\DWM\\ColorizationColor，0xAARRGGBB）。"""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM")
        value, _ = winreg.QueryValueEx(key, "ColorizationColor")
        r, g, b = (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF
        if max(r, g, b) < 40 or min(r, g, b) > 240:      # 纯黑/纯白当没取到
            raise ValueError
        return r, g, b
    except (OSError, ValueError):
        return 0, 103, 192      # Windows 默认蓝 #0067C0


def accent_text(accent: Tuple[int, int, int]) -> str:
    """强调色太重时提亮一点，保证作为主色好看。"""
    r, g, b = accent
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    if lum < 70:
        k = 70 / max(lum, 1)
        r, g, b = (min(255, int(c * k)) for c in (r, g, b))
    return f"#{r:02X}{g:02X}{b:02X}"


def hex_to_rgba(value: str, alpha: float) -> str:
    value = value.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha:.2f})"


def enable_backdrop(hwnd: int, dark: bool) -> bool:
    """开启 Mica。返回是否成功（Win10 / 远程桌面下会失败，界面退化为纯色）。"""

    def set_attr(attr: int, value: int) -> int:
        v = ctypes.c_int(value)
        return _dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd), attr, ctypes.byref(v), ctypes.sizeof(v))

    if not is_win11():
        return False
    try:
        set_attr(DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0)
        set_attr(DWMWA_WINDOW_CORNER_PREFERENCE, 2)      # 圆角
        code = set_attr(DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_MAINWINDOW)
        margins = (ctypes.c_int * 4)(-1, -1, -1, -1)
        _dwmapi.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(margins))
        return code == 0
    except Exception:
        return False


def palette(dark: bool, accent_hex: str) -> dict:
    if dark:
        return {
            "window": "rgba(32,32,32,0.72)",
            "window_solid": "#202020",
            "card": "rgba(255,255,255,0.055)",
            "card_hover": "rgba(255,255,255,0.075)",
            "border": "rgba(255,255,255,0.09)",
            "text": "#F2F2F2",
            "sub": "#B9B9B9",
            "ctrl": "rgba(255,255,255,0.07)",
            "ctrl_hover": "rgba(255,255,255,0.11)",
            "ctrl_press": "rgba(255,255,255,0.05)",
            "groove": "rgba(255,255,255,0.18)",
            "accent": accent_hex,
            "on_accent": "#FFFFFF",
            "danger": "#C42B1C",
        }
    return {
        "window": "rgba(243,243,243,0.72)",
        "window_solid": "#F3F3F3",
        "card": "rgba(255,255,255,0.68)",
        "card_hover": "rgba(255,255,255,0.85)",
        "border": "rgba(0,0,0,0.08)",
        "text": "#1A1A1A",
        "sub": "#5C5C5C",
        "ctrl": "rgba(255,255,255,0.92)",
        "ctrl_hover": "rgba(246,246,246,1)",
        "ctrl_press": "rgba(235,235,235,1)",
        "groove": "rgba(0,0,0,0.14)",
        "accent": accent_hex,
        "on_accent": "#FFFFFF",
        "danger": "#C42B1C",
    }


QSS = """
QWidget {
    color: $text;
    background: transparent;
}
QLabel#CardTitle {
    font-size: 15px;
    font-weight: 600;
}
QLabel#Sub {
    color: $sub;
    font-size: 12px;
}
QLabel#Tiny {
    color: $sub;
    font-size: 11px;
}
QLabel#TrackTitle {
    font-size: 16px;
    font-weight: 600;
}
QLabel#TrackMeta {
    color: $sub;
    font-size: 12px;
}
QLabel#Big {
    font-size: 30px;
    font-weight: 600;
}
QLabel#Unit {
    color: $sub;
    font-size: 11px;
}
QFrame#Card {
    background: $card;
    border: 1px solid $border;
    border-radius: 8px;
}
QPushButton#WinBtn {
    border: none;
    border-radius: 4px;
    font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets";
    font-size: 10px;
    color: $text;
    background: transparent;
}
QPushButton#WinBtn:hover {
    background: $ctrl_hover;
}
QPushButton#WinBtn:pressed {
    background: $ctrl_press;
}
QPushButton#CloseBtn {
    border: none;
    border-radius: 4px;
    font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets";
    font-size: 10px;
    color: $text;
    background: transparent;
}
QPushButton#CloseBtn:hover {
    background: $danger;
    color: #FFFFFF;
}
QPushButton#Icon {
    border: 1px solid $border;
    border-radius: 6px;
    background: $ctrl;
    font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets";
    font-size: 13px;
    color: $text;
}
QPushButton#Icon:hover {
    background: $ctrl_hover;
}
QPushButton#Icon:pressed {
    background: $ctrl_press;
}
QPushButton#Play {
    border: none;
    border-radius: 22px;
    background: $accent;
    color: $on_accent;
    font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets";
    font-size: 16px;
}
QPushButton#Play:hover {
    background: $accent_hover;
}
QPushButton#Play:disabled {
    background: $ctrl;
    color: $sub;
}
QPushButton#Ghost {
    border: none;
    border-radius: 4px;
    background: transparent;
    color: $sub;
    font-size: 12px;
}
QPushButton#Ghost:hover {
    background: $ctrl_hover;
    color: $text;
}
QSlider::groove:horizontal {
    height: 4px;
    border-radius: 2px;
    background: $groove;
}
QSlider::sub-page:horizontal {
    height: 4px;
    border-radius: 2px;
    background: $accent;
}
QSlider::handle:horizontal {
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 6px;
    background: $accent;
}
QSlider::handle:horizontal:hover {
    width: 16px;
    height: 16px;
    margin: -7px 0;
    border-radius: 8px;
}
QSlider::sub-page:horizontal:disabled,
QSlider::groove:horizontal:disabled {
    background: $groove;
}
QMenu {
    background: $card;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 5px;
    color: $text;
}
QMenu::item {
    padding: 7px 22px 7px 30px;
    border-radius: 5px;
    font-size: 13px;
}
QMenu::item:selected {
    background: $ctrl_hover;
}
QMenu::separator {
    height: 1px;
    background: $border;
    margin: 4px 8px;
}
QMenu::indicator {
    width: 12px;
    height: 12px;
    left: 10px;
}
QMenu::indicator:checked {
    background: $accent;
    border-radius: 6px;
}
"""


def _shift(hex_color: str, amount: float) -> str:
    """按比例提亮/压暗颜色，用于 hover 态。"""
    value = hex_color.lstrip("#")
    rgb = [int(value[i:i + 2], 16) for i in (0, 2, 4)]
    if amount >= 0:
        rgb = [int(c + (255 - c) * amount) for c in rgb]
    else:
        rgb = [int(c * (1 + amount)) for c in rgb]
    return "#" + "".join(f"{max(0, min(255, c)):02X}" for c in rgb)


def build_qss(pal: dict, scale: float = 1.0) -> str:
    pal = dict(pal)
    value = pal["accent"].lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    pal["accent_hover"] = _shift(pal["accent"], -0.10 if lum > 140 else 0.14)

    sheet = QSS
    # 先替换长 key，否则 $accent 会把 $accent_hover 拆坏
    for key in sorted(pal, key=len, reverse=True):
        sheet = sheet.replace("$" + key, pal[key])
    if abs(scale - 1.0) > 0.01:
        # 高分辨率屏幕上整体放大：字号、圆角、滑块尺寸一起跟着缩放
        sheet = re.sub(r"(-?\d+(?:\.\d+)?)px",
                       lambda m: f"{max(1, int(round(float(m.group(1)) * scale)))}px",
                       sheet)
    return sheet
