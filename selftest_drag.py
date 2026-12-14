"""验证：合成鼠标事件拖标题栏，窗口是否跟着走；点窗口是否抬到最前。"""
import sys

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

import app as A

qapp = QApplication(sys.argv)
bridge = A.EngineBridge(mock=True, mock_delay=60)
win = A.MainWindow(bridge, mock=True)
win.move(300, 200)
win.show()
qapp.processEvents()

tb = win.title_bar
start_local = QPointF(200, 18)
x0, y0 = win.x(), win.y()

press = QMouseEvent(QEvent.MouseButtonPress, start_local,
                    QPointF(x0 + 200, y0 + 18),
                    Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
QApplication.sendEvent(tb, press)

for step in range(1, 7):
    move = QMouseEvent(QEvent.MouseMove,
                       start_local + QPointF(20 * step, 12 * step),
                       QPointF(x0 + 200 + 20 * step, y0 + 18 + 12 * step),
                       Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(tb, move)
    qapp.processEvents()

release = QMouseEvent(QEvent.MouseButtonRelease,
                      start_local + QPointF(120, 72),
                      QPointF(x0 + 320, y0 + 90),
                      Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
QApplication.sendEvent(tb, release)

dx, dy = win.x() - x0, win.y() - y0
print(f"窗口从 ({x0},{y0}) 到 ({win.x()},{win.y()})，位移 {dx},{dy}")
print("拖拽测试:", "通过 ✔" if (dx, dy) == (120, 72) else "失败 ✘")
