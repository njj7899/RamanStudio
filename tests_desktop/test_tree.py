from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from application.formal import finalize
from application.project import save,read_archive
from application.display import Display
from tests_desktop.test_cut import lab,cut,idle
from tests_desktop.test_sample_menu import choose


def confirm(monkeypatch,answer=QMessageBox.Yes):
    monkeypatch.setattr(QMessageBox,"question",lambda *args:answer)


def test_tree_persistence_and_collapsed_processing(lab,tmp_path):
    w=lab
    tree=w.samples
    w.branch(0)
    w.branch(0)
    w.branch(2)
    assert tree.topLevelItemCount()==2
    assert tree.item(0).childCount()==2
    assert tree.item(4).parent() is tree.item(2)
    tree.collapseAll()
    idle(w)
    assert tree.currentRow()==0
    assert w.visible_ids()==list(range(5))
    assert len(w.snapshot().traces)==5
    path=tmp_path/"tree.raman"
    save(path,w.capture())
    w.restore(read_archive(path))
    idle(w)
    assert tree.collapsed()==[0,2]
    tree.expandAll()
    assert tree.item(0).child(1) is tree.item(3)
    assert tree.item(2).child(0) is tree.item(4)
    assert tree.collapsed()==[]


def test_single_removal_reparent_and_formal(lab,tmp_path,monkeypatch):
    w=lab
    w.branch(0)
    cut(w,300)
    w.branch(0)
    cut(w,400)
    w.branch(2)
    cut(w,500)
    w.apply_display(Display(shifts=(0,1,2,3,4)))
    w.samples.item(1).setCheckState(Qt.Unchecked)
    idle(w)
    confirm(monkeypatch,QMessageBox.Cancel)
    choose(w,2,"移除此分支…")
    assert len(w.records)==5
    confirm(monkeypatch)
    choose(w,2,"移除此分支…")
    assert w.parents=={2:0,3:0}
    assert w.display.shifts==(0,1,3,4)
    assert w.visible_ids()==[0,2,3]
    assert w.results[3].recipe.x_min==500
    assert w.samples.item(3).parent() is w.samples.item(0)
    choose(w,0,"移除此筆資料…")
    assert w.parents=={2:1} and w.samples.topLevelItemCount()==2
    assert w.samples.item(2).parent() is w.samples.item(1)
    assert w.visible_ids()==[1,2]
    assert w.display.shifts==(1,3,4)
    assert w.results[1].recipe.x_min==400 and w.results[2].recipe.x_min==500
    assert len(w.originals(w.snapshot()).traces)==1
    obj=finalize(w.capture())
    refs=obj.lineage["refs"]
    assert refs[1]["source"]==refs[2]["source"]!=refs[0]["source"]
    assert refs[1]["result"]!=refs[2]["result"]
    path=tmp_path/"after.raman"
    save(path,obj)
    w.restore(read_archive(path))
    assert w.capture().valid_lineage() and w.parents=={2:1}


def test_reimport_and_last_row(lab,monkeypatch):
    w=lab
    confirm(monkeypatch)
    path=Path(w.records[0][0].metadata.source_path)
    original=path.read_bytes()
    choose(w,0,"移除此筆資料…")
    assert len(w.records)==1 and path not in w.paths
    w.start([path])
    idle(w)
    assert len(w.records)==2 and w.samples.topLevelItemCount()==2
    w.remove_sample(1)
    monkeypatch.setattr(w,"protect",lambda:True)
    w.remove_sample(0)
    assert not w.records and not w.samples.rows and not w.parents
    assert path.read_bytes()==original


def test_many_branches_and_partial_collapse(lab):
    w=lab
    for _ in range(12):
        w.branch(0)
    assert len(set(w.colors))==14
    w.branch(3)
    w.samples.item(3).setExpanded(False)
    assert w.samples.currentRow()==3 and w.targets()==[3]
    w.samples.item(0).setExpanded(False)
    assert w.samples.currentRow()==0 and w.targets()==[0]
    assert len(w.visible_ids())==15
