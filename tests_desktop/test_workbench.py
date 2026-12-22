import json
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pytest
from PySide6.QtCore import QTimer,Qt,QPointF
from PySide6.QtWidgets import QApplication,QPushButton,QFileDialog,QInputDialog,QMessageBox,QLineEdit
from PySide6.QtTest import QTest

from application.display import Display
from application.project import read_archive
from desktop_qt.picking import Chart
from tests_desktop.test_modules import viewer,choose,wait


def point(plot,x):
    vb=plot.getViewBox()
    y=sum(vb.viewRange()[1])/2
    pos=plot.mapFromScene(vb.mapViewToScene(QPointF(x,y)))
    QTest.mouseClick(plot.viewport(),Qt.LeftButton,pos=pos)


def test_pick_raw_and_display(viewer):
    w=viewer
    w.samples.setCurrentRow(0)
    w.apply_display(Display(shifts=(20,0)))
    w.pick("cut")
    point(w.plot,720)
    point(w.plot,520)
    assert abs(float(w.modules.cut_low.text())-500)<=1
    assert abs(float(w.modules.cut_high.text())-700)<=1
    assert not w.results[0].recipe.cropped
    w.pick("cut_low")
    point(w.plot,550)
    assert abs(float(w.modules.cut_low.text())-530)<=1
    choose(w.modules.method,"range_maximum")
    w.pick("norm")
    point(w.plot,520)
    point(w.plot,720)
    assert abs(float(w.modules.low.text())-520)<=1
    w.modules.apply_button.click()
    assert w.display.method=="range_maximum"
    w.pick("view")
    point(w.plot,500)
    point(w.plot,700)
    np.testing.assert_allclose(w.view.viewRange()[0],[500,700],atol=1)


def test_library(viewer,tmp_path,monkeypatch):
    w=viewer
    monkeypatch.setattr(QInputDialog,"getText",lambda *a,**k:("本機測試",True))
    assert w.store()
    path=w.path
    assert path.parent==w.library and path.is_file()
    w.branch()
    assert w.store() and w.path==path
    assert len(read_archive(path).entries)==3
    out=tmp_path/"分享.raman"
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *a,**k:(str(out),""))
    w.export_project()
    assert w.path==path and not w.dirty
    w.reset_session()
    QTimer.singleShot(50,lambda:QApplication.activeModalWidget().accept())
    w.open_file()
    assert w.path==path and w.parents=={2:0}
    w.open_path(out)
    assert w.path is None and w.dirty
    before=out.read_bytes()
    monkeypatch.setattr(QInputDialog,"getText",lambda *a,**k:("再編輯",True))
    assert w.store()
    assert w.path.parent==w.library and out.read_bytes()==before
    monkeypatch.setattr(QInputDialog,"getText",lambda *a,**k:("../bad",True))
    with pytest.raises(ValueError):
        w.store(copy=True)


def test_export_selection(viewer,tmp_path,monkeypatch):
    w=viewer
    w.directory=tmp_path
    original=w.view.viewRange()
    monkeypatch.setattr(QMessageBox,"question",lambda *a:QMessageBox.No)
    def select():
        d=QApplication.activeModalWidget()
        chart=d.findChild(Chart)
        point(chart.plot,510)
        point(chart.plot,680)
        d.accept()
    QTimer.singleShot(100,select)
    w.export_dialog()
    meta=json.loads(next(tmp_path.glob("Raman-*/settings.json")).read_text(encoding="utf8"))
    assert meta["csv_range"]=="view"
    np.testing.assert_allclose(meta["plot_xy"][0],[510,680],atol=1)
    np.testing.assert_allclose(w.view.viewRange(),original)


def test_overlay_preview(viewer):
    w=viewer
    seen=[]
    def edit():
        d=QApplication.activeModalWidget()
        chart=d.findChild(Chart)
        next(b for b in d.findChildren(QPushButton) if b.text()=="自動瀑布").click()
        seen.append(chart.curves[1].yData[0]>w.records[1][1].yData[0])
        d.reject()
    QTimer.singleShot(70,edit)
    w.overlay()
    assert seen==[True] and w.display.offset==0


def click_button(dialog,title):
    next(b for b in dialog.findChildren(QPushButton) if b.text()==title).click()


def test_overlay_align_and_slider(viewer):
    from PySide6.QtWidgets import QSlider
    w=viewer
    w.samples.setCurrentRow(0)
    def edit():
        d=QApplication.activeModalWidget()
        chart=d.findChild(Chart)
        try:
            click_button(d,"兩點對齊")
            point(chart.plot,600)
            point(chart.plot,620)
            d.findChildren(QSlider)[-1].setValue(28)
            click_button(d,"自動瀑布")
        finally:
            d.accept()
    QTimer.singleShot(80,edit)
    w.overlay()
    assert abs(w.display.shift(0)-20)<=1 and w.display.shift(1)==0
    assert w.display.width==pytest.approx(2.8) and w.display.offset>0


def test_peak_tools_without_fitting(viewer):
    assert not hasattr(viewer,"start_fit")
    assert not hasattr(viewer,"fit_history")
    assert not any("擬合" in a.text() for a in viewer.tools.actions())
    assert callable(viewer.peaks)


def test_batch_and_origin(viewer,tmp_path,monkeypatch):
    w=viewer
    saved=w.view.viewRange()
    def select():
        d=QApplication.activeModalWidget()
        c=d.findChild(Chart)
        point(c.plot,520)
        point(c.plot,650)
        d.accept()
    frames=[]
    monkeypatch.setattr(w,"write_table",lambda frame,stem:frames.append(frame))
    QTimer.singleShot(100,select)
    w.export_origin()
    assert 129<=len(frames[0])<=133
    monkeypatch.setattr(QFileDialog,"getExistingDirectory",lambda *a:str(tmp_path))
    QTimer.singleShot(100,select)
    w.batch_dialog()
    files=list(tmp_path.glob("batch-*/S*/settings.json"))
    assert len(files)==2
    for f in files:
        meta=json.loads(f.read_text(encoding="utf8"))
        assert meta["csv_range"]=="view"
        np.testing.assert_allclose(meta["plot_xy"][0],[520,650],atol=1)
    np.testing.assert_allclose(w.view.viewRange(),saved)


def test_cancel_and_single_point(viewer):
    w=viewer
    w.pick("cut")
    point(w.plot,550)
    QTest.mouseClick(w.plot.viewport(),Qt.RightButton,pos=w.plot.viewport().rect().center())
    assert not w.picker.active and not w.modules.cut_low.text()
    w.pick("cut_high")
    point(w.plot,620)
    assert abs(float(w.modules.cut_high.text())-620)<=1
    assert not w.modules.cut_low.text()
    w.modules.cut_apply.click()
    wait(w)
    assert w.results[0].recipe.x_min is None
    assert abs(w.results[0].recipe.x_max-620)<=1
