import json
from dataclasses import replace
from PySide6.QtCore import QPointF,QPoint,QTimer,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QMessageBox,QLineEdit,QComboBox,QMenu,QPushButton
import numpy as np

from tests_desktop.test_modules import viewer,wait
from application.display import Display
from application.project import read_archive,save
from desktop_qt.trial_image import plot_image
from desktop_qt.picking import Chart


def click(w,i,j):
    c=w.records[i][1]
    pos=w.plot.mapFromScene(w.view.mapViewToScene(QPointF(float(c.xData[j]),float(c.yData[j]))))
    QTest.mouseClick(w.plot.viewport(),Qt.LeftButton,pos=pos)
    wait(w)


def test_point_drag_edit_and_delete(viewer):
    w=viewer
    e=w.editor
    w.view.setXRange(500,700,padding=0)
    w.render()
    wait(w)
    e.toggle.click()
    click(w,1,300)
    assert list(e.marks)==[(1,300)]
    assert w.samples.currentRow()==1
    k=(1,300)
    box,anchor=e.hits[k]
    src=box.center().toPoint()
    dest=src+QPoint(76,56)
    QTest.mousePress(w.plot.viewport(),Qt.LeftButton,pos=src)
    QTest.mouseMove(w.plot.viewport(),dest)
    QTest.mouseRelease(w.plot.viewport(),Qt.LeftButton,pos=dest)
    wait(w)
    assert e.marks[k].dx>60 and e.hits[k][1]==anchor
    def edit():
        d=QApplication.activeModalWidget()
        d.findChild(QLineEdit).setText("峰 A")
        d.findChild(QComboBox).setCurrentIndex(1)
        d.accept()
    QTimer.singleShot(60,edit)
    e.edit(k)
    wait(w)
    assert e.projected()[0]["text"].startswith("峰 A  600.0, ")
    e.toggle.click()
    def remove():
        popup=QApplication.activePopupWidget()
        item=popup.actions()[-1]
        QTest.mouseClick(popup,Qt.LeftButton,pos=popup.actionGeometry(item).center())
    QTimer.singleShot(80,remove)
    QTest.mouseClick(w.plot.viewport(),Qt.RightButton,pos=e.hits[k][0].center().toPoint())
    assert not e.marks
    e.undo()
    assert e.marks[k].note=="峰 A"


def test_transform_cut_save_and_output(viewer,tmp_path,monkeypatch):
    w=viewer
    e=w.editor
    e.toggle.click()
    e.snap.setCurrentIndex(1)
    # 800 is shared by both traces. Resolve exact ties with the active row.
    w.samples.setCurrentRow(1)
    click(w,1,500)
    mark=next(iter(e.marks.values()))
    assert mark.row==1 and abs(mark.index-500)<=1
    w.apply_display(Display("maximum",0,1,.3,(0.,20.),2))
    wait(w)
    data=e.projected()[0]
    assert data["source_x"]==300+mark.index and data["x"]==data["source_x"]+20
    assert data["y"]==w.records[1][1].yData[mark.index]
    w.change(x_max=680)
    wait(w)
    assert not e.projected() and len(e.marks)==1
    w.history_step("undo")
    wait(w)
    assert len(e.projected())==1
    path=tmp_path/"labels.raman"
    save(path,w.capture())
    w.restore(read_archive(path))
    wait(w)
    assert w.editor.projected()==[data]
    w.fit()
    wait(w)
    shot=w.snapshot()
    png=plot_image(w.plot,shot)
    e.visibility()
    plain=plot_image(w.plot,w.snapshot())
    assert png!=plain
    e.visibility()
    out=shot.save(tmp_path,png)
    meta=json.loads((out/"settings.json").read_text(encoding="utf8"))
    assert meta["samples"][1]["details"]["annotations"]==[data]
    w.view.setXRange(500,600,padding=0)
    wait(w)
    other=w.snapshot().save(tmp_path,None)
    assert not json.loads((other/"settings.json").read_text(encoding="utf8"))["samples"][1]["details"]["annotations"]
    monkeypatch.setattr(QMessageBox,"question",lambda *a:QMessageBox.Yes)
    w.remove_sample(0)
    assert e.projected()[0]["row"]==0
    w.reset_session()
    assert not e.marks and not w.journal.past and not w.journal.next


def test_automatic_and_export_preview(viewer,tmp_path,monkeypatch):
    w=viewer
    w.samples.setCurrentRow(0)
    w.editor.toggle.click()
    w.editor.snap.setCurrentIndex(1)
    click(w,0,210)
    manual=set(w.editor.marks)
    def accept():
        d=QApplication.activeModalWidget()
        next(b for b in d.findChildren(QPushButton) if b.text()=="標到主圖").click()
    QTimer.singleShot(75,accept)
    w.peaks()
    wait(w)
    assert manual and manual.issubset(w.editor.marks)
    assert (0,300) in w.editor.marks and (0,500) in w.editor.marks
    QTimer.singleShot(75,accept)
    w.peaks()
    wait(w)
    assert len(w.editor.marks)==3
    hits=[]
    w.directory=tmp_path
    monkeypatch.setattr(QMessageBox,"question",lambda *a:QMessageBox.No)
    def fail(*args):
        raise AssertionError(args[-1])
    monkeypatch.setattr(QMessageBox,"warning",fail)
    def export():
        d=QApplication.activeModalWidget()
        chart=d.findChild(Chart)
        hits.append(len(chart.labels.hits))
        d.accept()
    QTimer.singleShot(160,export)
    w.export_dialog()
    assert hits==[3]
    assert next(tmp_path.glob("Raman-*/plot.png")).stat().st_size>5000


def test_branch_batch_and_lossless_style(viewer,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    w=viewer
    e=w.editor
    w.samples.setCurrentRow(0)
    w.view.setXRange(500,700,padding=0)
    w.render()
    wait(w)
    e.toggle.click()
    click(w,0,300)
    assert list(e.marks)==[(0,300)]
    w.branch()
    wait(w)
    assert len(e.marks)==1 and w.parents=={2:0}
    w.samples.item(0).setCheckState(Qt.Unchecked)
    wait(w)
    assert e.projected()==[]
    click(w,2,300)
    assert len(e.marks)==2
    w.samples.item(0).setCheckState(Qt.Checked)
    wait(w)
    e.commit({k:replace(m,color="#7124af",size=18,style="note",note=f"峰 {m.row}",line=False,
                        dx=25.,dy=-44.) for k,m in e.marks.items()})
    p=tmp_path/"labels.raman"
    save(p,w.capture())
    w.restore(read_archive(p))
    wait(w)
    assert w.editor.marks[(0,300)].color=="#7124af"
    assert w.editor.marks[(2,300)].note=="峰 2"
    monkeypatch.setattr(QFileDialog,"getExistingDirectory",lambda *args:str(tmp_path))
    w.batch(include_original=True)
    outputs=sorted(tmp_path.glob("batch-*/S*/settings.json"))
    assert len(outputs)==3
    for i,path in enumerate(outputs):
        records=json.loads(path.read_text(encoding="utf8"))["samples"]
        marks=records[0]["details"]["annotations"]
        assert [m["text"] for m in marks]==([] if i==1 else [f"峰 {i}"])
        assert (path.parent/"comparison.png").is_file()
    w.editor.visibility()
    assert not any(t.details["annotations"] for t in w.snapshot().traces)
    p=tmp_path/"hide.raman"
    save(p,w.capture())
    w.restore(read_archive(p))
    assert w.editor.hidden and not w.editor.projected()
    w.editor.visibility()
    assert len(w.editor.projected())==2


def test_repeated_detection_keeps_manual_labels(viewer):
    w=viewer
    w.samples.setCurrentRow(1)
    def select():
        d=QApplication.activeModalWidget()
        d.accept()
    QTimer.singleShot(90,select)
    w.peaks()
    wait(w)
    e=w.editor
    assert len(e.marks)==2
    key=(1,300)
    def name():
        d=QApplication.activeModalWidget()
        d.findChild(QLineEdit).setText("Keep")
        d.accept()
    QTimer.singleShot(70,name)
    e.edit(key)
    assert not e.marks[key].auto
    QTimer.singleShot(90,select)
    w.peaks()
    assert len(e.marks)==2 and e.marks[key].note=="Keep"
    w.editor.toggle.click()
    assert len(e.projected())==2
