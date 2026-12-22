from pathlib import Path
from unittest.mock import patch
import sys
import time
import zipfile
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from application.project import save,read_archive,digest
from application.formal import finalize,legacy
from desktop_qt.projects import Projects,COLORS


def wait(w):
    end=time.monotonic()+90
    while w.job or w.worker or w.pending:
        assert time.monotonic()<end
        QTest.qWait(5)
    QApplication.processEvents()


@pytest.fixture
def project(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    errors=[]
    monkeypatch.setattr(sys,"excepthook",lambda t,e,tb:errors.append(e))
    w=Projects(tmp_path)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    x=np.arange(300.,850.)
    paths=[]
    for i in range(2):
        p=tmp_path/f"測試 {i}.asc"
        np.savetxt(p,np.c_[x,100+np.exp(-((x-510-i)/8)**2)*100])
        paths.append(p)
    w.start(paths)
    wait(w)
    w.correct.click()
    wait(w)
    w.normalize.click()
    wait(w)
    w.decorate(1,"第二筆",QColor("#112233"))
    w.samples.setCurrentRow(1)
    w.samples.item(0).setCheckState(Qt.Unchecked)
    w.view.setXRange(430,630,padding=0)
    yield w
    w.dirty=False
    w.close()
    assert not errors,errors


def test_roundtrip(project,tmp_path):
    w=project
    p=tmp_path/"新專案.raman"
    expected=w.snapshot()
    with patch("desktop_qt.projects.QFileDialog.getSaveFileName",return_value=(str(p),"")):
        assert w.store()
    assert w.store()
    assert len(list((tmp_path/"新專案.raman.history").glob("*.raman")))==1
    w.reset_session()
    w.open_path(p)
    assert w.visible_ids()==[1] and w.focus()==1
    np.testing.assert_allclose(w.view.viewRange(),expected.bounds)
    assert w.colors[1]=="#112233"
    assert w.snapshot().traces[0].name=="第二筆"
    np.testing.assert_array_equal(w.snapshot().traces[0].shown,expected.traces[0].shown)
    w.inspect.click()
    w.write_draft()
    w.draft_job.result(timeout=15)
    obj=read_archive(w.draft_path())
    w.restore(obj)
    assert w.snapshot().mode=="baseline"


def test_failure(project,tmp_path):
    p=tmp_path/"a.raman"
    obj=project.capture()
    hash1=save(p,obj)
    with pytest.raises(OSError):
        save(p,obj,"stale")
    with patch("application.project.os.fsync",side_effect=OSError("full")),pytest.raises(OSError):
        save(p,obj,hash1)
    assert digest(p.read_bytes())==hash1
    with zipfile.ZipFile(p,"a") as z:
        z.comment=b"corrupt"
    with pytest.raises(ValueError):
        read_archive(p)


def test_formal(project,tmp_path):
    obj=finalize(project.capture())
    assert all(r["result"] for r in obj.lineage["refs"])
    assert finalize(obj) is obj
    saved=tmp_path/"正式.raman"
    save(saved,obj)
    assert read_archive(saved).valid_lineage()
    old=tmp_path/"legacy.zip"
    old.write_bytes(obj.bundle)
    imported=legacy(old,COLORS)
    assert old.read_bytes()==obj.bundle and len(imported.entries)==2
    assert all(not e.result.recipe.enabled for e in imported.entries)
    obj.entries[0].spectrum.metadata.exposure_s=123
    assert not obj.valid_lineage()
