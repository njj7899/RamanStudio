import json
import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from application.formal import finalize,unpack
from application.project import save,read_archive
from application.formal import check_source
from desktop_qt.trial_image import plot_image
from tests_desktop.test_cut import lab,cut,idle


def test_branch_roundtrip(lab,tmp_path):
    w=lab
    w.samples.setCurrentRow(0)
    cut(w,300)
    from PySide6.QtWidgets import QApplication
    # The offscreen platform has no window manager to activate the test window.
    QApplication.setActiveWindow(w)
    QTest.keyClick(w,Qt.Key_D,Qt.ControlModifier)
    idle(w)
    assert w.parents=={2:0} and w.targets()==[2]
    assert w.colors[0]!=w.colors[2]
    cut(w,400,700)
    assert w.results[0].recipe.x_min==300
    w.history_step("undo")
    idle(w)
    assert w.results[2].recipe.x_min==300
    w.history_step("redo")
    idle(w)
    w.branch()
    assert w.parents[3]==2
    obj=finalize(w.capture())
    path=tmp_path/"variants.raman"
    save(path,obj)
    restored=read_archive(path)
    w.restore(restored)
    idle(w)
    assert w.parents=={2:0,3:2}
    assert w.capture().valid_lineage()
    refs=restored.lineage["refs"]
    assert refs[0]["source"]==refs[2]["source"]==refs[3]["source"]!=refs[1]["source"]
    assert refs[0]["result"]!=refs[2]["result"]
    assert refs[2]["result"]==refs[3]["result"]
    ws=unpack(restored.bundle,tmp_path)
    for i in range(4):
        assert check_source(ws,restored,i)


def test_full_figure(lab,tmp_path):
    w=lab
    w.samples.setCurrentRow(0)
    w.branch()
    cut(w,400,700)
    w.samples.item(1).setCheckState(Qt.Unchecked)
    w.view.setXRange(500,600,padding=0)
    shot=w.snapshot()
    assert len(shot.traces)==2
    w.samples.item(0).setCheckState(Qt.Unchecked)
    shot=w.snapshot()
    full,=w.originals(shot).traces
    assert full.number==1 and full.raw.max()>1e6 and full.x[0]==100
    assert shot.traces[0].raw.max()<1000
    image=plot_image(w.plot,shot)
    pair=w.comparison_images(shot,image)
    np.testing.assert_allclose(w.view.viewRange(),shot.bounds)
    out=shot.save(tmp_path,image,True,True,pair=pair)
    meta=json.loads((out/"settings.json").read_text(encoding="utf-8"))
    assert meta["samples"][0]["details"]["parent"]==1
    assert meta["original"]["sources"][0]["points"]==801
    assert len((out/"spectra.csv").read_text().splitlines())==102
    assert pair[1].height()>image.height()
    assert not (shot.save(tmp_path,image)/"original.png").exists()
    class Broken:
        def save(self,*args):
            return False
    before=set(tmp_path.iterdir())
    with pytest.raises(OSError):
        shot.save(tmp_path,image,pair=(pair[0],Broken(),[]))
    assert before==set(tmp_path.iterdir())


def test_branch_only_processing_and_batch(lab,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    w=lab
    w.samples.setCurrentRow(0)
    w.branch()
    cut(w,400)
    obj=finalize(w.capture())
    a,b,c=obj.lineage["refs"]
    assert a["source"]==c["source"] and not a["result"] and c["result"]
    monkeypatch.setattr(QFileDialog,"getExistingDirectory",lambda *args:str(tmp_path))
    w.batch(include_original=True)
    assert len(list(tmp_path.glob("batch-*/*/comparison.png")))==3
    assert len(w.snapshot().traces)==3


def test_compare_and_export_dialog(lab,tmp_path,monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication,QCheckBox,QPushButton,QMessageBox
    w=lab
    w.samples.setCurrentRow(0)
    w.branch()
    idle(w)
    def close_comparison():
        dialog=QApplication.activeModalWidget()
        dialog.hide()
        next(b for b in dialog.findChildren(QPushButton) if b.text()=="全圖").click()
        dialog.reject()
    QTimer.singleShot(0,close_comparison)
    w.compare()
    w.directory=tmp_path
    monkeypatch.setattr(QMessageBox,"question",lambda *args:QMessageBox.No)
    states=[]
    def accept_export():
        dialog=QApplication.activeModalWidget()
        check=next(c for c in dialog.findChildren(QCheckBox) if c.text().startswith("另存完整"))
        states.append(check.isChecked())
        if len(states)==2:
            check.click()
        dialog.accept()
    for _ in range(3):
        QTimer.singleShot(0,accept_export)
        w.export_dialog()
    assert states==[True,True,False]
    assert len(list(tmp_path.glob("Raman-*/original.png")))==1
    assert len(list(tmp_path.glob("Raman-*/plot.png")))==3
