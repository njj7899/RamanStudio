from tests_desktop.test_modules import viewer,wait
from tests_desktop.test_studio4 import show
from application.project import save,read_archive
from desktop_qt.preferences import configure
from PySide6.QtCore import Qt,QPoint,QTimer
from PySide6.QtWidgets import QApplication,QComboBox,QDialogButtonBox
from PySide6.QtTest import QTest
import numpy as np

def test_source(viewer,tmp_path):
    w=viewer
    def choose():
        d=QApplication.activeModalWidget()
        boxes=d.findChildren(QComboBox)
        next(b for b in boxes if b.findText("排除（沿用舊版）")>=0).setCurrentIndex(1)
        d.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    QTimer.singleShot(80,choose)
    configure(w)
    assert w.preferences["negative"]==1
    path=tmp_path/"signed.asc"
    path.write_bytes(b"-4 2\n1 -9\n0 0\n1 3\n2 4\n3 5\n4 6\n5 7\n6 22\n7 2\n")
    w.start([path])
    wait(w)
    s=w.records[-1][0]
    np.testing.assert_array_equal(s.x_raw,[-4,0,1,2,3,4,5,6,7])
    assert s.y_raw[2]==-3
    save(tmp_path/"source.raman",w.capture())
    old=path.read_bytes()
    path.write_bytes(b"changed")
    w.restore(read_archive(tmp_path/"source.raman"))
    assert w.preferences["negative"]==1
    assert w.records[-1][0].source_bytes==old
    assert w.records[0][0].import_options["negative"]==0

def test_select(viewer):
    w=viewer
    t=w.catalog
    t.rebuild()
    assert not w.samples.isVisible()
    a,b=[t.visualItemRect(t.nodes[n.uid]).center() for n in w.samples.rows]
    QTest.mousePress(t.viewport(),Qt.LeftButton,pos=a)
    QTest.mouseMove(t.viewport(),b+QPoint(40,4))
    assert t.band and len(t.selectedItems())==2
    QTest.mouseRelease(t.viewport(),Qt.LeftButton,pos=b+QPoint(40,4))
    assert len(t.selectedItems())==2 and t.band is None
    assert len(w.visible_ids())==2

def test_graphics(viewer):
    d=show(viewer)
    try:
        d.tabs.setCurrentIndex(3)
        d.preview()
        c=d.proof
        def pt(u,v):
            return c.pixel(c.fig.axes[0].transAxes.transform((u,v)))
        def click(u,v):
            QTest.mouseClick(c,Qt.LeftButton,pos=pt(u,v))
        d.arm_note(0)
        click(.25,.48)
        assert c.editor
        QTest.keyClicks(c.editor,"Demo")
        QTest.keyClick(c.editor,Qt.Key_Return)
        assert d.objects[0]["text"]=="Demo"
        d.arm_note(1)
        click(.35,.37)
        click(.48,.62)
        assert len(d.objects)==2
        a,b=pt(.12,.75),pt(.55,.27)
        before=d.chart.bounds()
        QTest.mousePress(c,Qt.LeftButton,pos=a)
        QTest.mouseMove(c,b)
        assert c.rubber
        QTest.mouseRelease(c,Qt.LeftButton,pos=b)
        assert c.selected=={0,1}
        np.testing.assert_allclose(d.chart.bounds(),before)
        c.batch("group")
        x=d.objects[0]["x"]
        QTest.keyClick(c,Qt.Key_Right)
        assert d.objects[0]["x"]>x
        c.batch("copy")
        c.batch("paste")
        assert len(d.objects)==4
        QTest.keyClick(c,Qt.Key_Delete)
        assert len(d.objects)==2
        c.undo()
        assert len(d.objects)==4
        d.arm_pointer(2)
        QTest.mousePress(c,Qt.LeftButton,pos=a)
        QTest.mouseMove(c,b)
        QTest.mouseRelease(c,Qt.LeftButton,pos=b)
        assert d.pointer.currentIndex()==0 and d.opts["zoom"].isChecked()
    finally:
        d.close()

def test_styles(viewer,tmp_path):
    from PySide6.QtWidgets import QLineEdit,QDoubleSpinBox
    w=viewer
    w.change(enabled=True)
    wait(w)
    t=w.catalog
    t.rebuild()
    uid=w.samples.item(0).uid
    root=t.nodes[uid]
    root.setExpanded(True)
    raw=t.nodes[uid+"/raw"]
    raw.setCheckState(0,Qt.Checked)
    wait(w)
    def style():
        d=QApplication.activeModalWidget()
        d.findChild(QLineEdit).setText("Source A")
        d.findChild(QDoubleSpinBox).setValue(3)
        d.accept()
    QTimer.singleShot(60,style)
    t.style(0,"raw")
    wait(w)
    shot=w.publication_snapshot()
    assert shot.traces[-1].name=="Source A" and shot.context["widths"][-1]==3
    t.step(False)
    assert w.publication_snapshot().traces[-1].name!="Source A"
    t.step(True)
    assert w.publication_snapshot().traces[-1].name=="Source A"
    t.rebuild()
    t.clearSelection()
    for k in ("raw","baseline"):
        t.nodes[uid+"/"+k].setSelected(True)
    t.curve_chart()
    wait(w)
    assert len(w.publication_snapshot().traces)==2 and not w.visible_ids()
    save(tmp_path/"styled.raman",w.capture())
    w.restore(read_archive(tmp_path/"styled.raman"))
    wait(w)
    assert "Source A" in [tr.name for tr in w.publication_snapshot().traces]

def test_cleaning():
    from core.readers import _clean_spectrum_arrays
    for method,y in enumerate([-2, -8,4]):
        x,v,_=_clean_spectrum_arrays([-1,0,2,2],[5,0,-8,4],dict(duplicates=method))
        assert list(x)==[0,2] and list(v)==[0,y]
    x,v,_=_clean_spectrum_arrays([-1,0,1,2],[7,-1,0,5],dict(negative=1,intensity=2,zero=1))
    assert list(x)==[-1,0,2] and list(v)==[7,0,5]

def test_drag_group(viewer):
    d=show(viewer)
    try:
        d.tabs.setCurrentIndex(3)
        d.preview()
        c=d.proof
        def pt(u,v):
            return c.pixel(c.fig.axes[0].transAxes.transform((u,v)))
        def click(u,v):
            QTest.mouseClick(c,Qt.LeftButton,pos=pt(u,v))
        d.arm_note(1)
        click(.23,.25)
        click(.36,.45)
        d.arm_note(4)
        click(.24,.25)
        click(.64,.33)
        assert len(d.objects)==2
        c.select_set({0,1})
        start=pt(.295,.35)
        before=d.objects[0].copy()
        fixed=d.objects[1].copy()
        QTest.mousePress(c,Qt.LeftButton,pos=start)
        QTest.mouseMove(c,start+QPoint(15,10))
        QTest.mouseRelease(c,Qt.LeftButton,pos=start+QPoint(15,10))
        assert d.objects[0]["x"]!=before["x"]
        assert d.objects[0]["a"]!=before["a"]
        assert d.objects[1]["b"]!=fixed["b"]
        for k in ("x","y","a","end_y"):
            assert d.objects[1][k]==fixed[k]
        c.undo()
        assert d.objects[0]==before and d.objects[1]==fixed
    finally:
        d.close()

def test_source_policy_in_project(viewer,tmp_path):
    w=viewer
    old=w.preferences.copy()
    w.preferences.update(clip=1,lam=123456.,window=13,negative=1,duplicates=2)
    p=tmp_path/"negative.asc"
    x=np.arange(-40,40)
    np.savetxt(p,np.c_[x,np.sin(x/10)])
    w.start([p])
    wait(w)
    assert w.results[-1].recipe.clip and w.results[-1].recipe.window==13
    assert w.results[0].recipe.window==old["window"]
    w.change(enabled=True)
    wait(w)
    assert w.results[-1].baseline is not None
    w.duplicate_chart()
    assert w.preferences["negative"]==1 and w.records[-1][0].source_bytes==p.read_bytes()
    t=w.catalog
    t.move_group([2],["A","B"])
    t.step(False)
    assert t.group_path(2)==[]
    t.step(True)
    assert t.group_path(2)==["A","B"]
