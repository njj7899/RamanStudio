import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from pathlib import Path
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from desktop_qt.lab import Lab
from application.project import save,read_archive
import time
import numpy as np


def idle(w):
    end=time.monotonic()+60
    while w.pending or w.worker or w.job:
        assert time.monotonic()<end
        QTest.qWait(10)
    QApplication.processEvents()


def test_notebook(tmp_path):
    app=QApplication.instance() or QApplication([])
    w=Lab(tmp_path)
    w.show()
    paths=[]
    for i in range(3):
        x=np.arange(100,801,1+i)
        path=tmp_path/f"s{i}.asc"
        np.savetxt(path,np.c_[x,100+np.sin(x/10)])
        paths.append(path)
    w.start(paths)
    idle(w)
    w.duplicate_chart()
    original,second=w.order
    w.request(w.current.edit([0],x_min=350,x_max=710))
    idle(w)
    w.request(w.current.edit([1],x_min=350,x_max=710))
    idle(w)
    assert w.results[1].recipe.x_min==350
    w.switch(original)
    assert not w.results[1].recipe.cropped
    w.switch(second)
    w.history_step("undo")
    idle(w)
    assert not w.results[1].recipe.cropped and w.results[0].recipe.cropped
    w.history_step("redo")
    idle(w)
    path=tmp_path/"test.raman"
    save(path,w.capture())
    w.restore(read_archive(path))
    assert w.results[1].recipe.cropped
    w.switch(original)
    assert not w.results[0].recipe.cropped
    w.dirty=False
    w.close()



def test_selective_dialog(tmp_path):
    from PySide6.QtCore import QTimer,Qt
    from PySide6.QtWidgets import QListWidget,QLineEdit,QDialogButtonBox
    from desktop_qt.transfer import plan
    import pytest
    app=QApplication.instance() or QApplication([])
    w=Lab(tmp_path)
    w.show()
    paths=[]
    for i in range(3):
        x=np.arange(100,801,1+i)
        path=tmp_path/f"s{i}.asc"
        np.savetxt(path,np.c_[x,100+np.sin(x/10)])
        paths.append(path)
    w.start(paths)
    idle(w)
    w.request(w.current.edit([0],x_min=350,x_max=710).edit([1],smoothing="simple"))
    idle(w)
    w.samples.item(1).setCheckState(Qt.Unchecked)
    w.batch_ids={w.samples.item(1).uid}
    w.scope.setCurrentIndex(2)
    assert w.targets()==[1] and w.visible_ids()==[0,2]
    state=w.current
    with pytest.raises(ValueError):
        plan(w,[1,2],{"x_min":799})
    assert w.current==state
    assert plan(w,[1],{"x_min":0})[2]
    def apply():
        d=app.activeModalWidget()
        d.findChildren(QLineEdit)[-1].setText("共同切割")
        d.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    QTimer.singleShot(150,apply)
    QTimer.singleShot(2000,lambda:app.activeModalWidget() and app.activeModalWidget().reject())
    w.copy_settings(0)
    idle(w)
    assert w.current==state.edit([1],x_min=350,x_max=710)
    assert w.templates["共同切割"]==dict(x_min=350,x_max=710)
    w.duplicate_chart()
    assert w.targets()==[1] and w.visible_ids()==[0,2]
    w.dirty=False
    w.close()
