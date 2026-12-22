from tests_desktop.test_modules import viewer,wait
from application.panels import intensity,sources,valid_source
from application.display import Display
from desktop_qt.presets import checked
from desktop_qt.transfer import plan
from desktop_qt.lab import Lab
import pytest,numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication,QDialogButtonBox,QLineEdit
from dataclasses import replace


def test_presets(viewer,tmp_path):
    w=viewer
    w.samples.setCurrentRow(0)
    w.change(x_min=415)
    wait(w)
    def fill():
        d=QApplication.activeModalWidget()
        d.findChild(QLineEdit).setText("cut")
        d.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    QTimer.singleShot(120,fill)
    w.recipes_ui.save()
    w2=Lab(tmp_path)
    assert w2.recipes_ui.data["cut"]["x_min"]==415
    w2.close()
    w.recipes_ui.apply(dict(x_max=720,normalization=dict(method="range_maximum",low=550.,high=650.)))
    wait(w)
    assert w.display.method=="range_maximum"
    assert len(w.prepared)==2
    assert w.prepared[0][2]!=w.prepared[1][2]
    for x,y,d,off in w.prepared.values():
        assert np.max(y[(x>=550)&(x<=650)])==pytest.approx(1.)
    for method in ["simple","savgol","percentile_savgol","none"]:
        checked({"smoothing":method})
    for bad in ({"x_min":float("nan")},{"x_min":0,"unknown":1},{"window":False},{"normalization":{}}):
        with pytest.raises(ValueError):checked(bad)


def test_shift(viewer):
    w=viewer
    for method in ("range_maximum","range_maximum_global"):
        w.display=Display(method,510,530,shifts=(100.,))
        plan(w,[0],dict(x_min=400,x_max=450))
        with pytest.raises(ValueError):plan(w,[0],dict(x_min=500,x_max=550))


def test_intensity(viewer):
    w=viewer
    w.display=Display(offset=25)
    w.render()
    from desktop_qt.studio import Studio
    d=Studio(w)
    shot=d.prepare()[1][0]
    d.deleteLater()
    left,right=sources(shot)
    for mode,result in enumerate((3,3,-3)):
        m=intensity(shot,left,right,600,550,mode,True)
        assert m["delta"]==pytest.approx(result)
        assert m["offsets"]==[0.,25.]
        m.update(kind="強度差")
        assert valid_source(m,sources(shot),{})
        assert not valid_source(m,{left:shot.traces[0]}, {})
    assert intensity(shot,left,left,600.5,550,0)["interpolated"]==[True,False]
    with pytest.raises(ValueError):intensity(shot,left,right,-1,600,0)
