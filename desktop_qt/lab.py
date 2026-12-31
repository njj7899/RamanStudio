"""Laboratory desktop: spectral processing and annotation."""
from pathlib import Path
import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import (QCheckBox,QComboBox,QFormLayout,QInputDialog,QLineEdit,
    QPlainTextEdit,QFileDialog,QDialog,QMessageBox)

from application.project import stamp,save
from core.processing import detect_peaks
from core.raman_config import PeakConfig
from .spectra import Spectra
from .modules import SideModules
from .window import button,label,row


from .comparison import Comparison


from .picking import Picker,Chart,pick_main
from .library import Library


from .annotations import Annotations,Editor


from .notebook import Notebook

from .selection import Selection

class Lab(Selection,Notebook,Annotations,Library,Comparison,Spectra):
    def __init__(self,root=None):
        super().__init__(root)
        from core.version import APP_VERSION
        self.edition.setText(f"V{APP_VERSION} 測試版")
        from .preferences import load,configure
        self.preferences=load(self)
        self.autosave.setInterval(self.preferences["delay"])
        self.setup_library()
        from .updates import check,verify_download
        self.tool("校驗下載的 ZIP…",lambda:self.guard(lambda:verify_download(self)))
        self.tool("檢查更新…",lambda:check(self))
        button(self.toolbar,"設定",lambda:self.guard(lambda:configure(self)))
        self.picker=Picker(self.plot,self.status)
        self.pick=lambda kind:self.guard(lambda:pick_main(self,kind))
        button(self.plot_controls,"選區",lambda:self.pick("view"),"primary").setToolTip("在圖上點兩個位置，放大該區間")
        self.setup_comparison()
        self.editor=Editor(self)
        self.tools.addSeparator()
        self.modules=SideModules(self)
        self.panel.setWidget(self.modules)
        self.panel.setMinimumWidth(246)
        self.split.setSizes([280,705,295])
        self.setup_book()
        self.setup_selection()
        from .catalog import Catalog
        self.catalog=Catalog(self)
        from PySide6.QtWidgets import QPushButton
        for b in self.samples.parentWidget().findChildren(QPushButton):
            if b.text() in ("建立分支","原圖對照","名稱與顏色","座標範圍") or b in (self.organize,self.make_plot):
                b.hide()
        self.raw.setToolTip("查看保留區間的原始值。完整比較請在資料樹勾選原始光譜。")
        self.tool("設定圖面座標範圍…",self.ranges)
        self.tool("比較完整原圖和處理結果…",self.compare)
        self.catalog.show_tree()
        self.samples.itemExpanded.connect(lambda *_:self.selection_count())
        for i in range(self.sample_heading.count()):
            widget=self.sample_heading.itemAt(i).widget()
            if hasattr(widget,"text") and widget.text() in ("收合","展開"):
                widget.clicked.connect(self.catalog.collapseAll if widget.text()=="收合" else self.catalog.expandAll)
        self.modules.sync()
        self.setMinimumWidth(1050)
        self.setStyleSheet(self.styleSheet()+"""
           QPushButton {padding:5px 9px}
           QMenu::item:selected {background:#dcefff}
           QPlainTextEdit {background:white;border:1px solid #d5dfe8}
           QFrame#inputs {background:white}
        """)

        from .journal import Journal
        self.journal = Journal(self)
        for btn, redo in ((self.undo, False), (self.redo, True)):
            btn.clicked.disconnect()
            btn.setShortcut("")
            btn.clicked.connect(lambda checked=False, r=redo: self.journal.step(r))
        self.completed.connect(self.journal.flush)
        self.applied.connect(self.journal.flush)
        self.view.sigRangeChangedManually.connect(self.end_zoom)
        self.sync()

    def stop(self):
        if hasattr(self,"modules") and self.modules.tune.drag is not None:
            self.modules.tune.cancel()
            return
        super().stop()

    def history_step(self,action):
        self.journal.step(action=="redo")

    def end_zoom(self,*_):
        if self.rect.isChecked():
            self.rect.setChecked(False)
            self.zoom_mode(False)

    def changed(self, *_):
        if hasattr(self, "journal") and not self.restoring:
            if self.journal.current is None and self.records and not self.path:
                super().changed()
            self.journal.schedule()
        elif not hasattr(self, "journal"):
            super().changed()

    def store(self, *args, **kwargs):
        self.journal.flush()
        ok = super().store(*args, **kwargs)
        if ok:
            self.journal.saved = self.journal.current.signature
        return ok

    def protect(self):
        if self.dirty or self.journal.saved is not None:
            self.journal.flush()
        return super().protect()

    def closeEvent(self,event):
        if getattr(self,"design",None) is not None:
            if not self.design.leave():
                event.ignore()
                return
        super().closeEvent(event)
        if event.isAccepted():
            self.modules.tune.close()
            from PySide6.QtWidgets import QApplication
            QApplication.instance().removeEventFilter(self.journal)
            self.journal.replaying=True
            self.journal.timer.stop()
            self.poll.stop()
            self.autosave.stop()

    def sync(self):
        if hasattr(self,"picker") and self.picker.active:
            self.picker.stop()
        super().sync()
        if hasattr(self,"journal"):
            self.journal.enabled()
            self.journal.schedule(0)
        if hasattr(self,"make_plot"):
            self.selection_count()
        if hasattr(self,"modules"):
            self.modules.sync()
        if hasattr(self,"recipes_ui"):
            if not self.records and not self.job and not self.closing:
                self.panel.setEnabled(True)
            for widget in self.modules.sections:
                widget.setEnabled(bool(self.records))
            self.recipes_ui.sync()
        if hasattr(self,"catalog") and self.catalog.lines and not (self.job or self.pending or self.restoring):
            self.send.setEnabled(True)
            self.copy_plot.setEnabled(True)
            self.axes.setEnabled(True)
            self.target_text.setText(f"勾選 {len(self.visible_ids())+len(self.catalog.lines)} 條 · 處理 {len(self.targets())} 筆")

    def select(self,visible):
        if hasattr(self,"catalog"):
            self.catalog.compare=None
            for row in self.catalog.config.values():
                row["selected"]=[]
            self.catalog.signature=None
        super().select(visible)

    def start(self,paths):
        if hasattr(self,"catalog") and not self.job and not self.pending:
            self.catalog.roots=[Path(p).resolve() for p in paths if Path(p).is_dir()]
            if self.catalog.roots:
                self.catalog.show_tree()
        super().start(paths)

    def add_sample(self,path,spectrum):
        super().add_sample(path,spectrum)
        if hasattr(self,"catalog") and not self.restoring:
            self.catalog.add_folder(path,self.samples.rows[-1])
            if self.preferences["expand"]:
                self.catalog.config.setdefault(self.samples.rows[-1].uid,{})["expanded"]=True
            from dataclasses import replace
            fields={k:self.preferences[k] for k in ("lam","p","clip","window")}
            fields["clip"]=bool(fields["clip"])
            self.current=self.draft=self.current.edit([len(self.results)-1],**fields)
            self.results[-1]=replace(self.results[-1],recipe=self.current.recipes[-1])

    def render(self,fit_y=True):
        super().render(fit_y)
        if hasattr(self,"catalog"):
            self.catalog.draw(fit_y)
            self.modules.refresh_guides()

    def reset_session(self):
        if hasattr(self,"journal") and not (self.journal.replaying or getattr(self,"switching",False)):
            self.journal.reset()
        if hasattr(self,"catalog"):
            self.catalog.reset_data()
            from .preferences import load
            self.preferences=load(self)
            self.autosave.setInterval(self.preferences["delay"])
        super().reset_session()

    def capture(self):
        obj=super().capture()
        if hasattr(self,"catalog"):
            obj.view.update(self.catalog.data_view())
            from dataclasses import replace
            obj.view["preferences"]=dict(self.preferences)
            obj.sheets=tuple(replace(page,view=dict(page.view,preferences=dict(self.preferences)))
                             for page in obj.sheets)
        return obj

    def open_path(self,path,old=False,copy=False):
        previous=self.session
        super().open_path(path,old=old,copy=copy)
        if previous!=self.session and self.records:
            self.journal.flush()
            self.journal.saved=self.journal.current.signature if self.path else None
            self.journal.dirty()

    def request(self,state,**kwargs):
        if not self.pending and hasattr(self,"journal"):
            self.journal.flush()
            self.request_bounds=self.view.viewRange()
        super().request(state,**kwargs)

    def finish(self):
        keep=None
        if self.pending and self.view.viewRange()!=getattr(self,"request_bounds",None):
            keep=self.view.viewRange()
        self.return_bounds=keep
        try:
            super().finish()
        finally:
            self.return_bounds=None

    def restore(self,obj):
        from application.marks import migrate
        from .publication import saved_shot
        if not self.journal.replaying and not getattr(self,"switching",False):
            pages={q.view.get("chart"):q for q in (obj,*obj.sheets)}
            for page in pages.values():
                paper=page.view.get("paper",{})
                for target,layer in [(page,paper),*((pages.get(k.split("/")[0]),v)
                        for k,v in paper.get("overrides",{}).items())]:
                    if target is None or not (layer.get("local_marks") or
                            any(p.get("text") for p in layer.get("labels",{}).values())):
                        continue
                    try:
                        shot=saved_shot(target)
                    except ValueError:
                        layer.setdefault("unresolved_marks",[]).extend(layer.pop("local_marks",[]))
                    else:
                        migrate(target,shot,layer)
        super().restore(obj)
        from .preferences import checked
        self.preferences=checked(obj.view.get("preferences",{}))
        self.autosave.setInterval(self.preferences["delay"])
        self.catalog.restore_view(obj.view)
        self.catalog.draw(False)

    def branch(self,source=None):
        i=self.focus() if source is None else source
        super().branch(source)
        if i>=0:
            uid=self.samples.item(i).uid
            self.catalog.config.setdefault(uid,{})["expanded"]=True
            self.catalog.closed.discard(uid)
            self.catalog.signature=None
            self.catalog.timer.start()

    def validate_view(self,obj):
        super().validate_view(obj)
        for page in (obj,*obj.sheets):
            for cfg in page.view.get("catalog",{}).values():
                if not all(isinstance(part,str) for part in cfg.get("folder",[])):
                    raise ValueError("資料夾結構無效")
                for f in cfg.get("fits",{}).values():
                    x,y=np.asarray(f["x"],float),np.asarray(f["y"],float)
                    if x.ndim!=1 or x.shape!=y.shape or not len(x) or not np.isfinite([x,y]).all():
                        raise ValueError("擬合曲線格式無效")

    def publication_snapshot(self):
        from application.stages import augment
        from application.trial_export import Snapshot
        obj=self.capture()
        if self.visible_ids():
            shot=self.snapshot()
            if self.catalog.count_plot.isVisible():
                self.status.setText("製圖只取上圖。請在處理樹單獨顯示 counts 對照再製圖。")
                return shot
        else:
            shot=Snapshot((),"preview","counts",tuple(map(tuple,self.view.viewRange())),
                dict(chart=self.names[self.active],chart_id=self.active,ids=obj.view["ids"],widths=[],
                     display=obj.view["extra"]))
        result=augment(shot,obj.entries,obj.view)
        if not result.traces:
            raise ValueError("請先勾選曲線")
        return result

    def peak_defaults(self):
        return PeakConfig(**{k:self.preferences[k] for k in ("prominence_fraction","height_fraction","minimum_distance_cm","max_label_peaks")})
