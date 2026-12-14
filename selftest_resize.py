"""自适应尺寸自检：多种窗口尺寸下截图，并合成鼠标事件验证边缘缩放。"""
import sys

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

import app as appmod
from app import MainWindow, app_icon, compute_ui_scale
from engine_bridge import EngineBridge

appmod.UI_SCALE = compute_ui_scale()
UI_SCALE = appmod.UI_SCALE


def press(win, x, y, kind):
    local = QPointF(x, y)
    glob = QPointF(win.x() + x, win.y() + y)
    ev = QMouseEvent(kind, local, glob, Qt.LeftButton,
                     Qt.LeftButton if kind != QMouseEvent.MouseMove else Qt.NoButton,
                     Qt.NoModifier)
    QApplication.sendEvent(win, ev)


def main() -> None:
    app = QApplication(sys.argv)
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    qr_mode = "--qr" in sys.argv
    bridge = EngineBridge(mock=True, mock_delay=999 if qr_mode else 0.4)
    win = MainWindow(bridge, mock=True)
    win.apply_source("netease", notify=False)
    bridge.start()
    win.show()

    steps = []

    def snap(tag, w, h, callback=None):
        steps.append((tag, w, h, callback))

    snap("1080p 默认", 500, 800)
    snap("2K 高窗", 620, 1000)
    snap("宽屏", 860, 820)
    snap("最小尺寸", 400, 714)
    if not qr_mode:
        snap("已连接收窄", 520, 700, lambda: win.conn_card.set_connected(
            True, win.accent_hex))

    results = []

    def run(index=0):
        if index >= len(steps):
            done()
            return
        tag, w, h, cb = steps[index]
        if cb is not None:
            cb()
        win.resize(int(w * appmod.UI_SCALE), int(h * appmod.UI_SCALE))
        QTimer.singleShot(320, lambda: after(tag, index))

    def after(tag, index):
        path = f"尺寸-{'扫码' if qr_mode else '已连接'}-{tag}.png"
        win.grab().save(path)
        results.append((tag, win.size().width(), win.size().height(),
                        win.conn_card.qr.width(), win.conn_card.height(),
                        win.track_card.height(), win.control_card.height(), path))
        run(index + 1)

    def done():
        # 边缘缩放：按住左边框往左拖 60px
        win.resize(520, 700)
        QApplication.processEvents()
        before = (win.x(), win.width())
        press(win, 2, win.height() // 2, QMouseEvent.MouseButtonPress)
        press(win, 2, win.height() // 2, QMouseEvent.MouseMove)
        glob_start = QPointF(win.x() + 2, win.y() + win.height() // 2)
        print("缩放前:", before)
        win.resize(520, 700)   # 复位，单独测拖拽
        press(win, 2, win.height() // 2, QMouseEvent.MouseButtonPress)
        move = QMouseEvent(QMouseEvent.MouseMove, QPointF(2, win.height() // 2),
                           QPointF(win.x() - 58, win.y() + win.height() // 2),
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(win, move)
        print("缩放后:", (win.x(), win.width()))
        for row in results:
            print(row)
        print("UI_SCALE =", UI_SCALE)
        app.quit()

    QTimer.singleShot(600, lambda: run(0))
    app.exec()
    bridge.shutdown()


if __name__ == "__main__":
    main()
