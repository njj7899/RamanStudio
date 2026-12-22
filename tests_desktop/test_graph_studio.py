from tests_desktop.test_modules import viewer,wait
from desktop_qt.studio import Studio
from desktop_qt.publication import figure,render
from application.display import Display
from application.project import save,read_archive
from PySide6.QtCore import Qt,QPointF,QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
import numpy as np
import pytest


def test_numeric_fork(viewer,tmp_path):
    w=viewer
    w.apply_display(Display(method="maximum",shifts=(3.,4.)))
    orig=w.snapshot()
    parent=w.active
    def branch():
        d=QApplication.activeModalWidget()
        for f,x in zip(d.chart.frame.inputs,("550.25","690.75","-0.01","0.2")):
            f.setText(x)
        d.done(2)
    QTimer.singleShot(50,branch)
    w.export_dialog()
    assert w.region_parent==parent
    np.testing.assert_allclose(w.view.viewRange(),[[550.25,690.75],[-.01,.2]])
    for a,b in zip(orig.traces,w.snapshot().traces):
        np.testing.assert_array_equal(a.shown,b.shown)
        assert a.details["divisor"]==b.details["divisor"]
    path=tmp_path/"region.raman"
    save(path,w.capture())
    w.restore(read_archive(path))
    w.parent_chart()
    np.testing.assert_allclose(w.view.viewRange(),orig.bounds)


def test_drag_and_invalid_limits(viewer):
    d=Studio(viewer)
    d.show()
    wait(viewer)
    chart=d.chart
    y=chart.bounds()[1]
    def pos(x):
        return chart.plot.mapFromScene(chart.plot.getViewBox().mapViewToScene(QPointF(x,5)))
    area=chart.plot.viewport()
    QTest.mousePress(area,Qt.LeftButton,pos=pos(535))
    QTest.mouseMove(area,pos(675))
    QTest.mouseRelease(area,Qt.LeftButton,pos=pos(675))
    np.testing.assert_allclose(chart.bounds()[0],[535,675],atol=1)
    np.testing.assert_allclose(chart.bounds()[1],y)
    chart.frame.inputs[0].setText("nan")
    with pytest.raises(ValueError):
        d.prepare()
    d.reject()


def test_print_styles(viewer,tmp_path):
    d=Studio(viewer)
    d.stroke.setValue(2.8)
    d.symbol.setCurrentIndex(2)
    d.opts["transparent"].setChecked(True)
    d.opts["dpi"].setCurrentText("150")
    p,shots=d.prepare()
    fig=figure(shots,p)
    line=fig.axes[0].lines[0]
    assert line.get_linewidth()==2.8 and line.get_marker()=="s"
    for fmt,header in (("pdf",b"%PDF"),("png",b"\x89PNG"),("svg",b"<?xml"),("tiff",b"II")):
        assert render(fig,fmt,p).startswith(header)
    d.apply_to(p,shots[0].bounds)
    d.reject()
    viewer.duplicate_chart()
    viewer.duplicate_chart()
    viewer.duplicate_chart()
    d=Studio(viewer)
    d.opts["layout"].setCurrentText("2×2")
    for item in d.others.values():
        item.setChecked(True)
    p,shots=d.prepare()
    assert len(figure(shots,p).axes)==4
    d.reject()



def test_frame_handles_and_unchanged_parent(viewer):
    from PySide6.QtWidgets import QPushButton
    w=viewer
    before=w.snapshot().bounds
    d=Studio(w)
    d.show()
    wait(w)
    chart=d.chart
    next(b for b in chart.findChildren(QPushButton) if b.text()=="拖邊界").click()
    chart.handles.setRegion((500,650))
    wait(w)
    np.testing.assert_allclose(chart.frame.commit()[0],[500,650])
    d.reject()
    np.testing.assert_allclose(w.snapshot().bounds,before)


def test_csv_only_explicit_bounds(viewer,tmp_path):
    import json
    d=Studio(viewer)
    d.folder.setText(str(tmp_path))
    for c in d.formats.values():
        c.setChecked(False)
    d.chart.frame.inputs[0].setText("599.2")
    d.chart.frame.inputs[1].setText("605.2")
    p,shots=d.prepare()
    target=d.write(p,shots)
    assert not (target/"plot.png").exists()
    import csv
    with (target/"spectra.csv").open(encoding="utf-8-sig") as f:
        rows=list(csv.reader(f))[1:]
    assert [float(row[0]) for row in rows]==[600,601,602,603,604,605]
    assert json.loads((target/"settings.json").read_text(encoding="utf8"))["csv_range"]=="view"
    d.reject()

