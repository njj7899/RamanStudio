from PySide6.QtCore import QPoint,QPointF,Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication,QPushButton
from PySide6.QtTest import QTest
from tests_desktop.test_modules import viewer,wait,choose

def wheel(widget,delta=-120):
    p=widget.rect().center()
    ev=QWheelEvent(QPointF(p),QPointF(widget.mapToGlobal(p)),QPoint(),QPoint(0,delta),
                   Qt.NoButton,Qt.NoModifier,Qt.ScrollUpdate,False)
    QApplication.sendEvent(widget,ev)
    QApplication.processEvents()

def test_zero_to_one(viewer):
    w=viewer
    choose(w.modules.base,"airpls")
    wait(w)
    from application.display import Display
    w.apply_display(Display("maximum"))
    uid=w.samples.item(1).uid
    for suffix in ("/relative","","/baseline","/raw"):
        w.select(False)
        QTest.qWait(210)
        assert w.stack.currentIndex()==0
        for on in (True,False,True):
            n=w.catalog.nodes[uid+suffix]
            n.setCheckState(0,Qt.Checked if on else Qt.Unchecked)
            QTest.qWait(200)
            assert w.stack.currentIndex()==int(on),(suffix,on,w.count.text(),w.visible_ids())
            assert w.plot.isVisible()==on
            if suffix in ("","/relative"):
                assert w.records[1][1].isVisible()==on
                assert w.visible_ids()==([1] if on else [])
            else:assert bool(w.catalog.lines)==on

def test_wheel(viewer):
    w=viewer
    m=w.modules
    w.resize(1100,650)
    choose(m.base,"asls")
    wait(w)
    for field in (m.base,w.scope,m.method,m.smoothing,w.lam,w.prob,m.tune.lam):
        w.panel.ensureWidgetVisible(field)
        field.setFocus()
        read=field.currentIndex if hasattr(field,"currentIndex") else field.value
        before=read()
        wheel(field)
        assert read()==before,field
    assert m.tune.sg.left.isHidden() and m.tune.sg.right.isHidden()
    from PySide6.QtWidgets import QDialog,QComboBox
    dialog=QDialog(w)
    box=QComboBox(dialog)
    box.addItems(["a","b"])
    dialog.show()
    wheel(box)
    assert box.currentIndex()==0
    dialog.close()
    assert not any("預設 ▾" in b.text() for b in w.findChildren(QPushButton))
