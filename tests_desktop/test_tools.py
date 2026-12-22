import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import sys,time
from pathlib import Path
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from desktop_qt.spectra import Spectra,Display,origin
from application.project import save,read_archive
from core.readers import load_spectrum
from core.processing import process_spectrum


def test_advanced(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    errors=[]
    monkeypatch.setattr(sys,"excepthook",lambda t,e,tb:errors.append(e))
    w=Spectra(tmp_path)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    def wait():
        limit=time.monotonic()+30
        while w.pending or w.worker or w.job:
            QTest.qWait(4)
            assert time.monotonic()<limit
        app.processEvents()
        assert not errors,errors
    x=np.arange(100.,400.)
    files=[]
    for i in range(3):
        p=tmp_path/f"{i}.asc"
        np.savetxt(p,np.c_[x,120+np.sin(x/5)+(i+1)*20*np.exp(-((x-230)/6)**2)])
        files.append(p)
    w.start(files)
    wait()
    for smoothing in ["simple","savgol","percentile_savgol"]:
        w.change(enabled=True,method="airpls",smoothing=smoothing)
        wait()
        for i,r in enumerate(w.results):
            assert r.recipe.smoothing==smoothing
            ref=process_spectrum(load_spectrum(files[i]),r.recipe.config()).processed_data
            np.testing.assert_array_equal(ref.corrected,r.intensity)
    for method in ("none","maximum","global_maximum","range_maximum","range_maximum_global"):
        w.apply_display(Display(method,200,260,.25,(0.,1.,2.),2))
        wait()
        snap=w.snapshot()
        data=origin(snap,False)
        assert data.shape==(300,6)
        for i,t in enumerate(snap.traces):
            np.testing.assert_array_equal(t.x,x+i)
            np.testing.assert_array_equal(data.iloc[:,2*i+1],t.shown)
            np.testing.assert_allclose(t.shown,t.preview.intensity/t.details["divisor"]+.25*i)
    p=tmp_path/"view.raman"
    save(p,w.capture())
    w.restore(read_archive(p))
    wait()
    for a,b in zip(snap.traces,w.snapshot().traces):
        np.testing.assert_array_equal(a.shown,b.shown)
    w.dirty=False
    w.close()
