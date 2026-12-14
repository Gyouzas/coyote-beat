"""音源切换自检：预览模式下切到"浏览器"，截图确认菜单与底部文案。"""
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from app import MainWindow, app_icon
from engine_bridge import EngineBridge


def main() -> None:
    app = QApplication(sys.argv)
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    bridge = EngineBridge(mock=True, source="netease", mock_delay=0.6)
    win = MainWindow(bridge, mock=True)
    win.apply_source("netease", notify=False)
    bridge.start()
    win.show()

    shots = []

    def step1() -> None:
        # 打开音源菜单并截图（菜单是独立窗口，需要抓屏幕区域）
        menu = win.title_bar._menu
        for act in menu.actions():
            if act.text().startswith("浏览器"):
                act.setChecked(True)
        pos = win.title_bar.btn_source.mapToGlobal(
            win.title_bar.btn_source.rect().bottomLeft())
        menu.popup(pos)
        QTimer.singleShot(320, step2)

    def step2() -> None:
        menu = win.title_bar._menu
        g = menu.geometry()
        scr = QGuiApplication.primaryScreen()
        dpr = scr.devicePixelRatio()
        pm = scr.grabWindow(0, g.x() - 6, g.y() - 6,
                            g.width() + 12, g.height() + 12)
        pm.save("测试-音源菜单.png")
        shots.append(("菜单", pm.size(), dpr))
        menu.close()
        win.title_bar._pick_source("browser")
        QTimer.singleShot(700, step3)

    def step3() -> None:
        pm = win.grab()
        pm.save("测试-音源已切浏览器.png")
        shots.append(("窗口", pm.size(), 1.0))
        print("footer =", win.footer.text())
        print("source =", win.bridge.source, "| 索引 =", win.bridge._source_dirty)
        print("截图:", shots)
        app.quit()

    QTimer.singleShot(500, step1)
    app.exec()
    bridge.shutdown()


if __name__ == "__main__":
    main()
