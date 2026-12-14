"""真机自检：音源=浏览器时，界面能否显示正在播放的哔哩哔哩页面。"""
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app import MainWindow, app_icon
from engine_bridge import EngineBridge


def main() -> None:
    app = QApplication(sys.argv)
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    bridge = EngineBridge(source="browser")
    win = MainWindow(bridge)
    win.apply_source("browser", notify=False)
    bridge.start()
    win.show()

    def shot() -> None:
        win.grab().save("测试-识别哔哩哔哩.png")
        print("曲目标题 =", win.track.title_label.text())
        print("艺人行   =", repr(win.track.artist_label.text()))
        app.quit()

    QTimer.singleShot(4000, shot)
    app.exec()
    bridge.shutdown()


if __name__ == "__main__":
    main()
