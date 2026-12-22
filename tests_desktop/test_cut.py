"""A bright reflection outside the kept interval must never enter analysis."""
import csv
import json
import os
import sys
import time
import numpy as np
import pytest
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from application.preview import Recipe,Preview,evaluate
from application.formal import finalize,unpack
from application.project import save,read_archive
from application.formal import check_source
from application.display import Display,origin
from core.models import Spectrum
from core.processing import process_spectrum
from desktop_qt.lab import Lab


def idle(w):
    end=time.monotonic()+60
    while w.job or w.worker or w.pending:
        assert time.monotonic()<end
        QTest.qWait(5)
    QApplication.processEvents()


@pytest.fixture
def lab(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    errors=[]
    monkeypatch.setattr(sys,"excepthook",lambda t,e,tb:errors.append(e))
    w=Lab(tmp_path)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    files=[]
    for i in range(2):
        x=np.arange(100.,901.-100*i)
        y=15.+0.05*x+60*np.exp(-((x-555)/15)**2)
        y[x<300]+=1e6
        path=tmp_path/f"反射 {i}.asc"
        np.savetxt(path,np.c_[x,y])
        files.append(path)
    w.start(files)
    idle(w)
    yield w
    idle(w)
    w.dirty=False
    w.close()
    assert not errors,errors


def cut(w,lo="",hi=""):
    m=w.modules
    m.cut_low.setText(str(lo))
    m.cut_high.setText(str(hi))
    m.preview_cut()
    assert m.cut_apply.isEnabled(),m.cut_hint.text()
    m.cut_apply.click()
    idle(w)


def test_crop_before_processing(lab):
    w=lab
    w.change(enabled=True,smoothing="savgol")
    idle(w)
    cut(w,300,700)
    for i,(s,c) in enumerate(w.records):
        mask=(s.x_raw>=300)&(s.x_raw<=700)
        ref=process_spectrum(Spectrum(s.metadata,s.x_raw[mask],s.y_raw[mask]),
                             Recipe(enabled=True,smoothing="savgol").config()).processed_data
        np.testing.assert_array_equal(c.xData,ref.raman_shift_aligned)
        np.testing.assert_array_equal(c.yData,ref.corrected)
        np.testing.assert_array_equal(w.results[i].baseline,ref.background)
        assert s.y_raw.max()>1e6
    w.inspect.click()
    assert len(w.baseline.xData)==401
    assert w.baseline.xData[0]==300 and w.baseline.xData[-1]==700
    assert w.point_text(0,0).startswith("原始 30")
    w.inspect.click()
    w.raw.click()
    for t,(source,_) in zip(w.snapshot().traces,w.records):
        keep=(source.x_raw>=300)&(source.x_raw<=700)
        np.testing.assert_array_equal(t.shown,source.y_raw[keep])
        np.testing.assert_array_equal(t.raw,t.shown)
    w.raw.click()
    w.apply_display(Display("maximum",0,1,.25,(10.,0.)))
    shot=w.snapshot()
    assert shot.traces[0].x[0]==310
    assert shot.traces[0].raw_x[0]==300
    assert shot.traces[0].shown.max()==1.
    assert len(origin(shot,False))==401


def test_one_sided_undo_and_recut(lab):
    w=lab
    w.scope.setCurrentIndex(1)
    cut(w,400)
    assert len(w.records[0][1].xData)==501
    assert len(w.records[1][1].xData)==701
    w.undo.click()
    idle(w)
    assert w.records[0][1].xData[0]==100
    w.redo.click()
    idle(w)
    assert w.records[0][1].xData[0]==400
    cut(w,"",600)
    x=w.records[0][1].xData
    assert (x[0],x[-1])==(100,600)
    cut(w,200,700)
    np.testing.assert_array_equal(w.records[0][1].xData,np.arange(200.,701.))
    w.modules.cut_reset.click()
    idle(w)
    np.testing.assert_array_equal(w.records[0][1].xData,w.records[0][0].x_raw)


def test_group_invalid(lab):
    w=lab
    m=w.modules
    for lo,hi in [(810,880),(700,600),(400,400.1),("nan",800),("abc","")]:
        m.cut_low.setText(str(lo))
        m.cut_high.setText(str(hi))
        m.apply_cut()
        assert not m.cut_apply.isEnabled() and not w.pending
    w.apply_display(Display("range_maximum",500,700))
    m.cut_low.setText("740")
    m.cut_high.clear()
    m.apply_cut()
    assert not m.cut_apply.isEnabled()
    assert all(not r.recipe.cropped for r in w.results)


def test_crop_only_export_recovery_and_formal(lab,tmp_path):
    w=lab
    cut(w,300)
    w.view.setXRange(500,700,padding=0)
    shot=w.snapshot()
    out=shot.save(tmp_path,None)
    with (out/"spectra.csv").open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.reader(f))
    assert len(rows)==602 and float(rows[1][0])==300 and float(rows[-1][0])==900
    assert json.loads((out/"settings.json").read_text(encoding="utf8"))["samples"][0]["processing"]["x_min"]==300
    pr=finalize(w.capture())
    path=tmp_path/"cut.raman"
    save(path,pr)
    restored=read_archive(path)
    ws=unpack(restored.bundle,tmp_path)
    assert check_source(ws,restored,0)
    w.restore(restored)
    assert len(w.snapshot().traces[0].x)==601
    assert len(w.records[0][0].x_raw)==801
    assert w.capture().valid_lineage()
    w.modules.cut_reset.click()
    idle(w)
    assert not w.capture().valid_lineage()
    assert w.snapshot().traces[0].raw.max()>1e6
