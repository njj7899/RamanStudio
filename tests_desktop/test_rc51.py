from tests_desktop.test_modules import viewer,wait
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt,QPointF,QPoint
from desktop_qt.studio import Studio
from desktop_qt.updates import candidate,enabled
from application.project import save,read_archive
from core.readers import load_spectrum,SpectrumReadError
import numpy as np
import pytest

def test_csv(tmp_path):
    p=tmp_path/"強度.csv"
    p.write_text('index,"X","Y",aux\n1,200,12,4\n2,300,,777\n3,400,14,6\n')
    with pytest.raises(SpectrumReadError):
        load_spectrum(p,options={"finite":1})
    s=load_spectrum(p)
    assert list(s.x_raw)==[200,400] and list(s.y_raw)==[12,14]
    for rows in ("1 1,234\n2 2,345","1,1\n1,2","1,100,10\n2,200,20"):
        p.write_text(rows)
        with pytest.raises(SpectrumReadError):
            load_spectrum(p)

def test_channel(viewer):
    assert not enabled(viewer)
    def release(v):
        return dict(tag_name=v,assets=[dict(state="uploaded",name=f"RamanStudio-{v}-Windows-x64.zip")])
    item=release("v0.1.1")
    assert candidate([item,release("v0.10.1"),release("v0.9.2")])=="v0.10.1"
    for bad in (dict(item,draft=True),dict(item,prerelease=True),dict(item,assets=[]),release("v0.1.0"),release("studio-v6.0.0"),dict(item,tag_name="v9.0.0")):
        assert candidate([bad]) is None

def test_cut_point(viewer,tmp_path):
    w=viewer
    w.change(enabled=True,x_min=440,x_max=720)
    wait(w)
    w.catalog.solo(0,"cut",False)
    wait(w)
    w.view.setRange(xRange=(500,700),yRange=(0,5),padding=0)
    w.editor.toggle.click()
    QTest.qWait(100)
    p=w.view.mapViewToScene(QPointF(600,4)).toPoint()
    QTest.mouseClick(w.plot.viewport(),Qt.LeftButton,pos=p)
    wait(w)
    assert (0,300,"cut") in w.editor.marks
    save(tmp_path/"a.raman",w.capture())
    w.restore(read_archive(tmp_path/"a.raman"))
    wait(w)
    t=w.publication_snapshot().traces[0]
    assert t.details["annotations"][0]["y"]==4
    assert t.details["annotations"][0]["source_x"]==600
    assert t.source=="test0.asc"

def test_drag(viewer):
    d=Studio(viewer,True)
    d.show()
    d.tabs.setCurrentIndex(3)
    d.preview()
    QTest.qWait(150)
    d.arm_note(1)
    d.pick_object(410,15)
    d.pick_object(550,35)
    d.select_note(0)
    for k,other in ((0,"a"),(1,"x")):
        c=d.proof
        ax=c.fig.axes[0]
        old=dict(d.objects[0])
        pos=c.pixel(c.handles(ax,old)[k])
        end=pos+QPoint(26,18)
        QTest.mousePress(c,Qt.LeftButton,pos=pos)
        QTest.mouseMove(c,end)
        QTest.mouseRelease(c,Qt.LeftButton,pos=end)
        QTest.qWait(120)
        assert old[other]==d.objects[0][other] and old!=d.objects[0]
    d.arm_note(4)
    d.pick_object(600,13)
    d.pick_object(800,20)
    assert d.objectlist.currentRow()==1
    assert d.note.text().startswith("ΔX = 200")
    d.note_size.setValue(22)
    assert d.objects[1]["size"]==22
    assert d.proof.fig.axes[0].notes[1][-1].get_fontsize()==22
    d.coords[2].setText("700")
    d.coords[2].setModified(True)
    d.update_note()
    assert d.objects[1]["end_y"]==1 and d.note.text().startswith("ΔX = 100")
    d.close()
