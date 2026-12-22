import os
import time
import sys

import pytest
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pyqtgraph")
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication
from desktop_qt.window import Viewer, CHECK
from desktop_qt import loader


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    view = Viewer()
    view.show()
    app.processEvents()
    yield view
    view.close()
    wait(view)


def wait(window):
    limit = time.monotonic() + 20
    while window.job:
        assert time.monotonic() < limit
        QApplication.processEvents()
        time.sleep(.002)
    QApplication.processEvents()


def sample(path):
    path.write_text("Exposure Time: 1\nAccumulations: 2\n100 12\n200 42\n300 18\n")
    return path


def test_folder_drop_and_display(window, tmp_path, monkeypatch):
    folder = tmp_path/"中文資料"
    folder.mkdir()
    for i in range(10):
        sample(folder/f"s{i}.asc")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path))])
    args = (Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    enter = QDragEnterEvent(QPointF(350, 250), *args)
    drop = QDropEvent(QPointF(350, 250), *args)
    for event in (enter, drop):
        QApplication.sendEvent(window, event)
        assert event.isAccepted()
    wait(window)
    assert len(window.records) == 10 and not window.skipped
    assert window.stack.currentIndex() == 1
    assert window.count.text() == "顯示 10 / 10"
    for s, curve in window.records:
        assert not s.y_raw.flags.writeable
        np.testing.assert_array_equal(curve.xData, [100, 200, 300])
        np.testing.assert_array_equal(curve.yData, [12, 42, 18])
    monkeypatch.setattr(loader, "load_spectrum", lambda *_: pytest.fail("reread"))
    item = window.samples.item(0)
    window.select(False)
    assert window.stack.currentIndex() == 0
    item.setCheckState(CHECK)
    assert window.records[0][1].isVisible()
    assert window.mode.text() == "原始光譜"
    window.view.setXRange(180, 210)
    old = window.view.viewRange()
    window.select(True)
    assert window.view.viewRange() == old
    window.rect.click()
    assert window.view.state["mouseMode"] == window.view.RectMode
    window.fit()
    assert window.view.viewRange()[0][0] <= 100
    callbacks = []
    window.samples.currentRowChanged.connect(callbacks.append)
    window.clear()
    assert not callbacks
    assert not window.records and not window.paths
    assert len(list(folder.glob("*.asc"))) == 10


def test_failed_duplicate_append_and_units(window, tmp_path):
    a = sample(tmp_path/"a.asc")
    bad = tmp_path/"bad.csv"
    bad.write_text("no data")
    window.start([a, a, bad, tmp_path/"missing.asc"])
    wait(window)
    assert window.added == 1 and window.skipped == 3
    window.select(False)
    window.start([a, sample(tmp_path/"second.txt")])
    wait(window)
    assert window.skipped == 1 and window.added == 1
    assert not window.records[0][1].isVisible()
    assert window.records[1][1].isVisible()
    assert window.records[0][0].processed_data is None


def test_excel_and_csv(window, tmp_path):
    import pandas as pd
    table = pd.DataFrame([[100, -2], [200, 3], [300, 11]])
    table.to_excel(tmp_path/"data.xlsx", index=False, header=False)
    table.to_csv(tmp_path/"raw.csv", index=False, header=False)
    window.start([tmp_path])
    wait(window)
    assert len(window.records) == 2
    for s, _ in window.records:
        np.testing.assert_array_equal(s.y_raw, [-2, 3, 11])


@pytest.mark.parametrize("close", [True, False])
def test_interrupt_in_flight(window, tmp_path, monkeypatch, close):
    import threading
    started = threading.Event()
    original = loader.load_spectrum

    def read(path):
        assert threading.current_thread() is not threading.main_thread()
        started.set()
        time.sleep(.05)
        return original(path)

    monkeypatch.setattr(loader, "load_spectrum", read)
    window.start([sample(tmp_path/f"s{i}.asc") for i in range(8)])
    assert started.wait(5)
    if close:
        window.close()
    else:
        window.stop()
    wait(window)
    assert window.cancelled and not window.records
    assert window.isVisible() != close
