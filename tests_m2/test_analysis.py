import os
import time
import sys
import threading
from copy import deepcopy

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pyqtgraph")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop_qt.analysis_window import AnalysisWindow
from desktop_qt import preview_worker
from core.processing import process_spectrum
from core.raman_config import RamanConfig


def until(predicate):
    limit = time.monotonic()+15
    while not predicate():
        assert time.monotonic()<limit
        QTest.qWait(3)
    QApplication.processEvents()


def idle(w):
    until(lambda: not (w.worker or w.job or w.pending))


def save(path, amplitude):
    x = np.arange(350., 900.)
    y = 120 + amplitude * np.exp(-((x-520)/12)**2) + 3*np.sin(x/40)
    np.savetxt(path, np.c_[x,y])
    return path


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    errors=[]
    monkeypatch.setattr(sys,"excepthook",lambda kind,err,tb:errors.append(err))
    w = AnalysisWindow()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    w.start([save(tmp_path/f"sample{i}.asc", 20+i) for i in range(3)])
    idle(w)
    assert len(w.records)==3
    w.view.setXRange(500,700,padding=0)
    yield w
    w.close()
    idle(w)
    assert not errors,errors


def test_output_and_switches(window):
    w=window
    original=[s.y_raw.copy() for s,c in w.records]
    w.correct.click()
    idle(w)
    config=RamanConfig()
    config.processing.normalize_by_time=False
    config.processing.smoothing_enabled=False
    config.processing.clip_negative_corrected=False
    for (s,c),r in zip(w.records,w.results):
        frame=process_spectrum(deepcopy(s),config).processed_data
        np.testing.assert_array_equal(c.yData,frame.corrected.values)
        np.testing.assert_array_equal(r.baseline,frame.background.values)
        assert min(c.yData)<0 and s.processed_data is None
    w.normalize.click()
    idle(w)
    for (_,c),r in zip(w.records,w.results):
        np.testing.assert_array_equal(c.yData,r.intensity/r.intensity.max())
    w.inspect.click()
    assert w.baseline.isVisible() and not w.records[1][1].isVisible()
    np.testing.assert_array_equal(w.baseline.yData,w.results[0].baseline)
    w.inspect.click()
    w.raw.click()
    for (s,c),y in zip(w.records,original):
        np.testing.assert_array_equal(c.yData,y)
        np.testing.assert_array_equal(s.y_raw,y)
    w.raw.click()
    w.clip.click()
    idle(w)
    assert all(min(c.yData)==0 for _,c in w.records)
    np.testing.assert_allclose(w.view.viewRange()[0],[500,700])


def test_local_undo_history_and_mixed_fields(window,monkeypatch):
    w=window
    w.samples.item(2).setCheckState(Qt.Unchecked)
    w.correct.click()
    idle(w)
    assert [r.recipe.enabled for r in w.results]==[True,True,False]
    w.scope.setCurrentIndex(1)
    w.samples.setCurrentRow(1)
    zero,two=w.results[0],w.results[2]
    for lam in (1e4,1e5,1e6):
        w.lam.setValue(lam)
    idle(w)
    assert w.results[0] is zero and w.results[2] is two
    assert len(w.history)==2 and w.results[1].recipe.lam==1e6
    w.scope.setCurrentIndex(0)
    assert "混合" in w.target_text.text()
    w.prob.setValue(.01)
    idle(w)
    assert [r.recipe.lam for r in w.results]==[1e7,1e6,1e7]
    assert [r.recipe.p for r in w.results]==[.01,.01,.001]
    w.undo.click()
    idle(w)
    assert w.results[1].recipe.p==.001
    w.redo.click()
    idle(w)
    assert w.results[1].recipe.p==.01
    def fail(*args):
        raise AssertionError("visibility should not recompute")
    monkeypatch.setattr(preview_worker,'evaluate',fail)
    w.select(False)
    w.select(True)
    assert w.results[2] is two and not w.pending


@pytest.mark.parametrize("operation",["replace","stop","clear","close"])
def test_interrupted_generation(window,monkeypatch,operation):
    w=window
    started=threading.Event()
    release=threading.Event()
    orig=preview_worker.evaluate
    def blocked(*args):
        started.set()
        release.wait(4)
        return orig(*args)
    monkeypatch.setattr(preview_worker,"evaluate",blocked)
    w.correct.click()
    until(started.is_set)
    if operation=="replace":
        w.lam.setValue(2e6)
        w.lam.setValue(3e6)
    else:
        getattr(w,operation)()
    release.set()
    idle(w)
    if operation=="replace":
        assert len(w.history)==1 and all(r.recipe.lam==3e6 for r in w.results)
    else:
        assert not any(r.recipe.enabled for r in w.results)
        assert not w.history
        assert w.isVisible() == (operation!="close")
        if operation=="clear":
            assert not w.results and not w.records


def test_failed_batch_keeps_previous_results(window,tmp_path):
    w=window
    p=tmp_path/"negative.asc"
    p.write_text("100 -1\n200 -4\n300 -2\n")
    w.start([p])
    idle(w)
    old=list(w.results)
    w.normalize.click()
    idle(w)
    assert "未套用" in w.status.text() and w.notes[-1].startswith("negative")
    assert w.results==old and not w.current.normalized and not w.history


def test_append_and_duplicate(window,tmp_path):
    w=window
    w.normalize.click()
    idle(w)
    w.start([tmp_path/"sample0.asc"])
    idle(w)
    assert w.current.normalized
    w.start([save(tmp_path/"next.asc",21)])
    idle(w)
    assert not w.current.normalized
    w.undo.click()
    idle(w)
    assert len(w.results)==4 and all(c.yData.max()==1 for s,c in w.records)
    w.clear()
    w.start([tmp_path/"next.asc"])
    idle(w)
    w.correct.click()
    idle(w)
    w.inspect.click()
    assert w.baseline.isVisible()
