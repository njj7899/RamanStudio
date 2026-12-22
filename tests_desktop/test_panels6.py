from types import SimpleNamespace as NS
import numpy as np
from application.panels import copy_paper, marker, nearest, sources, valid_source


def test_version_and_panel():
    trace=NS(number=1,x=np.arange(400.,901.),shown=np.arange(501.))
    shot=NS(traces=[trace],context={"ids":["sample/cut"]},bounds=((475,570),(0,300)))
    transform=lambda p:p*np.array([2,3])
    _,key,t,j=nearest(shot,transform([520,120]),transform)
    point=marker(key,t,j)
    assert point["x"]==520 and point["y"]==120
    assert valid_source(point,sources(shot),{})
    trace.shown=trace.shown+1
    assert not valid_source(point,sources(shot),{})
    assert not valid_source(point,{},{})


def test_override_remap():
    p={"overrides":{"abc/p":{"objects":[1]},"other":{"objects":[2]}}}
    clone=copy_paper(p,"abc","new")
    clone["overrides"]["new/p"]["objects"].append(3)
    assert p["overrides"]["abc/p"]["objects"]==[1]
    assert set(clone["overrides"])=={"new/p","other"}


from tests_desktop.test_modules import viewer,wait


def test_storage_failure_and_copy(viewer,tmp_path,monkeypatch):
    import pytest
    from application import project
    from PySide6.QtCore import QLockFile
    w=viewer
    obj=w.capture()
    f=tmp_path/"test.raman"
    checksum=project.save(f,obj)
    before=f.read_bytes()
    lock=QLockFile(str(f)+".lock")
    assert lock.tryLock(0)
    try:
        with pytest.raises(OSError):
            project.save(f,obj,checksum)
    finally:
        lock.unlock()
    with pytest.raises(OSError):
        project.save(f,obj,"changed")
    with monkeypatch.context() as m:
        def no_space(path,obj):
            path.write_bytes(b"partial")
            raise OSError("disk full")
        m.setattr(project,"write_archive",no_space)
        with pytest.raises(OSError):
            project.save(f,obj,checksum)
    assert f.read_bytes()==before
    draft=w.draft_path()
    project.save(draft,obj,draft=True)
    assert project.read_archive(draft).identity()==obj.identity()


def test_worker_delayed_failed_retry(viewer,monkeypatch):
    from desktop_qt import preview_worker
    import threading
    from PySide6.QtTest import QTest
    w=viewer
    started,release=threading.Event(),threading.Event()
    original=preview_worker.evaluate
    def delayed(*args):
        started.set()
        release.wait(5)
        return original(*args)
    monkeypatch.setattr(preview_worker,"evaluate",delayed)
    before=w.capture().identity()
    w.change(x_min=400)
    for i in range(300):
        if started.is_set():
            break
        QTest.qWait(10)
    assert started.is_set()
    w.stop()
    release.set()
    wait(w)
    assert w.capture().identity()==before
    def fail(*args):
        raise ValueError("analysis failed")
    monkeypatch.setattr(preview_worker,"evaluate",fail)
    w.change(x_min=410)
    wait(w)
    assert w.capture().identity()==before
    monkeypatch.setattr(preview_worker,"evaluate",original)
    w.change(x_min=420)
    wait(w)
    assert all(r.recipe.x_min==420 for r in w.results)
    w.journal.step()
    assert w.capture().identity()==before
    w.journal.step(True)
    assert all(r.recipe.x_min==420 for r in w.results)


def test_replay_page(viewer):
    from PySide6.QtTest import QTest
    w=viewer
    parent=w.active
    w.journal.flush()
    w.fork_region(((450,650),(-10,200)))
    QTest.qWait(150)
    child=w.active
    assert child!=parent
    w.journal.step()
    assert w.active==parent and w.order==[parent]
    w.journal.step(True)
    assert w.active==child and len(w.order)==2
    assert w.view.viewRange()[0]==[450,650]
