from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QLineEdit, QCheckBox
from tests_desktop.test_modules import viewer, choose, wait


def test_mixed_focus(viewer):
    w=viewer
    m=w.modules
    w.request(w.current.edit([0,1],smoothing="savgol",window=11).edit([1],window=21))
    wait(w)
    m.groups["平滑"].setChecked(True)
    w.panel.ensureWidgetVisible(m.sg)
    old=w.current
    m.sg.setFocus()
    assert w.targets()==[0,1]
    m.sg.editingFinished.emit()
    wait(w)
    assert w.current==old
    m.sg.setFocus()
    m.sg.selectAll()
    QTest.keyClicks(m.sg,"11")
    QTest.keyClick(m.sg,Qt.Key_Return)
    wait(w)
    assert [r.window for r in w.current.recipes]==[11,11]
    w.undo.click()
    wait(w)
    assert w.current==old



def test_tune_drag(viewer):
    from PySide6.QtCore import QPoint
    w=viewer
    m=w.modules
    choose(m.base,"airpls")
    wait(w)
    q=m.tune
    q.checks['lam'].click()
    assert len(q.ys)==3
    slider=q.lam
    w.panel.ensureWidgetVisible(slider)
    QApplication.processEvents()
    old=w.current
    for cancel in (True,False):
        start=QPoint(round(8+(slider.width()-16)*slider.value()/slider.maximum()),slider.height()//2-2)
        QTest.mousePress(slider,Qt.LeftButton,pos=start)
        assert slider.isSliderDown()
        QTest.mouseMove(slider,QPoint(15,start.y()))
        QTest.qWait(175)
        assert w.current==old and slider.sliderPosition()!=slider.value()
        if cancel:QTest.keyClick(slider,Qt.Key_Escape)
        QTest.mouseRelease(slider,Qt.LeftButton,pos=QPoint(15,start.y()))
        wait(w)
        assert (w.current==old)==cancel
    w.undo.click()
    wait(w)
    assert w.current==old
    w.lam.setValue(2345678)
    wait(w)
    assert w.current.recipes[0].lam==2345678
    choose(m.smoothing,"savgol")
    wait(w)
    m.groups["平滑"].setChecked(True)
    q.checks["window"].click()
    assert len(q.ys)==2
    q.sg.setValue(4)
    wait(w)
    assert w.current.recipes[1].window==21

def test_management_and_reopen(viewer,tmp_path,monkeypatch):
    from desktop_qt.lab import Lab
    from PySide6.QtWidgets import QMessageBox
    w=Lab(tmp_path)
    w.show()
    p=w.recipes_ui
    p.write("old",{"lam":2356789.0,"method":"airpls","enabled":True})
    def press(title):
        d=QApplication.activeModalWidget()
        next(b for b in d.findChildren(QPushButton) if b.text()==title).click()
    def fill():
        d=QApplication.activeModalWidget()
        d.findChild(QLineEdit,"recipe_lam").setText("2345999")
        press("儲存")
    def modify():
        QTimer.singleShot(100,fill)
        press("編輯")
        press("關閉")
    btn=next(b for b in w.findChildren(QPushButton) if b.text()=="管理預設")
    assert btn.isEnabled()
    QTimer.singleShot(100,modify)
    btn.click()
    assert p.data["old"]["lam"]==2345999
    w.close()
    w=Lab(tmp_path)
    assert w.recipes_ui.data["old"]["lam"]==2345999
    w.close()

def test_bounds_and_scope(viewer):
    from application.display import Display
    w=viewer
    m=w.modules
    w.request(w.current.edit([0],x_min=400).edit([1],x_min=410))
    wait(w)
    m.groups["資料切割"].setChecked(True)
    QTest.keyClicks(m.cut_high,"850")
    assert len(m.guides["cut"])==2
    m.cut_apply.click()
    wait(w)
    assert [(r.x_min,r.x_max) for r in w.current.recipes]==[(400,850),(410,850)]
    assert not m.guides["cut"]
    w.apply_display(Display("range_maximum",550,650))
    m.groups["歸一化"].setChecked(True)
    m.anchors.click()
    assert [p.pos().x() for p in m.guides["norm"][-1].points()]==[600,600]
    m.cut_high.selectAll()
    QTest.keyClicks(m.cut_high,"450")
    assert not m.cut_apply.isEnabled() and "歸一化" in m.cut_hint.text()
    assert not m.guides["cut"]

def test_exchange(viewer,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QFileDialog,QMessageBox
    from desktop_qt.recipe_editor import manage
    w=viewer
    p=w.recipes_ui
    path=tmp_path/"preset.json"
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *a:(str(path),""))
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *a:(str(path),""))
    monkeypatch.setattr(QMessageBox,"question",lambda *a:QMessageBox.Yes)
    data=dict(lam=1023456,p=.000377,enabled=True,method="asls",clip=False)
    p.write("original",data)
    def press(title):
        d=QApplication.activeModalWidget()
        next(b for b in d.findChildren(QPushButton) if b.text()==title).click()
    def exchange():
        for text in ("匯出…","刪除","匯入…","關閉"):press(text)
    QTimer.singleShot(100,exchange)
    manage(p)
    assert p.data=={"preset":data}
    p.apply_button.click()
    wait(w)
    before=w.current
    assert all(r.lam==data["lam"] and r.p==data["p"] for r in before.recipes)
    p.write(None,None,"preset")
    assert w.current==before and not p.data

def test_mixed_background(viewer):
    w=viewer
    w.request(w.current.edit([0,1],enabled=True).edit([1],lam=9876543,p=.0007))
    wait(w)
    old=w.current
    for field in (w.lam,w.prob):
        field.setFocus()
        QTest.keyClick(field,Qt.Key_Tab)
        wait(w)
        assert w.current==old
    w.preferences["lam"]=2500000
    next(b for b in w.findChildren(QPushButton) if b.text()=="專案預設").click()
    wait(w)
    assert all(r.lam==2500000 for r in w.current.recipes)
    w.undo.click()
    wait(w)
    assert w.current==old

def test_cancel_via_window_shortcut(viewer):
    w=viewer
    choose(w.modules.base,"airpls")
    wait(w)
    old=w.current
    t=w.modules.tune
    t.lam.setSliderDown(True)
    t.lam.setSliderPosition(2)
    assert t.changed and t.drag is t.lam
    w.stop()
    assert not t.lam.isSliderDown() and t.drag is None
    wait(w)
    assert w.current==old and w.lam.value()==old.recipes[0].lam
