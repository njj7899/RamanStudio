"""M2: single-window, in-memory Raman preprocessing."""
from dataclasses import replace

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFrame,
                               QScrollArea, QVBoxLayout, QWidget)

from application.preview import Preview, Recipe, State
from .preview_worker import PreviewJob
from .window import Viewer, label, button, CHECK


class AnalysisWindow(Viewer):
    applied = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Raman Data Tool  ·  M2 光譜處理")
        self.edition.setText("   /   光譜處理    M2")
        self.resize(1280, 740)
        self.setMinimumSize(990, 525)
        self.setStyleSheet(self.styleSheet() + """
          QCheckBox {padding:5px 0; font-weight:bold}
          QComboBox,QDoubleSpinBox {background:white;min-height:28px;color:#153657}
          QCheckBox:disabled,QDoubleSpinBox:disabled {color:#7b8a99}
          QPushButton:checked {color:white;background:#08665e;border-color:#08665e}
          QLabel#info {color:#125850;background:#dff3ef;border-radius:6px;padding:9px}
          QFrame#rule {background:#d1dce7;max-height:1px}
        """)
        self.current = self.draft = State()
        self.results = []
        self.history, self.future = [], []
        self.generation = 0
        self.worker = None
        self.pending = False
        self.action = "edit"
        self.saved_y = None
        self.delay = QTimer(self, singleShot=True, interval=150)
        self.delay.timeout.connect(self.launch)
        self.undo = button(self.toolbar, "復原", lambda: self.history_step("undo"))
        self.redo = button(self.toolbar, "重做", lambda: self.history_step("redo"))
        self.undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.redo.setShortcut("Ctrl+Y")
        self.raw = button(self.plot_controls, "查看原始", self.view_changed)
        self.raw.setCheckable(True)
        self.inspect = button(self.plot_controls, "查看基線", self.view_changed)
        self.inspect.setCheckable(True)
        self.baseline = pg.PlotDataItem(pen=pg.mkPen("#c34914", width=2,
                                                style=Qt.PenStyle.DashLine))
        self.baseline.hide()
        self.plot.addItem(self.baseline)

        self.panel = QScrollArea()
        self.panel.setFrameShape(QFrame.Shape.NoFrame)
        self.panel.setWidgetResizable(True)
        self.panel.setMinimumWidth(225)
        body = QWidget()
        self.panel.setWidget(body)
        tools = QVBoxLayout(body)
        tools.setContentsMargins(12, 11, 14, 8)
        tools.setSpacing(8)
        label(tools, "資料處理", "heading")
        self.scope = QComboBox()
        self.scope.addItems(["勾選的樣品", "僅目前樣品"])
        self.scope.currentIndexChanged.connect(self.sync)
        tools.addWidget(self.scope)
        self.target_text = label(tools, "", "soft")
        self.correct = QCheckBox("AsLS 扣背景")
        self.correct.clicked.connect(lambda value: self.change(enabled=value))
        tools.addWidget(self.correct)
        self.lam = self.number(tools, "平滑強度 λ", 1., 1e14, 0, 1e6)
        self.prob = self.number(tools, "不對稱係數 p", .000001, .999999, 6, .001)
        self.lam.valueChanged.connect(lambda v: self.change(lam=v))
        self.prob.valueChanged.connect(lambda v: self.change(p=v))
        self.clip = QCheckBox("扣除後負值歸零")
        self.clip.clicked.connect(lambda value: self.change(clip=value))
        tools.addWidget(self.clip)
        self.defaults = button(tools, "重設 AsLS 參數", lambda: self.change(
            lam=Recipe().lam, p=Recipe().p, clip=Recipe().clip))
        line = QFrame()
        line.setObjectName("rule")
        tools.addWidget(line)
        label(tools, "全圖顯示", "heading")
        self.normalize = QCheckBox("各自最大值歸一化")
        self.normalize.clicked.connect(lambda on: self.request(replace(self.draft, normalized=on)))
        tools.addWidget(self.normalize)
        note = label(tools, "每條曲線使用全範圍最大值，縮放不改變分母。", "soft")
        self.normalization_note = note
        note.setWordWrap(True)
        tools.addStretch()
        self.info = label(tools, "", "info")
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(68)
        self.abort = button(tools, "取消更新", self.stop)
        self.split.addWidget(self.panel)
        self.split.setCollapsible(2, False)
        self.split.setSizes([264, 767, 249])
        self.completed.connect(self.after_import)
        self.sync()

    @staticmethod
    def number(layout, title, low, high, decimals, step):
        label(layout, title, "soft")
        value = QDoubleSpinBox()
        value.setDecimals(decimals)
        value.setRange(low, high)
        value.setSingleStep(step)
        value.setKeyboardTracking(False)
        value.setGroupSeparatorShown(True)
        layout.addWidget(value)
        return value

    def visible_ids(self):
        return [i for i in range(len(self.records)) if self.samples.item(i).checkState() == CHECK]

    def focus(self):
        i = self.samples.currentRow()
        return i if i in self.visible_ids() else -1

    def targets(self):
        if not self.scope.currentIndex():
            return self.visible_ids()
        i = self.focus()
        return [] if i < 0 else [i]

    def sync(self):
        if not hasattr(self, "scope"):
            return
        ids = self.targets()
        row_id = self.focus()
        recipes = [self.draft.recipes[i] for i in ids]
        first = recipes[0] if recipes else Recipe()
        mixed = any(r != first for r in recipes)
        scope_text = (f"套用至樣品 {row_id+1}" if self.scope.currentIndex()==1
                      else f"套用至 {len(ids)} 筆")
        self.target_text.setText((scope_text if ids else "請點選已勾選的樣品")
                                 + ("  ·  混合設定" if mixed else ""))
        if self.scope.currentIndex()==2:
            hidden=len(set(ids)-set(self.visible_ids()))
            self.target_text.setText(self.target_text.text()+f"（含 {hidden} 筆未顯示）" if ids else "請按「選批次」指定目標")
        self.panel.setEnabled(bool(self.records) and not self.job and not self.closing)
        busy_history = self.pending and self.action != "edit"
        edit = bool(ids) and not busy_history
        for box, attr in ((self.correct, "enabled"), (self.clip, "clip")):
            multi = len({getattr(r, attr) for r in recipes}) > 1
            box.setTristate(multi)
            box.setCheckState(Qt.PartiallyChecked if multi else
                              CHECK if getattr(first, attr) else Qt.Unchecked)
        for field, attr in ((self.lam, "lam"), (self.prob, "p")):
            field.blockSignals(True)
            try:
                different = len({getattr(r, attr) for r in recipes}) > 1
                field.setValue(getattr(first, attr))
                field.setSuffix("  (混合)" if different else "")
            finally:
                field.blockSignals(False)
        self.correct.setEnabled(edit)
        for widget in (self.lam, self.prob, self.clip, self.defaults):
            widget.setEnabled(edit and any(r.enabled for r in recipes))
        self.normalize.setChecked(self.draft.normalized)
        self.normalize.setEnabled(bool(self.records) and not busy_history)
        self.undo.setEnabled(bool(self.history) and not self.pending and not self.job)
        self.redo.setEnabled(bool(self.future) and not self.pending and not self.job)
        self.raw.setEnabled(bool(self.visible_ids()) and not self.job)
        can_inspect = row_id >= 0 and self.results[row_id].baseline is not None
        self.inspect.setEnabled(can_inspect and not self.job)
        self.abort.setVisible(self.pending)
        self.files.setEnabled(not self.pending and not self.job)
        self.folder.setEnabled(not self.pending and not self.job)
        visible = self.visible_ids()
        n = sum(self.results[i].recipe.enabled for i in visible)
        if self.pending:
            message = "更新中，圖上保留前次結果"
        elif self.inspect.isChecked():
            message = f"樣品 {row_id+1}  ·  原始訊號與虛線基線"
        elif self.raw.isChecked():
            message = "暫看原始 counts，設定保留"
        elif visible:
            message = f"已扣背景 {n} / {len(visible)} 筆" + (
                "\n相對強度" if self.current.normalized else "\n原始單位 counts")
        else:
            message = "勾選樣品後即可處理"
        self.info.setText(message)

    def add_sample(self, path, spectrum):
        super().add_sample(path, spectrum)
        if self.current.normalized:
            self.history.append(self.current)
            self.future.clear()
            self.current = replace(self.current, normalized=False)
            self.notes.append("新增資料時已切回 counts，避免與相對強度混用。")
        self.results.append(Preview(Recipe(), spectrum.y_raw))
        self.current = self.draft = self.current.extend(len(self.records))

    def start(self, paths):
        if self.pending or not paths or self.job:
            return
        self.exit_compare()
        self.was_normalized = self.current.normalized
        self.render()
        super().start(paths)
        self.sync()

    def after_import(self):
        self.refresh()
        if self.was_normalized and self.added:
            self.status.setText(self.status.text() + "  ·  已切回 counts")
            self.render()

    def refresh(self):
        super().refresh()
        if hasattr(self, "scope"):
            self.render(fit_y=False)

    def focus_row(self, index):
        super().focus_row(index)
        if hasattr(self, "scope") and not self.job:
            self.render(fit_y=self.inspect.isChecked())

    def change(self, **fields):
        self.request(self.draft.edit(self.targets(), **fields),
                     debounce=bool({"lam","p"} & fields.keys()))

    def history_step(self, action):
        stack = self.history if action == "undo" else self.future
        if stack and not self.pending and not self.job:
            self.request(stack[-1].extend(len(self.records)), action=action)

    def request(self, state, *, debounce=False, action="edit"):
        if self.job or self.closing:
            return
        self.invalidate()
        self.draft = state
        self.action = action
        self.pending = True
        if self.inspect.isChecked() and state.normalized != self.current.normalized:
            self.exit_compare()
            self.render()
        self.status.setText("更新中…")
        self.sync()
        self.delay.start(150 if debounce else 0)

    def invalidate(self):
        self.delay.stop()
        self.generation += 1
        if self.worker:
            self.worker.stop.set()
        self.pending = False
        self.draft = self.current

    def launch(self):
        if self.worker or not self.pending:
            return
        tasks = []
        for i, result in enumerate(self.results):
            if self.draft.recipes[i] != result.recipe or (
                    self.draft.normalized and result.relative is None):
                tasks.append((i, self.records[i][0], result))
        focus = self.samples.currentRow()
        tasks.sort(key=lambda t: t[0] != focus)
        job = self.worker = PreviewJob(self.generation, self.draft, tasks, self)
        job.progress.connect(self.progress)
        job.finished.connect(self.finish)
        job.start()

    def progress(self, generation, step, count):
        if generation == self.generation and self.pending:
            self.status.setText(f"更新中   ·   {step} / {count}")

    def finish(self):
        job = self.worker
        self.worker = None
        job.deleteLater()
        if self.closing:
            self.close()
            return
        if job.generation != self.generation:
            if self.pending and not self.delay.isActive():
                self.launch()
            return
        self.pending = False
        gen,display,ids=getattr(self,"recipe_display",(-1,None,[]))
        use_recipe=gen==job.generation
        if not use_recipe:display=getattr(self,"display",None)
        if not job.errors and display and display.method!="none" and not job.state.normalized:
            candidate=[job.changes.get(i,r) for i,r in enumerate(self.results)]
            try:
                display.prepare(self.records,candidate,self.visible_ids())
                if use_recipe:display.prepare(self.records,candidate,ids)
            except ValueError as error:
                job.errors.append("請先調整歸一化區間 · "+str(error))
        if job.errors or len(job.changes) != len(job.tasks):
            self.draft = self.current
            failures = job.errors or ["未完成所有樣品"]
            self.notes.extend(failures)
            self.status.setText(f"未套用，保留前次結果  ·  {failures[0][:48]}")
        else:
            if use_recipe:self.display=display
            if self.action == "undo":
                self.future.append(self.current)
                self.history.pop()
            elif self.action == "redo":
                self.history.append(self.current)
                self.future.pop()
            elif self.current != job.state:
                self.history.append(self.current)
                del self.history[:-60]
                self.future.clear()
            extent_changed = any(
                (self.results[i].recipe.x_min, self.results[i].recipe.x_max) !=
                (result.recipe.x_min, result.recipe.x_max)
                for i,result in job.changes.items())
            for i, result in job.changes.items():
                self.results[i] = result
            self.current = self.draft = job.state
            self.notes.extend(job.warnings)
            self.status.setText(f"已更新   ·   {len(job.changes)} 筆" if job.changes
                                else "顯示設定已更新")
            if self.raw.isChecked():
                self.exit_compare()
            self.render()
            if extent_changed:
                self.saved_y = None
                self.fit()
        self.log_button.setEnabled(bool(self.notes))
        self.log_button.setText(f"讀取紀錄  {len(self.notes)}")
        bounds=getattr(self,"return_bounds",None)
        if bounds is not None:
            self.view.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
        self.sync()
        self.applied.emit()

    def stop(self):
        if self.pending:
            self.invalidate()
            self.status.setText("已取消更新，保留前次結果")
            self.sync()
        else:
            super().stop()

    def closeEvent(self, event):
        self.invalidate()
        if self.worker:
            self.closing = True
            if self.job:
                super().stop()
            event.ignore()
            return
        super().closeEvent(event)

    def clear(self):
        if self.job:
            return
        self.invalidate()
        self.exit_compare()
        self.current = self.draft = State()
        self.results.clear()
        self.history.clear()
        self.future.clear()
        super().clear()
        self.plot.addItem(self.baseline)
        self.baseline.hide()
        self.scope.setCurrentIndex(0)
        self.sync()

    def exit_compare(self):
        self.raw.setChecked(False)
        self.inspect.setChecked(False)
        self.saved_y = None

    def view_changed(self, checked):
        if checked:
            if self.saved_y is None:
                self.saved_y = self.view.viewRange()[1]
            (self.raw if self.sender() is self.inspect else self.inspect).setChecked(False)
        restore = None if checked else self.saved_y
        self.render()
        if restore is not None:
            self.view.setYRange(*restore, padding=0)
            self.saved_y = None

    def render(self, fit_y=True):
        focus = self.focus()
        visible = self.visible_ids()
        if self.inspect.isChecked() and (focus < 0 or self.results[focus].baseline is None):
            self.exit_compare()
            fit_y = True
        checking = self.inspect.isChecked()
        original = self.raw.isChecked() or checking
        norm = self.current.normalized and not original
        units = "Relative intensity" if norm else "Intensity (counts)"
        self.plot.setLabel("left", units)
        self.mode.setText("基線檢視" if checking else "原始光譜" if self.raw.isChecked()
                          else "光譜比較" if len(visible)>1 else "光譜")
        self.raw.setText("返回處理" if self.raw.isChecked() else "查看原始")
        self.inspect.setText("返回比較" if checking else "查看基線")
        self.baseline.setVisible(checking)
        active = {focus} if checking else set(visible)
        self.samples.blockSignals(True)
        try:
            for i, (s, curve) in enumerate(self.records):
                result = self.results[i]
                x,raw = result.xy(s)
                y = raw if original else result.y(norm)
                if (curve.yData is None or curve.yData.shape != y.shape or
                        curve.yData.ctypes.data != y.ctypes.data or curve.xData.ctypes.data != x.ctypes.data):
                    curve.setData(x, y)
                curve.setVisible(i in active)
                item = self.samples.item(i)
                title = f"{i+1}  {s.metadata.display_name}"
                if hasattr(item,"childCount") and item.childCount():
                    title=f"{i+1}  [{item.childCount()}]  {s.metadata.display_name}"
                if hasattr(self,"batch_ids"):
                    group=self.group_names.get(item.uid)
                    if group:
                        title+=f" · {group}"
                    if self.scope.currentIndex()==2 and item.uid in self.batch_ids:
                        title="【批】"+title
                if result.recipe.cropped:
                    title += "   · 已切"
                if i == self.samples.currentRow():
                    self.detail.setText(f"{len(x):,} 點   ·   {x[0]:g} – {x[-1]:g} cm⁻¹")
                if result.recipe.enabled:
                    title += "   · 已扣"
                if result.recipe.smoothing!="none":
                    title += "   · 平滑"
                if s.metadata.warning_messages:
                    title += "  ⚠"
                if item.text() != title:
                    item.setText(title)
        finally:
            self.samples.blockSignals(False)
        if checking:
            self.baseline.setData(self.records[focus][1].xData, self.results[focus].baseline)
        if fit_y and active:
            self.fit_vertical(active, checking)
        self.readout.setText("滾輪縮放   ·   拖曳平移   ·   雙擊回到全圖")
        self.sync()

    def fit_vertical(self, active, checking):
        low, high = self.view.viewRange()[0]
        low_y, high_y = np.inf, -np.inf
        for i in active:
            s, curve = self.records[i]
            a, b = curve.xData.searchsorted(low), curve.xData.searchsorted(high, side="right")
            if b <= a:
                continue
            ys = [curve.yData[a:b]]
            if checking:
                ys.append(self.results[i].baseline[a:b])
            for y in ys:
                low_y = min(low_y, float(y.min()))
                high_y = max(high_y, float(y.max()))
        if high_y >= low_y:
            self.view.setYRange(low_y, high_y, padding=.08)

    def point_text(self, i, j):
        raw = self.results[i].xy(self.records[i][0])[1][j]
        if self.inspect.isChecked():
            return f"原始 {raw:.5g}   ·   基線 {self.results[i].baseline[j]:.5g} counts"
        norm = self.current.normalized and not self.raw.isChecked()
        return f"{self.records[i][1].yData[j]:.5g}" + (" 相對強度" if norm else " counts")
