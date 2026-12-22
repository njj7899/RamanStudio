import csv
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QPushButton
from PySide6.QtTest import QTest
from desktop_qt.trial import Trial, plot_image


def idle(w):
    end = time.monotonic()+60
    while w.pending or w.worker or w.job:
        assert time.monotonic()<end
        QTest.qWait(3)
    QApplication.processEvents()


@pytest.fixture
def trial(tmp_path,monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    errors = []
    monkeypatch.setattr(sys,"excepthook",lambda t,e,tb:errors.append(e))
    w = Trial()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    files = []
    for i in range(4):
        x = np.arange(350.,901.,1+i*.25)
        y = 80 + x/40 + (i+1)*40*np.exp(-((x-530-i*31)/8)**2)
        path = tmp_path/f"光譜 {i}.asc"
        np.savetxt(path, np.c_[x,y])
        files.append(path)
    w.start(files)
    assert not w.send.isEnabled()
    idle(w)
    assert len(w.records)==4
    w.directory = tmp_path/"exports"
    yield w
    idle(w)
    w.close()
    assert not errors


def test_mixed_grids(trial):
    w = trial
    w.correct.click()
    assert not w.send.isEnabled() and not w.copy_plot.isEnabled()
    with pytest.raises(ValueError):
        w.snapshot()
    idle(w)
    w.normalize.click()
    idle(w)
    w.samples.item(2).setCheckState(Qt.Unchecked)
    w.decorate(0, "=1+2,薄膜", QColor("#662288"))
    w.view.setXRange(500,700,padding=0)
    s = w.snapshot()
    assert s.unit=="relative" and [t.number for t in s.traces]==[1,2,4]
    w.directory.mkdir()
    dest = s.save(w.directory, None, True, True)
    meta = json.loads((dest/"settings.json").read_text(encoding="utf8"))
    assert meta["samples"][0]["color"]=="#662288"
    with (dest/"spectra.csv").open(encoding="utf-8-sig",newline="") as f:
        table = list(csv.reader(f))
    assert table[0][0].startswith("S1 | =1+2,薄膜")
    assert len(table[0])==15
    for j,t in enumerate(s.traces):
        m = (t.x>=500)&(t.x<=700)
        for k,values in enumerate([t.x,t.raw,t.preview.baseline,t.preview.intensity,t.shown]):
            got = [float(row[5*j+k]) for row in table[1:] if row[5*j+k]]
            np.testing.assert_array_equal(got,values[m])
    assert not (dest/"plot.png").exists()
    assert s.save(w.directory,None)!=dest


def test_modes(trial):
    w = trial
    w.correct.click()
    idle(w)
    w.normalize.click()
    idle(w)
    w.raw.click()
    assert w.snapshot().unit=="counts"
    for t in w.snapshot().traces:
        np.testing.assert_array_equal(t.raw,t.shown)
    w.inspect.click()
    assert len(w.snapshot().traces)==1 and w.snapshot().mode=="baseline"
    w.inspect.click()
    assert w.snapshot().unit=="relative"
    w.select(False)
    assert not w.send.isEnabled()
    w.clear()
    assert not w.sources and not w.colors


def test_rollback(trial):
    w = trial
    w.directory.mkdir()
    w.view.setXRange(100,200,padding=0)
    with pytest.raises(ValueError):
        w.snapshot().save(w.directory,None,True,True)
    with pytest.raises(OSError):
        w.snapshot().save(w.directory,QImage())
    assert not list(w.directory.iterdir())


def test_dialog(trial,monkeypatch):
    w = trial
    def preset():
        d = QApplication.activeModalWidget()
        assert not any("500" in b.text() for b in d.findChildren(QPushButton))
        lo,hi=d.findChildren(QLineEdit)[:2]
        lo.setText("500")
        hi.setText("700")
        d.accept()
    QTimer.singleShot(50,preset)
    w.axes.click()
    assert w.view.viewRange()[0]==[500,700]
    def rename():
        d = QApplication.activeModalWidget()
        d.findChild(QLineEdit).setText("測試名稱")
        d.accept()
    QTimer.singleShot(50,rename)
    w.rename.click()
    assert w.snapshot().traces[0].name=="測試名稱"
    monkeypatch.setattr(QMessageBox,"question",lambda *_: QMessageBox.No)
    QTimer.singleShot(50,lambda: QApplication.activeModalWidget().accept())
    w.send.click()
    image = QImage(str(next(w.directory.glob("*/plot.png"))))
    assert image.width()==2200
    assert next(w.directory.glob("*/spectra.csv")).stat().st_size>1000


def test_clipboard(trial,monkeypatch):
    images = []
    class FakeClipboard:
        def setImage(self,image):
            images.append(image)
    monkeypatch.setattr(QApplication,"clipboard",lambda:FakeClipboard())
    trial.copy_plot.click()
    assert images[0].width()==2200
