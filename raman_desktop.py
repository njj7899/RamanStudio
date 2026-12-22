"""Standalone desktop candidate. All workspaces and drafts are separate from Streamlit."""
import os
from pathlib import Path
import sys
import tempfile
import time


def verify(app,w,paths,folder):
    import numpy as np
    from application.project import read_archive, save
    from application.formal import finalize
    from desktop_qt.trial_image import plot_image
    from desktop_qt.spectra import origin

    def wait():
        end=time.monotonic()+120
        while w.job or w.pending or w.worker:
            app.processEvents()
            time.sleep(.002)
            if time.monotonic()>end:
                raise TimeoutError()
        app.processEvents()

    w.start(paths)
    wait()
    if w.skipped or not w.records:
        return 2
    w.modules.cut_low.setText("400")
    w.modules.apply_cut()
    wait()
    assert all(p.recipe.x_min==400 for p in w.results)
    w.modules.base.setCurrentIndex(w.modules.base.findData("asls"))
    w.modules.background()
    wait()
    assert all(p.baseline is not None for p in w.results)
    w.modules.method.setCurrentIndex(w.modules.method.findData("range_maximum"))
    w.modules.choose()
    w.modules.fill((500,700))
    w.modules.apply_button.click()
    wait()
    assert w.display.method=="range_maximum"
    w.view.setXRange(500,700,padding=0)
    w.render()
    wait()
    from desktop_qt.annotations import Mark
    import json
    ix=int(w.records[0][0].x_raw.searchsorted(500))
    w.editor.commit({(0,ix):Mark(0,ix)})
    w.duplicate_chart()
    assert len(w.order)==2
    obj=finalize(w.capture())
    target=folder/"驗收.raman"
    save(target,obj)
    w.restore(read_archive(target))
    wait()
    assert len(w.order)==2
    w.switch(w.order[0])
    w.switch(w.order[1])
    assert w.capture().valid_lineage()
    np.testing.assert_allclose(w.view.viewRange()[0],[500.,700.])
    shot=w.snapshot()
    assert shot.traces[0].details["annotations"][0]["index"]==ix
    assert len(shot.traces)==len(obj.entries)
    for t,e in zip(shot.traces,obj.entries):
        keep=e.spectrum.x_raw>=400
        np.testing.assert_array_equal(t.x,e.spectrum.x_raw[keep])
        np.testing.assert_array_equal(t.raw,e.spectrum.y_raw[keep])
        mask=(t.x>=500)&(t.x<=700)
        np.testing.assert_array_equal(t.shown,e.result.intensity/e.result.intensity[mask].max())
    w.branch()
    wait()
    branched=w.snapshot()
    image=plot_image(w.plot,branched)
    pair=w.comparison_images(branched,image)
    assert len(pair[2])==len(shot.traces)
    dest=branched.save(folder,image,pair=pair)
    settings=json.loads((dest/"settings.json").read_text(encoding="utf8"))
    assert settings["samples"][0]["details"]["annotations"][0]["index"]==ix
    assert all((dest/name).stat().st_size>1000 for name in ("original.png","comparison.png"))
    assert not origin(shot,False).empty
    assert (dest/"spectra.csv").stat().st_size>100
    from desktop_qt.studio import Studio
    studio=Studio(w)
    studio.show()
    studio.preview()
    wait()
    assert studio.proof.valid
    from PySide6.QtWidgets import QPushButton
    assert not any("500" in b.text() and "700" in b.text() for b in w.findChildren(QPushButton))
    studio.extra.setChecked(False)
    for fmt in studio.formats.values():
        fmt.setChecked(True)
    studio.folder.setText(str(folder))
    style,shots=studio.prepare()
    out=studio.write(style,shots)
    for ext in ("png","pdf","svg","tiff"):
        assert (out/("plot."+ext)).stat().st_size>500
    studio.close()
    studio.deleteLater()
    w.send.click()
    wait()
    embedded=w.design
    assert w.centralWidget() is embedded and embedded.proof.valid and embedded.tabs.currentIndex()==0
    assert embedded.proof.fig.axes[0].peaks
    from application.panels import sources,intensity
    traces=embedded.proof.fig.axes[0].shot
    first=list(sources(traces))[0]
    t=traces.traces[0]
    m=intensity(traces,first,first,float(t.x[0]),float(t.x[-1]),0)
    assert m["delta"]==abs(m["values"][1]-m["values"][0])
    embedded.done(4)
    w.recipes_ui.write("test",dict(x_min=400))
    assert w.recipes_ui.selected()=="test"
    assert w.design is None
    return 0


def main():
    paths=sys.argv[1:]
    smoke=paths[:1] ==["--smoke"]
    if smoke:
        os.environ["QT_QPA_PLATFORM"]="offscreen"
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QTimer,Qt
    from desktop_qt.lab import Lab
    app=QApplication([sys.argv[0]])
    from PySide6.QtGui import QIcon
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "assets" / "RamanStudio.ico")))
    app.setApplicationName("RamanStudioPublic")
    app.setStyle("Fusion")
    if smoke:
        if len(paths)<2:
            return 2
        errors=[]
        def collect(kind,e,tb):
            errors.append(e)
            if sys.stderr:
                sys.__excepthook__(kind,e,tb)
        sys.excepthook=collect
        with tempfile.TemporaryDirectory() as td:
            w=Lab(Path(td))
            w.setAttribute(Qt.WA_DontShowOnScreen)
            w.show()
            try:
                result=verify(app,w,paths[1:],Path(td))
                if errors:
                    raise errors[0]
                return result
            except Exception:
                if sys.stderr:
                    import traceback
                    traceback.print_exc()
                return 5
            finally:
                w.dirty=False
                w.close()
    w=Lab()
    from desktop_qt.updates import enabled,check
    if enabled(w):
        QTimer.singleShot(1800,lambda:check(w,False))
    w.catalog.show_tree()
    w.show()
    token=os.environ.pop("RAMAN_UPDATE_EVENT","")
    if token and sys.platform=="win32":
        from core.version import APP_VERSION_TAG
        import ctypes,re
        if re.fullmatch("RamanStudioUpdate-[0-9a-f]{32}-"+re.escape(APP_VERSION_TAG),token):
            def signal_ready():
                kernel=ctypes.WinDLL("kernel32")
                kernel.OpenEventW.restype=ctypes.c_void_p
                handle=kernel.OpenEventW(2,False,ctypes.c_wchar_p(token))
                if handle:
                    kernel.SetEvent(ctypes.c_void_p(handle))
                    kernel.CloseHandle(ctypes.c_void_p(handle))
            QTimer.singleShot(250,signal_ready)
    if paths:
        if len(paths)==1 and Path(paths[0]).suffix.lower()==".raman":
            QTimer.singleShot(0,lambda:w.guard(lambda:w.open_path(Path(paths[0]))))
        else:
            QTimer.singleShot(0,lambda:w.start(paths))
    return app.exec()


if __name__=="__main__":
    sys.exit(main())
