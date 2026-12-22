from tests_desktop.test_modules import viewer,wait
from desktop_qt.studio import Studio
from PySide6.QtCore import Qt,QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from application.project import save,read_archive
import numpy as np

def show(w):
    d=Studio(w,True)
    d.show()
    QApplication.processEvents()
    return d

def drag_legend(d):
    c=d.proof
    def pos():
        return c.pixel(c.fig.axes[0].get_legend().get_window_extent().get_points().mean(axis=0))
    for i in range(5):
        start=pos()
        QTest.mousePress(c,Qt.LeftButton,pos=start)
        for k in range(1,7):
            goal=start+QPoint(6*k,3*k)*(-1 if i%2 else 1)
            QTest.mouseMove(c,goal)
            QApplication.processEvents()
            assert (pos()-goal).manhattanLength()<=2,(i,k,pos(),goal)
        QTest.mouseRelease(c,Qt.LeftButton,pos=goal)
        assert (pos()-goal).manhattanLength()<=2

def test_repeat_legend(viewer,tmp_path):
    d=show(viewer)
    try:
        d.anchor=[.34,.75]
        d.loc.setCurrentIndex(5)
        d.preview()
        drag_legend(d)
        p,shots=d.prepare()
        d.apply_to(p,shots[0].bounds)
    finally:
        d.close()
    save(tmp_path/"demo.raman",viewer.capture())
    viewer.restore(read_archive(tmp_path/"demo.raman"))
    d=show(viewer)
    try:
        drag_legend(d)
    finally:
        d.close()

def test_stage_branch_and_recovery(viewer,tmp_path):
    w=viewer
    t=w.catalog
    t.show_tree()
    w.change(enabled=True,smoothing="percentile_savgol",clip=True)
    wait(w)
    r=w.results[0]
    assert r.despiked is not None
    np.testing.assert_allclose(r.unclipped+r.baseline,r.smoothed)
    original=w.active
    t.stage_chart(0,"baseline",False)
    wait(w)
    assert w.active!=original and w.region_parent==original
    shot=w.publication_snapshot()
    assert len(shot.traces)==1
    np.testing.assert_array_equal(shot.traces[0].shown,r.baseline)
    save(tmp_path/"stage.raman",w.capture())
    w.restore(read_archive(tmp_path/"stage.raman"))
    wait(w)
    assert len(w.catalog.lines)==1
    w.switch(original)
    assert not t.lines and w.visible_ids()==[0,1]
    t.fork(0,"raw")
    wait(w)
    assert w.results[0].recipe.enabled and not w.results[-1].recipe.enabled

def test_grouping_many(viewer):
    w=viewer
    from pathlib import Path
    from copy import deepcopy
    t=w.catalog
    t.show_tree()
    spec=w.records[0][0]
    from PySide6.QtCore import QSignalBlocker
    with QSignalBlocker(w.samples):
        for n in range(100):
            s=deepcopy(spec)
            s.metadata.display_name=f"test-{n}"
            w.add_sample(Path(s.metadata.source_path),s)
    w.refresh()
    wait(w)
    t.move_group(list(range(50)),["Set","A"])
    t.move_group(list(range(50,102)),["Set","B"])
    t.rebuild()
    assert t.topLevelItemCount()==1
    assert t.topLevelItem(0).childCount()==2
    t.collapseAll()
    assert len(w.visible_ids())==102
    t.expandAll()
    t.search.setText("test-97")
    assert not t.nodes[w.samples.item(99).uid].isHidden()
    assert t.nodes[w.samples.item(80).uid].isHidden()
    t.search.clear()
    t.move_group([99],["Set","A"])
    t.rebuild()
    assert t.group_path(99)==["Set","A"]
