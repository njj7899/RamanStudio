from types import SimpleNamespace as NS
import numpy as np
import pytest
from desktop_qt.publication import figure

@pytest.mark.parametrize("dpi",[120,300,600])
def test_labels(dpi):
    from matplotlib.text import Text
    ts=[]
    for j,(x1,y1,x2,y2) in enumerate([(582.5,.05,671.4,.024),(582.5,.048,679.2,.023)]):
        ms=[dict(index=i,x=x,y=y,text=str(x),dx=None,dy=None,ink=["blue","orange"][j],line=True,size=13)
            for i,(x,y) in enumerate([(x1,y1),(x2,y2)])]
        ts.append(NS(number=j+1,name=str(j),color=ms[0]["ink"],x=np.array([x1,x2]),shown=np.array([y1,y2]),details=dict(annotations=ms)))
    shot=NS(bounds=((545,720),(-.08,.08)),mode="preview",unit="relative",traces=ts,context=dict(ids=["a","b"],widths=[1,1],display=dict(grid=False)))
    p=dict(font="Microsoft JhengHei",mm=[100,100],layout="1×1",sharex=False,sharey=False,legend=True,loc="lower right")
    fig=figure([shot],p,dpi)
    boxes=[Text.get_window_extent(t,fig.canvas.get_renderer()) for t in fig.axes[0].texts]
    assert len(boxes)==4
    assert not any(a.overlaps(b) for i,a in enumerate(boxes) for b in boxes[:i])

from tests_desktop.test_modules import viewer,wait


def test_select_and_restore(viewer,monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    w=viewer
    w.branch(0)
    w.highlight([0,2])
    w.selection_chart()
    wait(w)
    assert len(w.records)==2 and w.parents=={1:0}
    w.branch(0)
    w.highlight([0,2])
    monkeypatch.setattr(QMessageBox,"question",lambda *args:QMessageBox.Yes)
    before=w.capture()
    w.remove_selected()
    assert len(w.records)==1
    w.undo_remove()
    assert w.capture().identity()==before.identity()
    assert w.parents=={1:0,2:0}
