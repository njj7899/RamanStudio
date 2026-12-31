"""Project-wide gesture journal. Numerical results are shared, editable metadata is detached."""
from copy import deepcopy
from dataclasses import dataclass, replace
from PySide6.QtCore import QObject, QTimer, QEvent, Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox, QSlider


def detach(project):
    entries = [replace(e, spectrum=replace(e.spectrum, metadata=deepcopy(e.spectrum.metadata)))
               for e in project.entries]
    return replace(project, entries=entries, view=deepcopy(project.view),
                   sheets=tuple(detach(p) for p in project.sheets))


def content(page):
    v = dict(page.view)
    for k in ("focus", "bounds", "scope", "saved_y", "closed_groups", "collapsed", "catalog_open", "order"):
        v.pop(k, None)
    catalog = {}
    for key, row in v.get("catalog", {}).items():
        fields = {k: val for k, val in row.items() if k != "expanded" and val != []}
        if fields:
            catalog[key] = fields
    v["catalog"] = catalog
    return (v, tuple((e.result.recipe, e.color, e.checked, e.parent, repr(e.spectrum.metadata))
                     for e in page.entries))


@dataclass
class Frame:
    project: object
    signature: tuple
    chart: str
    bounds: list

    @classmethod
    def read(cls, w):
        p = detach(w.capture())
        pages = {page.view["chart"]: content(page) for page in (p, *p.sheets)}
        return cls(p, (tuple(w.order), pages), w.active, p.view["bounds"])


class Journal(QObject):
    def __init__(self, w):
        super().__init__(w)
        self.w = w
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.flush)
        self.replaying = False
        self.pressed = False
        self.reset()
        QApplication.instance().installEventFilter(self)

    def reset(self):
        self.timer.stop()
        self.past, self.next = [], []
        self.current = self.saved = None

    def eventFilter(self, obj, e):
        t = e.type()
        # Leave the wheel to the containing scroll area, even with keyboard focus.
        if t == QEvent.Wheel and isinstance(obj, (QComboBox, QAbstractSpinBox, QSlider)):
            parent = obj.parentWidget()
            while parent is not None:
                if parent is self.w:
                    e.ignore()
                    return True
                parent = parent.parentWidget()
        if t not in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.KeyPress):
            return False
        if self.replaying or not hasattr(obj, "window") or obj.window() != self.w:
            return False
        design=getattr(self.w,"design",None)
        if design is not None:
            if t==QEvent.KeyPress and not isinstance(obj,(QLineEdit,QTextEdit,QPlainTextEdit,QAbstractSpinBox)):
                if e.modifiers()==Qt.ControlModifier and e.key() in (Qt.Key_Z,Qt.Key_Y):
                    design.proof.undo(e.key()==Qt.Key_Y)
                    return True
            return False
        if t==QEvent.KeyPress and e.key()==Qt.Key_Delete and obj in (self.w.plot,self.w.plot.viewport()):
            self.w.editor.remove_current()
            return True
        if t == QEvent.MouseButtonRelease:
            self.pressed = False
            self.schedule(0)
        elif t == QEvent.MouseButtonPress:
            if self.timer.isActive():
                self.flush()
            self.pressed = True
        elif e.key() in (Qt.Key_Z, Qt.Key_Y) and e.modifiers() == Qt.ControlModifier:
            if isinstance(obj, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
                return False
            self.step(e.key() == Qt.Key_Y)
            return True
        return False

    def schedule(self, delay=65):
        if not self.replaying and not self.w.restoring and self.w.records:
            self.timer.start(delay)

    def enabled(self):
        w = self.w
        for btn, stack in ((w.undo, self.past), (w.redo, self.next)):
            btn.setEnabled(bool(stack) and not (w.pending or w.job or w.writing))
            btn.setToolTip(stack[-1][1] if stack else "沒有可用步驟")

    def flush(self):
        w = self.w
        if self.replaying or w.restoring or w.writing or w.job or w.pending or not w.records:
            return
        self.timer.stop()
        if self.pressed and QApplication.mouseButtons():
            self.schedule()
            return
        new = Frame.read(w)
        old = self.current
        self.current = new
        if old is None:
            if not w.dirty:
                self.saved = new.signature
        else:
            label = None
            if old.signature != new.signature:
                a, b = old.project, new.project
                if old.signature[0] != new.signature[0]:
                    label = "變更圖頁"
                elif a.view.get("marks") != b.view.get("marks"):
                    label = "編輯標點"
                elif a.view.get("paper") != b.view.get("paper"):
                    label = "套用製圖"
                elif a.view["ids"] != b.view["ids"]:
                    label = "變更樣品"
                elif any(x.result.recipe != y.result.recipe for x,y in zip(a.entries,b.entries)):
                    label = "處理光譜"
                else:
                    label = "編輯圖表或資料樹"
            elif old.chart == new.chart and old.bounds != new.bounds:
                label = "變更視野"
            if label:
                self.past.append((old, label))
                del self.past[:-60]
                self.next.clear()
                self.dirty()
        self.enabled()

    def dirty(self):
        w = self.w
        w.dirty = self.current.signature != self.saved
        w.title()
        if w.dirty:
            w.autosave.start()
        else:
            w.autosave.stop()

    def step(self, redo=False):
        w = self.w
        if w.job or w.pending or w.writing:
            w.status.setText("請先等候工作完成或取消處理")
            return
        self.flush()
        src, dst = (self.next, self.past) if redo else (self.past, self.next)
        if not src:
            return
        frame, label = src[-1]
        self.replaying = True
        try:
            if frame.chart == w.active and frame.signature == self.current.signature:
                w.view.setRange(xRange=frame.bounds[0], yRange=frame.bounds[1], padding=0)
            else:
                context = w.path, w.saved_hash, w.session, list(w.notes)
                marking = w.editor.toggle.isChecked()
                try:
                    w.restore(detach(frame.project))
                except Exception:
                    w.restore(detach(self.current.project))
                    raise
                finally:
                    w.path, w.saved_hash, w.session, w.notes[:] = context
                if marking and not w.editor.toggle.isChecked():
                    w.editor.toggle.click()
                w.sync()
            dst.append((self.current, label))
            src.pop()
            self.current = frame
            self.dirty()
            self.enabled()
            w.status.setText(("重做" if redo else "復原") + " · " + label)
        finally:
            self.replaying = False
