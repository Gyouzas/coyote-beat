"""郊狼 × 网易云音乐 客户端（Win11 风格界面）。

启动：  pythonw app.py     或双击「启动客户端.vbs」（无控制台窗口）
预览：  python app.py --mock     不接设备、不依赖音乐，只看界面
"""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time
from collections import deque
from typing import List, Optional

import qrcode
from PySide6.QtCore import (QEasingCurve, QEvent, QParallelAnimationGroup,
                            QPoint, QPropertyAnimation, QRect, QRectF, QSettings,
                            QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QFontMetrics,
                           QGuiApplication, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLayout, QMenu, QPushButton, QSizePolicy,
                               QSlider, QStackedWidget, QVBoxLayout, QWidget)

import ui_theme
from engine_bridge import EngineBridge

GAP = 12
WIN_W = 470
QR_CHROME = 124          # 二维码之外的固定开销（标题、提示、内边距）

# 界面缩放：按屏幕逻辑分辨率算，1920 宽 = 1.0，2K/4K 上整体放大，
# 目的是让 1080p 和 2560×1440 / 2560×1600 看起来一样大。
UI_SCALE = 1.0


def s(value: float) -> int:
    """把设计稿里的像素值按当前缩放换算成实际像素。"""
    return max(1, int(round(value * UI_SCALE)))


def compute_ui_scale() -> float:
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return 1.0
    width = screen.availableGeometry().width()
    return round(min(max(width / 1920.0, 0.92), 1.35), 2)


def asset_path(name: str) -> str:
    """取随程序分发的资源：源码运行取同目录，打包后取解压目录。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def app_icon() -> QIcon:
    return QIcon(asset_path("app.ico"))


# --------------------------------------------------------------------------- 基础控件
class ClickSlider(QSlider):
    """Win11 风格滑块：点轨道直接跳过去，而不是翻页。"""

    clickedAt = Signal(float)

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(18)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.maximum() > self.minimum():
            ratio = min(max(event.position().x() / max(self.width(), 1), 0.0), 1.0)
            self.setValue(int(self.minimum() + ratio * (self.maximum() - self.minimum())))
            self.clickedAt.emit(ratio)
            event.accept()
            return
        super().mousePressEvent(event)


class ElidedLabel(QLabel):
    """标题太长时右端显示省略号，而不是把布局撑开。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._full = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def setText(self, text: str) -> None:
        self._full = text
        super().setText(text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = QFontMetrics(self.font()).elidedText(self._full, Qt.ElideRight, self.width())
        painter.drawText(self.rect(), int(self.alignment()), text)


class QrView(QWidget):
    """按 QR 矩阵直接绘制，不落图片文件。"""

    def __init__(self, size: int = 164, parent=None):
        super().__init__(parent)
        self.setMinimumSize(s(120), s(120))
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFixedSize(s(size), s(size))
        self._matrix: List[List[bool]] = []

    def set_side(self, side: int) -> None:
        """窗口变宽时二维码跟着变大，别留一圈大白边。"""
        side = max(s(120), min(int(side), s(320)))
        if side != self.width():
            self.setFixedSize(side, side)

    def set_url(self, url: str) -> None:
        qr = qrcode.QRCode(border=2, box_size=1)
        qr.add_data(url)
        qr.make(fit=True)
        self._matrix = qr.get_matrix()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(0, 0, 0, 30), 1))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(rect, 10, 10)
        if not self._matrix:
            return
        rows = len(self._matrix)
        side = min(self.width(), self.height()) - 16
        module = max(1, int(side // rows))
        span = module * rows
        offset_x = int((self.width() - span) / 2)
        offset_y = int((self.height() - span) / 2)
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#101010"))
        for y, row in enumerate(self._matrix):
            for x, on in enumerate(row):
                if on:
                    painter.drawRect(QRectF(offset_x + x * module, offset_y + y * module,
                                            module, module))


class AlbumArt(QWidget):
    def __init__(self, size: int = 76, parent=None):
        super().__init__(parent)
        self._side = s(size)
        self.setFixedSize(self._side, self._side)
        self._pixmap: Optional[QPixmap] = None
        self._accent = QColor("#0067C0")

    def set_side(self, side: int) -> None:
        side = max(s(64), min(int(side), s(200)))
        if side != self._side:
            self._side = side
            self.setFixedSize(side, side)
            self.update()

    def set_accent(self, color: QColor) -> None:
        self._accent = color
        self.update()

    def set_image(self, data: Optional[bytes]) -> None:
        self._pixmap = None
        if data:
            pixmap = QPixmap()
            if pixmap.loadFromData(data):
                self._pixmap = pixmap
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 8, 8)
        painter.setClipPath(path)
        if self._pixmap is not None:
            scaled = self._pixmap.scaled(self.size(), Qt.KeepAspectRatioByExpanding,
                                         Qt.SmoothTransformation)
            painter.drawPixmap(int((self.width() - scaled.width()) / 2),
                               int((self.height() - scaled.height()) / 2), scaled)
            return
        gradient = QLinearGradient(0, 0, self.width(), self.height())
        gradient.setColorAt(0.0, self._accent.lighter(128))
        gradient.setColorAt(1.0, self._accent.darker(118))
        painter.fillPath(path, gradient)
        painter.setPen(QColor(255, 255, 255, 220))
        font = QFont("Segoe Fluent Icons")
        font.setPixelSize(int(self.width() * 0.34))
        painter.setFont(font)
        painter.drawText(self.rect(), Qt.AlignCenter, "\uE8D6")


class Meter(QWidget):
    """节奏可视化：最近若干帧的强度柱状图。"""

    BARS = 42

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(s(46))
        self.setMaximumHeight(s(112))     # 窗口拉很高时别让柱子变成电线杆
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(s(110))
        self._history: deque = deque([0.0] * self.BARS, maxlen=self.BARS)
        self._accent = QColor("#0067C0")

    def set_accent(self, color: QColor) -> None:
        self._accent = color
        self.update()

    def push(self, ratio: float) -> None:
        self._history.append(max(0.0, min(1.0, ratio)))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        values = list(self._history)
        gap = 2.0
        bar_w = max(2.0, (self.width() - gap * (len(values) - 1)) / len(values))
        height = self.height() - 2.0
        for i, value in enumerate(values):
            h = max(3.0, value * height)
            color = QColor(self._accent)
            color.setAlpha(int(70 + 170 * min(1.0, value * 1.3)))
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(i * (bar_w + gap), height - h, bar_w, h), 1.5, 1.5)


class Toast(QLabel):
    """浮在窗口底部的短提示。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, accent: str, dark: bool) -> None:
        if not text:
            return
        self.setText(text)
        bg = "rgba(32,32,32,0.95)" if dark else "rgba(252,252,252,0.98)"
        fg = "#FFFFFF" if dark else "#1A1A1A"
        self.setStyleSheet(
            f"background:{bg}; color:{fg}; border:1px solid {accent}; border-radius:6px;"
            f" padding:8px 14px; font-size:12px;")
        self.adjustSize()
        host = self.parentWidget()
        self.move(int((host.width() - self.width()) / 2),
                  host.height() - self.height() - 22)
        self.raise_()
        self.show()
        self._timer.start(2600)


class TitleBar(QWidget):
    def __init__(self, window: QWidget, title: str, on_source=None):
        super().__init__(window)
        self._window = window
        self._on_source = on_source
        self._drag_from: Optional[tuple] = None
        self.setFixedHeight(38)
        self.setCursor(Qt.ArrowCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 2, 0)
        layout.setSpacing(8)

        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        layout.addWidget(self.dot)

        label = QLabel(title)
        label.setObjectName("Tiny")
        layout.addWidget(label)
        layout.addStretch(1)

        self.btn_min = self._button("\uE921", "WinBtn", "最小化")
        self.btn_close = self._button("\uE8BB", "CloseBtn", "关闭")
        layout.addWidget(self.btn_min)
        layout.addWidget(self.btn_close)

        self.btn_source = self._button("\uE712", "WinBtn", "音源")
        layout.insertWidget(layout.count() - 2, self.btn_source)
        self._menu = QMenu(self)
        self._source_group = QActionGroup(self)
        self._source_group.setExclusive(True)
        self._source_actions = {}
        for key, text in (("netease", "网易云音乐"),
                          ("browser", "浏览器（哔哩哔哩等）"),
                          ("all", "所有播放器")):
            act = QAction(text, self, checkable=True)
            act.triggered.connect(lambda _=False, k=key: self._pick_source(k))
            self._source_group.addAction(act)
            self._menu.addAction(act)
            self._source_actions[key] = act
        self.btn_source.clicked.connect(self._show_menu)
        self.set_source("netease")
        self.btn_min.clicked.connect(window.showMinimized)
        self.btn_close.clicked.connect(window.close)

    def _button(self, glyph: str, name: str, tip: str) -> QPushButton:
        btn = QPushButton(glyph)
        btn.setObjectName(name)
        btn.setFixedSize(44, 30)
        btn.setToolTip(tip)
        return btn

    # -- 音源菜单
    def _show_menu(self) -> None:
        self._menu.exec(self.btn_source.mapToGlobal(
            self.btn_source.rect().bottomLeft()))

    def _pick_source(self, key: str) -> None:
        self.set_source(key)
        if self._on_source is not None:
            self._on_source(key)

    def set_source(self, key: str) -> None:
        act = self._source_actions.get(key)
        if act is not None:
            act.setChecked(True)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # 无边框窗口被别的程序盖住时，点一下先把自己抬到最前
            if not self._window.isActiveWindow():
                self._window.raise_()
                self._window.activateWindow()
            # 自己算位移来拖动：不依赖 startSystemMove，
            # 那个接口在窗口未激活时会静默失败，是"拖不动"的根因
            self._drag_from = (event.globalPosition().toPoint(), self._window.pos())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_from is not None and event.buttons() & Qt.LeftButton:
            origin, win_pos = self._drag_from
            delta = event.globalPosition().toPoint() - origin
            if delta.manhattanLength() >= 2:
                self._window.move(win_pos + delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_from = None
        super().mouseReleaseEvent(event)


# --------------------------------------------------------------------------- 卡片
class Card(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")


class ConnectionCard(Card):
    QR_HEIGHT = 288
    OK_HEIGHT = 104

    def __init__(self, parent=None):
        super().__init__(parent)
        # 高度不写死：由 sizeHint 按"二维码边长 + 固定开销"算出来，
        # 这样窗口缩放时布局永远不会和卡片高度对不上（不会互相压住）。
        self.OK_HEIGHT = s(104)
        self._budget = s(QR_CHROME + 164)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(4)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("连接郊狼")
        title.setObjectName("CardTitle")
        header.addWidget(title)
        header.addStretch(1)
        self.badge = QLabel("等待扫码")
        self.badge.setObjectName("Tiny")
        header.addWidget(self.badge)
        outer.addLayout(header)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_qr_page())
        self.stack.addWidget(self._build_ok_page())
        outer.addWidget(self.stack, 1)

        self._group: Optional[QParallelAnimationGroup] = None

    def _build_qr_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)

        self.qr = QrView(164)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.qr)
        row.addStretch(1)
        layout.addLayout(row)

        hint = QLabel("用 DG-LAB App 扫描二维码")
        hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(hint)

        self.url_label = QLabel("")
        self.url_label.setObjectName("Tiny")
        self.url_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.url_label)

        tip = QLabel("App 内进入「Socket 控制」→ 扫码，手机需与电脑同一 WiFi")
        tip.setObjectName("Tiny")
        tip.setAlignment(Qt.AlignCenter)
        layout.addWidget(tip)
        return page

    def _build_ok_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.ok_dot = QLabel()
        self.ok_dot.setFixedSize(10, 10)
        row.addWidget(self.ok_dot)
        text = QLabel("已连接 DG-LAB App")
        text.setStyleSheet("font-size:16px; font-weight:600;")
        row.addWidget(text)
        row.addStretch(1)
        layout.addLayout(row)

        self.ok_detail = QLabel("强度随音乐节奏在 20 ~ 80 之间起伏")
        self.ok_detail.setObjectName("Sub")
        layout.addWidget(self.ok_detail)
        layout.addStretch(1)
        return page

    def show_qr(self, url: str) -> None:
        self.qr.set_url(url)
        shown = url.split("#")[-1] if "#" in url else url
        self.url_label.setText(shown.replace("ws://", ""))
        self.stack.setCurrentIndex(0)
        self.badge.setStyleSheet("")
        self.badge.setText("等待扫码")
        self._apply_size()

    # -- 自适应尺寸
    @property
    def QR_HEIGHT(self) -> int:
        """扫码态的高度 = 当前二维码边长 + 标题/提示/内边距。"""
        return self.qr.height() + s(QR_CHROME)

    def set_budget(self, budget: int) -> None:
        """主窗口告诉我还能用多少高度，据此决定二维码画多大。"""
        self._budget = max(s(QR_CHROME) + s(96), int(budget))
        self._apply_size()

    def _apply_size(self) -> None:
        inner_w = self.width() - s(32)
        side = min(int(inner_w * 0.38), self._budget - s(QR_CHROME))
        side = max(s(96), min(side, s(320)))
        if side != self.qr.width():
            self.qr.set_side(side)
            self.updateGeometry()
            # 高度是由 sizeHint 推出来的，让父布局立刻重排，避免兄弟卡片错位
            parent = self.parentWidget()
            if parent is not None and parent.layout() is not None:
                parent.layout().activate()

    def sizeHint(self) -> QSize:
        if self.stack.currentIndex() == 1:
            return QSize(self.width(), self.OK_HEIGHT)
        return QSize(self.width(), self.QR_HEIGHT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_size()

    def set_connected(self, connected: bool, accent: str, limit: int = 80) -> None:
        if connected:
            self.ok_dot.setStyleSheet(
                f"background:{accent}; border-radius:{self.ok_dot.width() // 2}px;")
            self.ok_detail.setText(f"强度上限 {limit} · 音乐暂停时自动归零")
            self.stack.setCurrentIndex(1)
            self.badge.setText("已连接")
            self.badge.setStyleSheet(f"color:{accent}; font-size:11px;")
        else:
            self.stack.setCurrentIndex(0)
            self.badge.setStyleSheet("")
            self.badge.setText("等待扫码")
        self.updateGeometry()
        parent = self.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().activate()


class TrackCard(Card):
    def __init__(self, bridge: EngineBridge, accent: QColor, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self._duration = 0.0
        self._position = 0.0
        self._playing = False
        self._stamp = time.monotonic()
        self._dragging = False
        self._art: Optional[bytes] = b""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(12)
        self.art = AlbumArt(76)
        self.art.set_accent(accent)
        top.addWidget(self.art, 0, Qt.AlignLeft | Qt.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(3)
        self.title = ElidedLabel("未在播放")
        self.title.setObjectName("TrackTitle")
        info.addWidget(self.title)
        self.meta = ElidedLabel("")
        self.meta.setObjectName("TrackMeta")
        info.addWidget(self.meta)
        self.state_label = QLabel("等待网易云音乐")
        self.state_label.setObjectName("Tiny")
        info.addWidget(self.state_label)
        info.addStretch(1)
        top.addLayout(info, 1)
        layout.addLayout(top)

        self.progress = ClickSlider()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setEnabled(False)
        self.progress.sliderPressed.connect(self._on_drag_start)
        self.progress.sliderReleased.connect(self._on_drag_end)
        self.progress.clickedAt.connect(self._on_progress_click)
        layout.addWidget(self.progress)

        times = QHBoxLayout()
        self.time_now = QLabel("00:00")
        self.time_now.setObjectName("Tiny")
        self.time_total = QLabel("00:00")
        self.time_total.setObjectName("Tiny")
        times.addWidget(self.time_now)
        times.addStretch(1)
        times.addWidget(self.time_total)
        layout.addLayout(times)

        controls = QHBoxLayout()
        controls.setSpacing(12)
        controls.addStretch(1)
        self.btn_prev = self._icon_button("\uE892", "上一首")
        self.btn_play = QPushButton("\uE768")
        self.btn_play.setObjectName("Play")
        self.btn_play.setFixedSize(40, 40)
        self.btn_play.setCursor(Qt.PointingHandCursor)
        self.btn_play.setToolTip("播放 / 暂停")
        self.btn_next = self._icon_button("\uE893", "下一首")
        for widget in (self.btn_prev, self.btn_play, self.btn_next):
            controls.addWidget(widget)
        controls.addStretch(1)
        layout.addLayout(controls)

        self.btn_prev.clicked.connect(lambda: self.bridge.media("prev"))
        self.btn_next.clicked.connect(lambda: self.bridge.media("next"))
        self.btn_play.clicked.connect(lambda: self.bridge.media("toggle"))

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _icon_button(self, glyph: str, tip: str) -> QPushButton:
        btn = QPushButton(glyph)
        btn.setObjectName("Icon")
        btn.setFixedSize(36, 36)
        btn.setToolTip(tip)
        btn.setCursor(Qt.PointingHandCursor)
        return btn

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 封面跟着卡片大小走：主要是宽度驱动，高度只做上限，避免和布局互相追着变大
        side = min(self.height() - s(122), self.width() * 0.30)
        self.art.set_side(side)

    # -- 数据
    def update_track(self, data: dict) -> None:
        playing = bool(data.get("playing"))
        if data.get("found"):
            self.title.setText(data.get("title") or "未知曲目")
            meta = " · ".join(x for x in (data.get("artist"), data.get("album")) if x)
            self.meta.setText(meta)
            self.state_label.setText("正在播放" if playing else "已暂停")
        else:
            self.title.setText("未在播放")
            self.meta.setText("")
            self.state_label.setText("没有发现网易云会话")

        art = data.get("art")
        if art != self._art:
            self._art = art
            self.art.set_image(art)

        self._duration = float(data.get("duration") or 0.0)
        self._position = float(data.get("position") or 0.0)
        self._set_playing(playing)
        self.progress.setEnabled(self._duration > 0)
        self.time_total.setText(self._fmt(self._duration))
        self._refresh_progress()

    def _set_playing(self, playing: bool) -> None:
        self._playing = playing
        self.btn_play.setText("\uE769" if playing else "\uE768")
        self._stamp = time.monotonic()

    def _refresh_progress(self) -> None:
        if self._duration <= 0:
            self.time_now.setText("00:00")
            return
        value = min(self._position, self._duration)
        if not self._dragging:
            self.progress.blockSignals(True)
            self.progress.setValue(int(value / self._duration * 1000))
            self.progress.blockSignals(False)
        self.time_now.setText(self._fmt(value))

    def _tick(self) -> None:
        now = time.monotonic()
        if self._playing and not self._dragging:
            self._position = min(self._position + (now - self._stamp), max(self._duration, 0))
        self._stamp = now
        self._refresh_progress()

    def _on_drag_start(self) -> None:
        self._dragging = True

    def _on_drag_end(self) -> None:
        self._dragging = False
        if self._duration > 0:
            self._position = self.progress.value() / 1000 * self._duration
            self.bridge.seek(self._position)

    def _on_progress_click(self, ratio: float) -> None:
        if self._duration <= 0:
            return
        self._position = ratio * self._duration
        self.time_now.setText(self._fmt(self._position))
        self.bridge.seek(self._position)

    @staticmethod
    def _fmt(seconds: float) -> str:
        seconds = max(0, int(seconds))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"


class ControlCard(Card):
    def __init__(self, bridge: EngineBridge, accent: QColor, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(10)

        left = QVBoxLayout()
        left.setSpacing(0)
        left.addStretch(1)          # 窗口拉高时让文字贴着柱状图底部，别飘在中间
        caption = QLabel("当前强度")
        caption.setObjectName("Tiny")
        left.addWidget(caption)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.value = QLabel("0")
        self.value.setObjectName("Big")
        row.addWidget(self.value, 0, Qt.AlignBottom)
        self.unit = QLabel("/ 80")
        self.unit.setObjectName("Unit")
        row.addWidget(self.unit, 0, Qt.AlignBottom)
        row.addStretch(1)
        left.addLayout(row)
        top.addLayout(left)

        bpm_box = QVBoxLayout()
        bpm_box.setSpacing(0)
        bpm_box.addStretch(1)
        bpm_caption = QLabel("BPM")
        bpm_caption.setObjectName("Tiny")
        bpm_box.addWidget(bpm_caption)
        self.bpm = QLabel("--")
        self.bpm.setStyleSheet("font-size:17px; font-weight:600;")
        bpm_box.addWidget(self.bpm)
        top.addSpacing(4)
        top.addLayout(bpm_box)

        self.meter = Meter()
        self.meter.set_accent(accent)
        top.addWidget(self.meter, 1)
        layout.addLayout(top)

        params = QGridLayout()
        params.setHorizontalSpacing(16)
        params.setVerticalSpacing(0)
        self.sens = self._param(params, 0, "灵敏度", 50, 200, 100, "sensitivity")
        self.beat = self._param(params, 1, "节拍占比", 0, 100, 35, "beat_gain")
        self.ceil = self._param(params, 2, "强度上限", 40, 80, 80, "ceiling_strength")
        layout.addLayout(params)

    def _param(self, grid: QGridLayout, column: int, name: str,
               low: int, high: int, default: int, key: str) -> ClickSlider:
        header = QHBoxLayout()
        header.setSpacing(4)
        label = QLabel(name)
        label.setObjectName("Tiny")
        header.addWidget(label)
        header.addStretch(1)
        value = QLabel()
        value.setObjectName("Tiny")
        header.addWidget(value)

        slider = ClickSlider()
        slider.setRange(low, high)
        slider.setValue(default)

        def text(raw: int) -> str:
            return str(raw) if key == "ceiling_strength" else f"{raw / 100:.2f}"

        def emit(raw: int) -> None:
            value.setText(text(raw))
            payload = float(raw) if key == "ceiling_strength" else raw / 100.0
            self.bridge.set_param(key, payload)
            if key == "ceiling_strength":
                self.unit.setText(f"/ {raw}")

        value.setText(text(default))
        slider.valueChanged.connect(emit)

        grid.addLayout(header, 0, column)
        grid.addWidget(slider, 1, column)
        return slider

    def update_level(self, intensity: int, ratio: float, bpm: float) -> None:
        # 只在数字真的变了才重设文本：每次 setText 都会触发一次重排重绘，
        # 而这块半透明窗口一次重绘要将近 1ms，能省则省
        text = str(intensity)
        if self.value.text() != text:
            self.value.setText(text)
        bpm_text = f"{bpm:.0f}" if bpm >= 1 else "--"
        if self.bpm.text() != bpm_text:
            self.bpm.setText(bpm_text)
        self.meter.push(ratio)


# --------------------------------------------------------------------------- 音量
class VolumeController:
    """系统主音量：音乐场景下就等于网易云的音量。"""

    def __init__(self):
        self._vol = None
        try:
            import comtypes
            comtypes.CoInitialize()
            from pycaw.pycaw import AudioUtilities
            self._vol = AudioUtilities.GetSpeakers().EndpointVolume
        except Exception:
            self._vol = None

    @property
    def available(self) -> bool:
        return self._vol is not None

    def percent(self) -> int:
        try:
            return int(round(self._vol.GetMasterVolumeLevelScalar() * 100))
        except Exception:
            return 0

    def set_percent(self, value: int) -> None:
        try:
            self._vol.SetMasterVolumeLevelScalar(max(0, min(100, value)) / 100.0, None)
        except Exception:
            pass

    def muted(self) -> bool:
        try:
            return bool(self._vol.GetMute())
        except Exception:
            return False

    def toggle_mute(self) -> None:
        try:
            self._vol.SetMute(not self._vol.GetMute(), None)
        except Exception:
            pass


# --------------------------------------------------------------------------- 主窗口
class MainWindow(QWidget):
    def __init__(self, bridge: EngineBridge, mock: bool = False):
        super().__init__()
        self.bridge = bridge
        self.dark = ui_theme.detect_dark()
        self.accent_hex = ui_theme.accent_text(ui_theme.system_accent())
        self.colors = ui_theme.palette(self.dark, self.accent_hex)
        self.mica = False
        self._size_anim: Optional[QPropertyAnimation] = None
        self._resizing: Optional[tuple] = None
        self._h_qr = 0
        self._h_ok = 0

        self.setWindowTitle("郊狼 · 网易云节奏")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(s(400), s(520))
        self.setMouseTracking(True)

        icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        # 整个窗口（含卡片、滑杆）任何位置按下都把自己抬到最前
        QApplication.instance().installEventFilter(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(GAP + 4, 4, GAP + 4, GAP)
        root.setSpacing(GAP)

        self.title_bar = TitleBar(self, "郊狼 · 网易云节奏", on_source=self._on_source)
        root.addWidget(self.title_bar)

        self.conn_card = ConnectionCard()
        root.addWidget(self.conn_card)

        self.track_card = TrackCard(bridge, QColor(self.accent_hex))
        root.addWidget(self.track_card, 3)

        self.control_card = ControlCard(bridge, QColor(self.accent_hex))
        root.addWidget(self.control_card, 2)

        self.volume_card = self._build_volume_card()
        root.addWidget(self.volume_card)

        self.footer = QLabel("")
        self.footer.setObjectName("Tiny")
        self.footer.setAlignment(Qt.AlignCenter)
        root.addWidget(self.footer)
        self._source_label = "网易云音乐"

        self.toast = Toast(self)
        self._scale_tree()
        self.title_bar.dot.setStyleSheet(
            f"background:{self.accent_hex};"
            f" border-radius:{self.title_bar.dot.width() // 2}px;")
        QApplication.instance().setStyleSheet(
            ui_theme.build_qss(self.colors, UI_SCALE))

        root.activate()
        self._h_qr = root.totalSizeHint().height() + 2
        self.setMinimumSize(s(400), self._min_window_height())
        self._restore_geometry()

        self.bridge.qrReady.connect(self._on_qr)
        self.bridge.connectedChanged.connect(self._on_connected)
        self.bridge.trackUpdated.connect(self.track_card.update_track)
        # 引擎每块都想刷新界面，这里攒一下再画：一帧最多一次重绘，肉眼无差别
        self._level_pending: Optional[tuple] = None
        self._level_timer = QTimer(self)
        self._level_timer.setSingleShot(True)
        self._level_timer.setInterval(45)
        self._level_timer.timeout.connect(self._flush_level)
        self.bridge.levelUpdated.connect(self._queue_level)
        self.bridge.notice.connect(
            lambda msg: self.toast.show_message(msg, self.accent_hex, self.dark))
        self.bridge.failed.connect(
            lambda msg: self.toast.show_message(f"后台出错：{msg}", self.accent_hex, self.dark))

    # -- 音源
    def _on_source(self, kind: str) -> None:
        self.apply_source(kind, notify=True)

    def apply_source(self, kind: str, notify: bool = False) -> None:
        labels = {"netease": "网易云音乐", "browser": "浏览器（哔哩哔哩等）",
                  "all": "所有播放器"}
        self._source_label = labels.get(kind, kind)
        self.bridge.set_source(kind)
        QSettings("CoyoteBeat", "CoyoteBeat").setValue("source", kind)
        self.title_bar.set_source(kind)
        self._refresh_footer()
        if notify:
            self.toast.show_message(f"音源：{self._source_label}",
                                    self.accent_hex, self.dark)

    def _refresh_footer(self) -> None:
        self.footer.setText(
            f"音源：{self._source_label} · 强度区间 20 – 80 · 暂停自动归零")

    # -- 自适应尺寸
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_cards()

    def _reserved_height(self) -> int:
        """除连接卡片以外，其它控件自然排下来要占的高度（用 sizeHint，不是最小高度）。"""
        layout = self.layout()
        margins = layout.contentsMargins()
        return (self.title_bar.height() + self.track_card.sizeHint().height()
                + self.control_card.sizeHint().height()
                + self.volume_card.height() + self.footer.sizeHint().height()
                + layout.spacing() * 5 + margins.top() + margins.bottom())

    def _natural_height(self) -> int:
        """内容刚好放得下时的高度：拿它当"不被拉变形"的基准。

        连接态也按扫码态的高度算，这样扫码/已连接来回切时窗口上限不会跳。
        """
        layout = self.layout()
        margins = layout.contentsMargins()
        return (margins.top() + margins.bottom() + layout.spacing() * 5
                + self.title_bar.height() + self.conn_card.QR_HEIGHT
                + self.track_card.sizeHint().height()
                + self.control_card.sizeHint().height()
                + self.volume_card.height() + self.footer.sizeHint().height())

    def _fit_cards(self) -> None:
        """窗口多出来的高度分给二维码；同时给高度设个上限，免得拉太高显得空。"""
        if self.layout() is None:
            return
        self.conn_card.set_budget(self.height() - self._reserved_height())
        limit = max(self._natural_height() + s(110), self.minimumHeight())
        if limit != self.maximumHeight():
            self.setMaximumHeight(limit)

    def _min_window_height(self) -> int:
        return self._reserved_height() + s(QR_CHROME) + s(96)


    def _scale_tree(self) -> None:
        """按 UI_SCALE 把间距、内边距、固定尺寸统一放大，省得处处手写换算。"""
        if abs(UI_SCALE - 1.0) < 0.01:
            return
        for layout in self.findChildren(QLayout):
            m = layout.contentsMargins()
            layout.setContentsMargins(s(m.left()), s(m.top()), s(m.right()), s(m.bottom()))
            if layout.spacing() > 0:
                layout.setSpacing(s(layout.spacing()))
        for widget in self.findChildren(QWidget):
            if isinstance(widget, (QrView, AlbumArt, ConnectionCard)):
                continue          # 这三个自己按宽度算尺寸
            mw, xw = widget.minimumWidth(), widget.maximumWidth()
            mh, xh = widget.minimumHeight(), widget.maximumHeight()
            if 0 < mw == xw:
                widget.setFixedWidth(s(mw))
            if 0 < mh == xh:
                widget.setFixedHeight(s(mh))

    def _restore_geometry(self) -> None:
        """记住上次的窗口大小；第一次运行按屏幕宽度给个合适的初始尺寸。"""
        settings = QSettings("CoyoteBeat", "CoyoteBeat")
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        restored = False
        saved = settings.value("geometry")
        if saved is not None:
            try:
                restored = bool(self.restoreGeometry(saved))
            except Exception:
                restored = False
        if restored and any(scr.availableGeometry().intersects(self.frameGeometry())
                            for scr in QGuiApplication.screens()):
            return
        width = min(max(int(avail.width() * 0.26), s(WIN_W)), s(740))
        self.resize(width, self._h_qr)
        self.move(avail.center().x() - width // 2,
                  avail.center().y() - self._h_qr // 2)

    # -- 无边框窗口的边缘缩放
    def _edges_at(self, pos) -> Qt.Edges:
        margin = s(7)
        edges = Qt.Edges()
        if pos.x() <= margin:
            edges |= Qt.LeftEdge
        elif pos.x() >= self.width() - margin:
            edges |= Qt.RightEdge
        if pos.y() >= self.height() - margin:
            edges |= Qt.BottomEdge
        return edges

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            edges = self._edges_at(event.position())
            if edges:
                self._resizing = (edges, event.globalPosition().toPoint(), self.geometry())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resizing is not None:
            edges, start, geometry = self._resizing
            delta = event.globalPosition().toPoint() - start
            rect = QRect(geometry)
            min_w, min_h = self.minimumWidth(), self.minimumHeight()
            if edges & Qt.LeftEdge:
                rect.setLeft(min(rect.left() + delta.x(), rect.right() - min_w))
            if edges & Qt.RightEdge:
                rect.setRight(max(rect.right() + delta.x(), rect.left() + min_w))
            if edges & Qt.BottomEdge:
                rect.setBottom(max(rect.bottom() + delta.y(), rect.top() + min_h))
            self.setGeometry(rect)
            return
        edges = self._edges_at(event.position())
        if edges == Qt.LeftEdge or edges == Qt.RightEdge:
            self.setCursor(Qt.SizeHorCursor)
        elif edges & Qt.BottomEdge:
            if edges & Qt.LeftEdge:
                self.setCursor(Qt.SizeBDiagCursor)
            elif edges & Qt.RightEdge:
                self.setCursor(Qt.SizeFDiagCursor)
            else:
                self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._resizing is not None:
            self._resizing = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # -- 强度面板节流
    def _queue_level(self, intensity: int, ratio: float, bpm: float) -> None:
        self._level_pending = (intensity, ratio, bpm)
        if not self._level_timer.isActive():
            self._level_timer.start()

    def _flush_level(self) -> None:
        pending, self._level_pending = self._level_pending, None
        if pending is not None:
            self.control_card.update_level(*pending)

    # -- 窗口置顶
    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress and isinstance(obj, QWidget):
            try:
                if obj.window() is self and not self.isActiveWindow():
                    self.raise_()
                    self.activateWindow()
            except RuntimeError:
                pass
        return super().eventFilter(obj, event)

    # -- 音量
    def _build_volume_card(self) -> QWidget:
        card = Card()
        card.setFixedHeight(50)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(14, 4, 16, 4)
        layout.setSpacing(10)

        self.volume = VolumeController()

        self.vol_icon = QPushButton("\uE767")
        self.vol_icon.setObjectName("Ghost")
        self.vol_icon.setFixedSize(28, 28)
        self.vol_icon.setCursor(Qt.PointingHandCursor)
        self.vol_icon.setToolTip("静音 / 取消静音")
        layout.addWidget(self.vol_icon)

        self.vol_slider = ClickSlider()
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(self.volume.percent() if self.volume.available else 60)
        self.vol_slider.setEnabled(self.volume.available)
        layout.addWidget(self.vol_slider, 1)

        self.vol_value = QLabel(f"{self.vol_slider.value()}%")
        self.vol_value.setObjectName("Tiny")
        self.vol_value.setFixedWidth(36)
        self.vol_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.vol_value)

        self.vol_slider.valueChanged.connect(self._on_volume)
        self.vol_icon.clicked.connect(self._toggle_mute)

        self._vol_timer = QTimer(self)
        self._vol_timer.setInterval(1500)
        self._vol_timer.timeout.connect(self._sync_volume)
        self._vol_timer.start()
        return card

    def _on_volume(self, value: int) -> None:
        self.vol_value.setText(f"{value}%")
        if self.volume.available:
            self.volume.set_percent(value)
            self.vol_icon.setText("\uE74F" if value == 0 else "\uE767")

    def _toggle_mute(self) -> None:
        if self.volume.available:
            self.volume.toggle_mute()
            self._sync_volume()

    def _sync_volume(self) -> None:
        if not self.volume.available or self.vol_slider.isSliderDown():
            return
        percent = self.volume.percent()
        if abs(percent - self.vol_slider.value()) > 1:
            self.vol_slider.blockSignals(True)
            self.vol_slider.setValue(percent)
            self.vol_slider.blockSignals(False)
        self.vol_value.setText(f"{percent}%")
        self.vol_icon.setText(
            "\uE74F" if (percent == 0 or self.volume.muted()) else "\uE767")

    # -- 窗口
    def showEvent(self, event):
        super().showEvent(event)
        if not self.mica:
            self.mica = ui_theme.enable_backdrop(int(self.winId()), self.dark)
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        if self.mica:
            # 开 Mica 时画面几乎全透明，而分层窗口 alpha=0 的像素会被系统当成
            # "点穿"：点标题栏、卡片间隙会点到后面的程序，窗口既抬不到前台也拖不动。
            # 铺一层 alpha=1 的底色，让整块区域都接鼠标，肉眼完全看不出差别。
            painter.setBrush(QColor(0, 0, 0, 1))
            painter.drawRoundedRect(QRectF(self.rect()), 8, 8)
            return
        painter.setBrush(QColor(self.colors["window_solid"]))
        painter.drawRoundedRect(QRectF(self.rect()), 8, 8)

    def _animate_height(self, height: int) -> None:
        """保留接口：窗口高度由用户自己拉伸决定，连接状态只让卡片自己收放。"""
        return

    def _clear_size_anim(self) -> None:
        self._size_anim = None

    def _on_qr(self, url: str) -> None:
        self.conn_card.show_qr(url)

    def _on_connected(self, connected: bool) -> None:
        self.conn_card.set_connected(connected, self.accent_hex)

    def closeEvent(self, event):
        try:
            QSettings("CoyoteBeat", "CoyoteBeat").setValue("geometry", self.saveGeometry())
        except Exception:
            pass
        self.bridge.shutdown()
        super().closeEvent(event)


def main() -> None:
    parser = argparse.ArgumentParser(description="郊狼 × 网易云音乐 客户端")
    parser.add_argument("--mock", action="store_true", help="预览界面（不接设备）")
    parser.add_argument("--mock-delay", type=float, default=2.5,
                        help="预览模式下多少秒后假装连接成功")
    parser.add_argument("--port", type=int, default=5678)
    parser.add_argument("--host-ip", default=None, help="二维码里用的本机 IP")
    parser.add_argument("--source", choices=["smtc", "any"],
                        default=None, help="音源（默认读上次选择：网易云 / 浏览器 / 全部）")
    parser.add_argument("--scale", type=float, default=None,
                        help="界面缩放（默认按屏幕宽度自动：1920=1.0，2560≈1.33）")
    args = parser.parse_args()

    # 界面缩放要在建窗口之前定好：1080p 上 1.0，2K/4K 上整体放大
    global UI_SCALE
    UI_SCALE = args.scale if args.scale else compute_ui_scale()
    UI_SCALE = round(min(max(UI_SCALE, 0.8), 2.0), 2)

    app = QApplication(sys.argv)
    app.setApplicationName("郊狼节奏")
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"])
    font.setPixelSize(max(12, s(14)))
    app.setFont(font)

    cli_source = {"smtc": "netease", "any": "all"}.get(args.source) if args.source else None
    saved = QSettings("CoyoteBeat", "CoyoteBeat").value("source", "netease")
    if saved not in ("netease", "browser", "all"):
        saved = "netease"
    source = cli_source or saved

    bridge = EngineBridge(port=args.port, host_ip=args.host_ip,
                          source=source, mock=args.mock,
                          mock_delay=args.mock_delay)
    window = MainWindow(bridge, mock=args.mock)
    window.apply_source(source, notify=False)
    bridge.start()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
