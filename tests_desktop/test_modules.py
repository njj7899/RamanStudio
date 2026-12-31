import os
import sys
import time
import pytest
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import Qt,QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QPushButton,QCheckBox,QLineEdit
from application.project import read_archive,save
from desktop_qt.lab import Lab


def wait(w):
    deadline=time.monotonic()+60
    while w.pending or w.worker or w.job:
        assert time.monotonic()<deadline
        QTest.qWait(5)
    QApplication.processEvents()


def choose(box,value):
    index=box.findData(value)
    assert index>=0
    box.setCurrentIndex(index)
    box.activated.emit(index)


@pytest.fixture
def viewer(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    errors=[]
    monkeypatch.setattr(sys,"excepthook",lambda t,e,tb:errors.append(e))
    w=Lab(tmp_path)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    files=[]
    for i in range(2):
        x=np.arange(300.,901.)
        y=1.+(i+1)*3*np.exp(-((x-600)/9)**2)+50*np.exp(-((x-800)/10)**2)
        path=tmp_path/f"test{i}.asc"
        np.savetxt(path,np.c_[x,y])
        files.append(path)
    w.start(files)
    wait(w)
    yield w
    wait(w)
    w.dirty=False
    w.close()
    assert not errors,errors


def test_range_module_and_export(viewer,tmp_path):
    w=viewer
    m=w.modules
    choose(m.method,"range_maximum")
    assert m.interval.isVisible()
    m.fill((500,700))
    m.apply_button.click()
    w.view.setXRange(755,855,padding=0)
    w.render()
    for t in w.snapshot().traces:
        mask=(t.x>=500)&(t.x<=700)
        assert t.shown[mask].max()==1 and t.shown.max()>1
        assert t.details["divisor"]==t.raw[mask].max()
    m.groups["歸一化"].click()
    assert not m.interval.isVisible()
    m.groups["歸一化"].click()
    assert m.interval.isVisible()
    p=tmp_path/"view.raman"
    save(p,w.capture())
    w.restore(read_archive(p))
    assert m.method.currentData()=="range_maximum"
    assert float(m.low.text())==500
    m.fill((100,200))
    m.apply_button.click()
    assert m.problem.isVisible() and w.display.low==500
    m.use_view()
    m.apply_button.click()
    assert w.display.low==755
    choose(m.method,"maximum")
    assert w.snapshot().traces[0].shown.max()==1
    choose(m.method,"none")
    assert w.snapshot().unit=="counts"


def test_axis_independence(viewer):
    w=viewer
    w.view.setYRange(-.123456789012345,133.345678912345,padding=0)
    before=w.view.viewRange()[1]
    checks=[]
    def edit():
        d=QApplication.activeModalWidget()
        try:
            # Only an explicit Y hold for stage changes. Editing X must never enable it.
            boxes=d.findChildren(QCheckBox)
            checks.append([(b.text(),b.isChecked()) for b in boxes]==[("切換處理樹曲線時固定 Y 範圍",False)])
            from PySide6.QtWidgets import QLineEdit
            assert not any("500" in b.text() for b in d.findChildren(QPushButton))
            lo,hi=d.findChildren(QLineEdit)[:2]
            lo.setText("500")
            hi.setText("700")
        finally:
            d.accept()
    QTimer.singleShot(50,edit)
    w.axes.click()
    assert checks==[True]
    assert w.view.viewRange()==[[500,700],before]
    assert not w.catalog.keep_y
    def adjust():
        d=QApplication.activeModalWidget()
        try:
            next(b for b in d.findChildren(QPushButton) if b.text()=="自動調整 Y").click()
        finally:
            d.accept()
    QTimer.singleShot(50,adjust)
    w.axes.click()
    x,y=w.view.viewRange()
    assert x==[500,700] and 7<y[1]<10


def test_modules_sync(viewer):
    w=viewer
    m=w.modules
    choose(m.base,"airpls")
    wait(w)
    assert not w.prob.isVisible()
    m.groups["平滑"].click()
    choose(m.smoothing,"savgol")
    wait(w)
    assert m.sg.isVisible()
    assert all(r.recipe.method=="airpls" and r.recipe.smoothing=="savgol" for r in w.results)
    w.undo.click()
    wait(w)
    assert m.smoothing.currentData()=="none"
    choose(m.base,"asls")
    wait(w)
    assert w.prob.isVisible()
    assert w.panel.horizontalScrollBar().maximum()==0
