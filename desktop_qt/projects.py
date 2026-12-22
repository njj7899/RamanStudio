"""Desktop project lifecycle. A single queue serializes drafts and manual saves."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer, QSignalBlocker, QStandardPaths, QEventLoop
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QFileDialog, QMenu, QMessageBox,
    QProgressDialog, QInputDialog)

from application.project import Entry, Project, digest, read_archive, save, stamp
from application.formal import finalize, legacy
from core.models import Spectrum
from .trial import Trial
from .window import button, COLORS, CHECK


class Projects(Trial):
    def __init__(self, root=None):
        self.parents={}
        super().__init__()
        self.root=Path(root or QStandardPaths.writableLocation(
            QStandardPaths.AppLocalDataLocation))/"RamanStudioPublic"
        self.directory=Path(QStandardPaths.writableLocation(
            QStandardPaths.DocumentsLocation))/"RamanStudioPublic"/"exports"
        self.edition.setText("")
        self.executor=ThreadPoolExecutor(max_workers=1)
        self.writing=self.restoring=False
        self.draft_job=None
        self.path=self.saved_hash=None
        self.bundle=b""
        self.lineage=None
        self.dirty=False
        self.session=uuid4().hex
        self.autosave=QTimer(self,singleShot=True,interval=1200)
        self.autosave.timeout.connect(self.write_draft)
        self.poll=QTimer(self,interval=300)
        self.poll.timeout.connect(self.check_draft)
        self.project_button=button(self.toolbar,"專案 ▾",lambda:None)
        self.toolbar.insertWidget(2,self.project_button)
        self.menu=QMenu(self)
        self.project_button.setMenu(self.menu)
        self.menu.setStyleSheet("QMenu{background:white;padding:5px} QMenu::item{padding:7px 22px} QMenu::item:selected{background:#dcefff}")
        self.add_command("開啟專案…",self.open_file,"Ctrl+Shift+O")
        self.add_command("儲存專案",self.store,"Ctrl+S")
        self.add_command("另存副本…",lambda:self.store(True),"Ctrl+Shift+S")
        self.add_command("歷史版本…",self.history_dialog)
        self.add_command("復原草稿…",self.recover)
        self.menu.addSeparator()
        self.add_command("建立正式處理版本…",self.formal)
        self.add_command("匯出正式工作區 ZIP…",self.transfer)
        self.add_command("從舊工作區 ZIP 匯入原始光譜…",lambda:self.open_file(True))
        self.menu.addSeparator()
        self.view.sigRangeChanged.connect(self.changed)
        self.samples.itemChanged.connect(self.changed)
        self.samples.currentRowChanged.connect(self.changed)
        self.scope.currentIndexChanged.connect(self.changed)
        for btn in (self.raw,self.inspect):
            btn.clicked.connect(self.changed)
        self.completed.connect(self.changed)
        self.applied.connect(self.changed)
        self.title()

    def add_command(self,text,callback,shortcut=None):
        act=self.menu.addAction(text)
        if shortcut:
            act.setShortcut(shortcut)
            self.addAction(act)
        act.triggered.connect(lambda *_:self.guard(callback))
        return act

    def guard(self,callback):
        if self.writing or self.pending or self.job or self.worker or self.closing:
            self.status.setText("請先等候目前工作完成")
            return
        try:
            return callback()
        except Exception as exc:
            QMessageBox.warning(self,"操作未完成",str(exc)[:900] or type(exc).__name__)

    def start(self,paths):
        if self.writing:
            return
        if len(paths)==1 and Path(paths[0]).suffix.lower()==".raman":
            self.guard(lambda:self.open_path(Path(paths[0])))
            return
        super().start(paths)

    def title(self):
        name=self.path.name if self.path else "未命名"
        self.setWindowTitle(f"RamanStudio  ·  {name}" + (" *" if self.dirty else ""))

    def changed(self,*_):
        if not hasattr(self,"autosave") or self.restoring or self.writing or not self.records:
            return
        self.dirty=True
        self.title()
        self.autosave.start()

    def decorate(self,*args):
        super().decorate(*args)
        self.changed()

    def select(self,*args):
        super().select(*args)
        self.changed()

    def extra_view(self):
        return {}

    def capture(self):
        if not self.records or self.job or self.pending:
            raise ValueError("請先載入光譜並等候處理完成")
        rows=[]
        for i,(s,_) in enumerate(self.records):
            copy=Spectrum(deepcopy(s.metadata),s.x_raw,s.y_raw,source_bytes=s.source_bytes,import_options=dict(s.import_options))
            rows.append(Entry(copy,self.results[i],self.colors[i],self.samples.item(i).checkState()==CHECK,self.parents.get(i)))
        mode="baseline" if self.inspect.isChecked() else "raw" if self.raw.isChecked() else "preview"
        return Project(rows,dict(focus=max(0,self.samples.currentRow()),bounds=self.view.viewRange(),
            normalized=self.current.normalized,mode=mode,scope=self.scope.currentIndex(),
            saved_y=self.saved_y,extra=self.extra_view()),self.bundle,self.lineage)

    def snapshot(self):
        shot=super().snapshot()
        project=self.capture()
        formal=project.valid_lineage()
        traces=[]
        for t in shot.traces:
            entry=project.entries[t.number-1]
            root=t.number-1
            while root in self.parents:
                root=self.parents[root]
            detail=dict(source_hash=entry.fingerprint(),root=root+1,
                        parent=entry.parent+1 if entry.parent is not None else None,
                        divisor=float(t.preview.divisor) if shot.unit=="relative" else 1.,
                        formal=project.lineage["refs"][t.number-1] if formal else None)
            traces.append(replace(t,details=detail))
        return replace(shot,traces=tuple(traces),context=dict(identity=project.identity(),
            formal=formal,project_hash=self.saved_hash if not self.dirty else None))

    def draft_path(self):
        return self.root/"drafts"/(self.session+".raman")

    def check_draft(self):
        if self.draft_job and self.draft_job.done():
            future=self.draft_job
            self.draft_job=None
            self.poll.stop()
            try:
                future.result()
            except Exception as exc:
                self.status.setText("草稿未寫入，請另存專案  ·  "+str(exc)[:70])

    def write_draft(self):
        self.check_draft()
        if not self.dirty or not self.records or self.restoring:
            return
        if self.draft_job or self.job or self.pending or self.writing:
            self.autosave.start()
            return
        self.draft_job=self.executor.submit(save,self.draft_path(),self.capture(),draft=True)
        self.poll.start()

    def run(self,title,fn):
        self.writing=True
        progress=QProgressDialog(title,None,0,0,self)
        progress.setWindowTitle("RamanStudio")
        progress.setWindowModality(Qt.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setMinimumWidth(380)
        progress.setWindowFlag(Qt.WindowCloseButtonHint,False)
        progress.show()
        self.setEnabled(False)
        try:
            future=self.executor.submit(fn)
            loop=QEventLoop()
            timer=QTimer(interval=30)
            def tick():
                if future.done():
                    loop.quit()
                elif not progress.isVisible():
                    progress.show()
            timer.timeout.connect(tick)
            timer.start()
            loop.exec()
            timer.stop()
            return future.result()
        finally:
            progress.close()
            progress.deleteLater()
            self.setEnabled(True)
            self.writing=False

    def choose_project_path(self):
        name,_=QFileDialog.getSaveFileName(self,"儲存新專案","光譜-"+stamp()+".raman","Raman (*.raman)")
        return Path(name).with_suffix(".raman") if name else None

    def store(self,copy=False,formal=False):
        project=self.capture()
        path=None if copy else self.path
        if not path:
            path=self.choose_project_path()
            if not path:
                return False
        expected=self.saved_hash if self.path==path else None
        def commit():
            obj=finalize(project) if formal else project
            return obj,save(path,obj,expected)
        obj,checksum=self.run("核對來源與處理結果並儲存…" if formal else "儲存版本與備份…",commit)
        self.path,self.saved_hash=path,checksum
        self.bundle,self.lineage=obj.bundle,obj.lineage
        self.autosave.stop()
        self.dirty=False
        self.title()
        self.status.setText(("已儲存正式版本  ·  " if formal else "已儲存  ·  ")+path.name)
        return True

    def formal(self):
        if QMessageBox.question(self,"正式處理","依目前設定建立正式版本並儲存專案？已切割的樣品只處理保留區間，專案仍保存完整來源。")==QMessageBox.Yes:
            return self.store(formal=True)

    def transfer(self):
        project=self.capture()
        if not project.valid_lineage():
            raise ValueError("請先建立與目前資料一致的正式版本")
        name,_=QFileDialog.getSaveFileName(self,"工作區傳輸","workspace-"+stamp()+".zip","ZIP (*.zip)")
        if name:
            with Path(name).with_suffix(".zip").open("xb") as f:
                f.write(project.bundle)
            self.status.setText("已匯出工作區傳輸包")

    def protect(self):
        if not self.dirty or not self.records:
            return True
        answer=QMessageBox.question(self,"尚未儲存","要儲存目前專案嗎？選擇「否」會保留本機草稿。",
            QMessageBox.Yes|QMessageBox.No|QMessageBox.Cancel,QMessageBox.Yes)
        if answer==QMessageBox.Yes:
            return self.store()
        if answer==QMessageBox.No:
            project,path=self.capture(),self.draft_path()
            self.run("保留復原草稿…",lambda: save(path,project,draft=True))
            return True
        return False

    def clear(self):
        if self.job or self.writing or self.pending or self.worker:
            return
        if self.guard(self.protect):
            self.reset_session()

    def reset_session(self):
        self.parents.clear()
        self.autosave.stop()
        self.restoring=True
        try:
            super().clear()
            self.path=self.saved_hash=self.lineage=None
            self.bundle=b""
            self.session=uuid4().hex
            self.dirty=False
            self.saved_y=None
            self.title()
        finally:
            self.restoring=False

    def open_file(self,old=False):
        name,_=QFileDialog.getOpenFileName(self,"開啟副本" if old else "開啟專案","",
            "工作區傳輸包 (*.zip)" if old else "Raman (*.raman)")
        if name:
            self.open_path(Path(name),old=old)

    def open_path(self,path,old=False,copy=False):
        if not self.protect():
            return
        def read():
            before=digest(path.read_bytes())
            obj=legacy(path,COLORS) if old else read_archive(path)
            if before!=digest(path.read_bytes()):
                raise ValueError("開啟期間檔案已變更")
            self.validate_view(obj)
            return obj,before
        obj,checksum=self.run("驗證檔案與重算光譜…",read)
        self.restore(obj)
        if copy or old or 'chart' not in obj.view and hasattr(self,'tabs'):
            self.changed()
        else:
            self.path,self.saved_hash=path,checksum
            self.title()
        self.status.setText("已開啟  ·  "+path.name)

    def validate_view(self,obj):
        v=obj.view
        if v["mode"] not in ("preview","raw","baseline") or v.get("scope",0) not in (0,1,2):
            raise ValueError("視圖模式無效")
        if type(v["focus"]) is not int or type(v.get("scope",0)) is not int or type(v["normalized"]) is not bool:
            raise ValueError("選取無效")
        if v.get("saved_y") is not None:
            import math
            a,b=v["saved_y"]
            if not all(math.isfinite(n) for n in (a,b)) or a>=b:
                raise ValueError("Y 範圍無效")
        for e in obj.entries:
            if type(e.checked) is not bool:
                raise ValueError("勾選設定無效")

    def restore_extra(self,view):
        pass

    def restore(self,project):
        self.reset_session()
        self.restoring=True
        try:
            v=project.view
            self.restore_extra(v)
            for i,e in enumerate(project.entries):
                if e.parent is not None:
                    self.parents[i]=e.parent
                s=e.spectrum
                with QSignalBlocker(self.samples):
                    self.add_sample(Path(s.metadata.source_path),s)
                self.results[i]=e.result
                self.colors[i]=e.color
                curve=self.records[i][1]
                curve.setPen(e.color)
                icon=QPixmap(14,14)
                icon.fill(QColor(e.color))
                with QSignalBlocker(self.samples):
                    item=self.samples.item(i)
                    item.setIcon(QIcon(icon))
                    item.setCheckState(CHECK if e.checked else Qt.Unchecked)
                curve.setVisible(e.checked)
            self.current=self.draft=replace(self.current,recipes=tuple(e.result.recipe for e in project.entries),
                                             normalized=v["normalized"])
            self.bundle,self.lineage=project.bundle,project.lineage
            self.samples.setCurrentRow(v["focus"])
            self.focus_row(v["focus"])
            self.scope.setCurrentIndex(v.get("scope",0))
            self.raw.setChecked(v["mode"]=="raw")
            self.inspect.setChecked(v["mode"]=="baseline")
            self.saved_y=v.get("saved_y")
            self.refresh()
            self.log_button.setEnabled(bool(self.notes))
            self.log_button.setText(f"讀取紀錄  {len(self.notes)}")
            if v["bounds"]:
                self.view.setRange(xRange=v["bounds"][0],yRange=v["bounds"][1],padding=0)
            else:
                self.fit()
        finally:
            self.restoring=False

    def history_dialog(self):
        if not self.path:
            raise ValueError("請先開啟已儲存的專案")
        self.pick(self.path.parent/(self.path.name+".history"),"開啟歷史副本")

    def recover(self):
        self.pick(self.root/"drafts","復原草稿副本")

    def pick(self,folder,title):
        from datetime import datetime
        paths=sorted(folder.glob("*.raman"),key=lambda p:p.stat().st_mtime,reverse=True)
        if not paths:
            raise ValueError("目前沒有可用版本")
        labels=[datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")+"  ·  "+p.stem[:12] for p in paths]
        choice,ok=QInputDialog.getItem(self,title,"選取版本，開啟後可另存新檔",labels,0,False)
        if ok:
            self.open_path(paths[labels.index(choice)],copy=True)

    def closeEvent(self,event):
        if self.writing or self.job or self.worker or self.pending:
            event.ignore()
            self.status.setText("請先取消或等候目前工作完成，再關閉視窗")
            return
        if not self.guard(self.protect):
            event.ignore()
            return
        self.autosave.stop()
        self.executor.shutdown(wait=True)
        super().closeEvent(event)
