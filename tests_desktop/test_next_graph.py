import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import time
import numpy as np
from PySide6.QtCore import QPointF,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from desktop_qt.lab import Lab
from desktop_qt.trial_image import plot_image


def test_curve_selection_and_style(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    w=Lab(tmp_path)
    w.resize(1400,820)
    w.show()
    try:
        x=np.arange(100,800)
        paths=[]
        for i in range(2):
            path=tmp_path/f"s{i}.asc"
            np.savetxt(path,np.c_[x,10+20*i+np.cos(x/10)])
            paths.append(path)
        w.start(paths)
        until=time.monotonic()+70
        while w.pending or w.job or w.worker:
            assert time.monotonic()<until
            QTest.qWait(10)
        w.duplicate_chart()
        w.samples.setCurrentRow(0)
        uid=w.samples.item(1).uid
        w.widths[uid]=2.5
        w.render()
        QTest.qWait(100)
        curve=w.records[1][1]
        point=w.view.mapViewToScene(QPointF(float(curve.xData[250]),float(curve.yData[250])))
        viewport=w.plot.viewport()
        QTest.mouseClick(viewport,Qt.LeftButton,pos=point.toPoint())
        QTest.qWait(100)
        assert w.focus()==1
        hooks=[]
        monkeypatch.setattr(w,"edit",lambda:hooks.append("edit"))
        QTest.mouseDClick(viewport,Qt.LeftButton,pos=point.toPoint())
        QTest.qWait(100)
        QTest.mouseRelease(viewport,Qt.LeftButton,pos=point.toPoint())
        QTest.qWait(150)
        assert hooks==["edit"]
        shot=w.snapshot()
        assert shot.context["widths"][1]==2.5
        assert not plot_image(w.plot,shot).isNull()
        assert curve.curve.opts["pen"].widthF()==2.5
        w.switch(w.order[0])
        assert not w.widths
    finally:
        w.dirty=False
        w.close()
