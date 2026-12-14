"""布局重叠自检：多种窗口尺寸下检查卡片之间有没有互相压住。"""
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app import MainWindow, app_icon
from engine_bridge import EngineBridge

SIZES = [(499, 790), (640, 1000), (900, 840), (760, 700), (400, 714), (1100, 900)]


def main() -> None:
    app = QApplication(sys.argv)
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    bridge = EngineBridge(mock=True, mock_delay=999)
    win = MainWindow(bridge, mock=True)
    bridge.start()
    win.show()
    cards = [win.title_bar, win.conn_card, win.track_card, win.control_card,
             win.volume_card, win.footer]

    def check(index=0):
        if index >= len(SIZES):
            app.quit()
            return
        w, h = SIZES[index]
        win.resize(w, h)
        QTimer.singleShot(260, lambda: verify(w, h, index))

    def verify(w, h, index):
        geo = [(c.objectName() or type(c).__name__, c.y(), c.height()) for c in cards]
        problems = []
        for a, b in zip(cards, cards[1:]):
            if a.y() + a.height() > b.y() + 1:
                problems.append(f"{type(a).__name__} 底 {a.y()+a.height()} > "
                                f"{type(b).__name__} 顶 {b.y()}")
        bottom = cards[-1].y() + cards[-1].height()
        print(f"[{w}x{h}] 实际 {win.width()}x{win.height()} "
              f"| 内容底 {bottom} | {'重叠: ' + '; '.join(problems) if problems else 'OK'}")
        if problems or bottom > win.height():
            print("   ", geo)
        check(index + 1)

    QTimer.singleShot(400, lambda: check(0))
    app.exec()
    bridge.shutdown()


if __name__ == "__main__":
    main()
