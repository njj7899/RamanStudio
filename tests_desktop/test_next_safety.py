"""Version isolation, explicit batches and cross-chart archive checks."""
from dataclasses import replace
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import zipfile
import json
import numpy as np
import pytest

from PySide6.QtWidgets import QApplication,QListWidget,QLineEdit,QDialogButtonBox
from PySide6.QtCore import Qt,QTimer
from PySide6.QtTest import QTest
from application.project import read_archive,save,digest
from desktop_qt.lab import Lab
from desktop_qt.transfer import transfer
import time


def wait(w):
    until=time.monotonic()+90
    while w.worker or w.job or w.pending:
        assert time.monotonic()<until
        QTest.qWait(10)
    QApplication.processEvents()


def test_restore_isolation_and_batch(tmp_path, monkeypatch):
    app=QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    w=Lab(tmp_path)
    w.show()
    try:
        paths=[]
        for i in range(8):
            x=np.arange(10,601)
            p=tmp_path/f"A{i}.asc"
            np.savetxt(p,np.c_[x,30+i+np.cos(x/30)])
            paths.append(p)
        w.start(paths)
        wait(w)
        def batch():
            dlg=app.activeModalWidget()
            items=dlg.findChild(QListWidget)
            for i in (2,4,7):
                items.item(i).setCheckState(Qt.Checked)
            dlg.findChildren(QLineEdit)[-1].setText("Three")
            dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        QTimer.singleShot(100,batch)
        w.choose_batch()
        assert w.targets()==[2,4,7] and len(w.visible_ids())==8
        w.change(x_min=100)
        wait(w)
        assert [i for i,r in enumerate(w.results) if r.recipe.cropped]==[2,4,7]
        w.templates={"Upper only":{"x_max":400}}
        w.duplicate_chart()
        def apply():
            dlg=app.activeModalWidget()
            dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        QTimer.singleShot(150,apply)
        transfer(w,-2)
        wait(w)
        assert w.results[2].recipe.x_max==400
        assert w.results[2].recipe.x_min==100
        assert w.results[1].recipe.x_max is None
        path=w.library/"example.raman"
        monkeypatch.setattr(w,"choose_project_path",lambda:path)
        assert w.store()
        original=path.read_bytes()
        with zipfile.ZipFile(path) as z:
            assert len(z.namelist())==17  # index + 8 unique numeric arrays + 8 instrument originals
            pages=json.loads(z.read("project.json"))["pages"]
            for page in pages:
                assert [z.read(row["original"]) for row in page["samples"]]==[p.read_bytes() for p in paths]
                assert len({row["raw"] for row in page["samples"]})==8
            assert len(json.loads(z.read("project.json"))["pages"])==2
        w.switch(w.order[0])
        assert w.results[2].recipe.x_max is None and w.path==path
        assert w.store()
        assert next((path.parent/(path.name+".history")).glob("*.raman")).read_bytes()==original
        w.open_path(path)
        assert len(w.pages)==1 and w.targets()==[2,4,7]
        assert list(w.group_names.values())==["Three"]*3
        assert w.templates["Upper only"]["x_max"]==400
        before=path.read_bytes()
        with pytest.raises(OSError):
            save(path,w.capture(),expected=digest(b"another writer"))
        assert path.read_bytes()==before
        bad=tmp_path/"corrupted.raman"
        bad.write_bytes(before[:-12])
        with pytest.raises((ValueError,zipfile.BadZipFile)):
            read_archive(bad)
        assert w.capture().identity()==read_archive(path).identity()
    finally:
        w.dirty=False
        w.close()

