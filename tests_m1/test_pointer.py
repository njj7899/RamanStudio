"""Drive the viewport itself, including Qt's wheel and drag event delivery."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pyqtgraph")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop_qt.window import Viewer


def test_viewport(tmp_path):
    app = QApplication.instance() or QApplication([])
    w = Viewer()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    p = tmp_path/"sample.asc"
    p.write_text("200 8\n350 10\n500 12\n700 10\n")
    w.start([p])
    for _ in range(600):
        QTest.qWait(5)
        if not w.job:
            break
    assert w.job is None and len(w.records) == 1
    area = w.plot.viewport()
    center = area.rect().center()
    before = w.view.viewRange()[0]
    wheel = QWheelEvent(center, area.mapToGlobal(center), QPoint(), QPoint(0,120),
                        Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
    app.sendEvent(area, wheel)
    app.processEvents()
    zoomed = w.view.viewRange()[0]
    assert zoomed[1]-zoomed[0] < before[1]-before[0]

    def drag(start):
        # Move back from the toolbar before pressing so Qt delivers a fresh
        # scene hover event even on offscreen Windows runners.
        QTest.mouseMove(area, start, 40)
        QTest.qWait(40)
        QTest.mousePress(area, Qt.LeftButton, Qt.NoModifier, start)
        for step in range(1,6):
            QTest.mouseMove(area, start + QPoint(step*26, step*15), 40)
        QTest.mouseRelease(area, Qt.LeftButton, Qt.NoModifier, start + QPoint(130,75))
        app.processEvents()

    drag(center)
    assert w.view.viewRange()[0][0] != zoomed[0]
    QTest.mouseClick(w.rect, Qt.LeftButton)
    assert w.rect.isChecked()
    assert w.view.state["mouseMode"] == w.view.RectMode
    drag(center - QPoint(60, 35))
    cropped = w.view.viewRange()[0]
    assert cropped[1]-cropped[0] < zoomed[1]-zoomed[0]
    QTest.mouseDClick(area, Qt.LeftButton, Qt.NoModifier, center)
    QTest.mouseRelease(area, Qt.LeftButton, Qt.NoModifier, center)
    app.processEvents()
    assert w.view.viewRange()[0][0] <= 200
    w.close()
