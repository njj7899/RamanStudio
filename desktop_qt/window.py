"""M1: inspect raw spectra without touching existing workspaces."""
from __future__ import annotations

import time
from queue import Empty

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPixmap, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMainWindow, QPlainTextEdit, QPushButton,
    QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from .loader import ImportJob

COLORS = ("#1366c5", "#d05518", "#00846f", "#8044c4", "#ba275b",
          "#187e99", "#a77909", "#495abe", "#558128", "#924636")
CHECK = Qt.CheckState.Checked
STYLE = """
QWidget {background:#f3f6fa;color:#203146;font:10pt 'Microsoft JhengHei UI'}
QFrame#top,QFrame#top QLabel {background:#122b44;color:#ffffff}
QLabel#brand {font:600 15pt 'Segoe UI'}
QLabel#heading {font-size:12pt;font-weight:bold}
QLabel#soft {color:#52647a}
QLabel#intro {font-size:16pt;font-weight:bold;color:#164d81}
QPushButton {background:#ffffff;border:1px solid #cbd6e2;border-radius:5px;
padding:6px 11px;font-weight:bold;color:#294968}
QPushButton:hover {background:#e2edfb;border-color:#6289b9}
QPushButton:focus {border:1px solid #3183cc}
QPushButton:disabled {color:#8494a5;background:#edf1f6}
QPushButton#primary {background:#126cc4;color:white;border-color:#126cc4}
QPushButton#primary:hover {background:#0854a4}
QPushButton#primary:disabled {background:#668bab}
QListWidget,QTreeWidget,QPlainTextEdit {background:white;border:1px solid #d6e0eb;border-radius:6px}
QTreeWidget::item {padding:5px 2px;border-bottom:1px solid #edf1f6;color:#213449}
QTreeWidget::item:selected {background:#dfefff;color:#103d6a}
QTreeWidget::item:hover {background:#eef5fc}
QListWidget::item {padding:8px 4px;border-bottom:1px solid #edf1f6;color:#213449}
QListWidget::item:selected {background:#dfefff;color:#103d6a}
QListWidget::item:hover {background:#eef5fc}
QSplitter::handle {background:#e3eaf3}
QStackedWidget {background:white;border:1px solid #d6e0eb;border-radius:6px}
QLabel#issue {color:#955105}
"""


def row(box):
    layout = QHBoxLayout()
    layout.setSpacing(8)
    box.addLayout(layout)
    return layout


def label(layout, text, kind=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(kind)
    layout.addWidget(widget)
    return widget


def button(layout, text, slot, kind=""):
    widget = QPushButton(text)
    widget.setObjectName(kind)
    widget.clicked.connect(slot)
    layout.addWidget(widget)
    return widget


class Viewer(QMainWindow):
    sample_list_type = QListWidget
    sample_item_type = QListWidgetItem
    completed = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Raman Data Tool  ·  M1 原始光譜")
        self.resize(1180, 735)
        self.setMinimumSize(840, 490)
        self.setAcceptDrops(True)
        self.setStyleSheet(STYLE)
        self.records = []
        self.paths = set()
        self.notes = []
        self.job = None
        self.closing = False
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self.drain)
        self.last_fit = 0.0

        base = QWidget()
        self.setCentralWidget(base)
        layout = QVBoxLayout(base)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QFrame()
        header.setObjectName("top")
        top = QHBoxLayout(header)
        top.setContentsMargins(20, 13, 20, 13)
        label(top, "RamanStudio", "brand")
        self.edition = label(top, "   /   原始光譜    M1")
        self.toolbar = top
        top.addStretch()
        self.folder = button(top, "加入資料夾", self.choose_folder)
        self.files = button(top, "＋  加入檔案", self.choose_files, "primary")
        self.files.setShortcut(QKeySequence.StandardKey.Open)
        self.files.setToolTip("Ctrl+O")
        layout.addWidget(header)

        split = QSplitter()
        self.split = split
        layout.addWidget(split, 1)
        left = QWidget()
        sidebar = QVBoxLayout(left)
        sidebar.setContentsMargins(16, 10, 10, 4)
        heading = row(sidebar)
        self.sample_heading = heading
        label(heading, "樣品", "heading")
        heading.addStretch()
        self.count = label(heading, "", "soft")
        options = row(sidebar)
        button(options, "全顯示", lambda: self.select(True))
        button(options, "全隱藏", lambda: self.select(False))
        options.addStretch()
        self.clear_button = button(options, "清空", self.clear)
        self.clear_button.setToolTip("只移除視窗內的資料，不會刪除檔案")
        self.samples = self.sample_list_type()
        self.samples.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.samples.itemChanged.connect(self.toggle)
        self.samples.currentRowChanged.connect(self.focus_row)
        sidebar.addWidget(self.samples, 1)
        self.detail = label(sidebar, "", "soft")
        self.detail.setWordWrap(True)
        split.addWidget(left)
        right = QWidget()
        main = QVBoxLayout(right)
        main.setContentsMargins(12, 10, 16, 4)
        controls = row(main)
        self.plot_controls = controls
        self.chart_layout = main
        self.mode = label(controls, "光譜圖", "heading")
        controls.addStretch()
        self.rect = button(controls, "框選放大", self.zoom_mode)
        self.rect.setCheckable(True)
        button(controls, "回到全圖", self.fit)
        self.stack = QStackedWidget()
        main.addWidget(self.stack, 1)
        empty = QWidget()
        empty.setStyleSheet("background:white")
        welcome = QVBoxLayout(empty)
        welcome.addStretch()
        self.prompt = label(welcome, "拖入光譜檔案或資料夾", "intro")
        self.subtitle = label(welcome, "ASC   /   TXT   /   CSV   /   XLSX", "soft")
        for item in (self.prompt, self.subtitle):
            item.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome.addStretch()
        self.stack.addWidget(empty)
        self.plot = pg.PlotWidget(background="w")
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()
        self.plot.setLabel("bottom", "Raman shift (cm⁻¹)")
        self.plot.setLabel("left", "Intensity (counts)")
        for side in ("bottom", "left"):
            axis = self.plot.getAxis(side)
            axis.setPen("#9aadc1")
            axis.setTextPen("#304962")
            axis.enableAutoSIPrefix(False)
        self.plot.showGrid(x=True, y=True, alpha=0.13)
        self.view = self.plot.getViewBox()
        self.view.disableAutoRange()
        self.plot.scene().sigMouseMoved.connect(self.cursor_at)
        self.plot.scene().sigMouseClicked.connect(self.graph_click)
        self.stack.addWidget(self.plot)
        self.readout = label(main, "滾輪縮放   ·   拖曳平移   ·   雙擊回到全圖", "soft")
        split.addWidget(right)
        split.setSizes([275, 905])
        split.setCollapsible(0, False)
        split.setCollapsible(1, False)

        bottom = row(layout)
        bottom.setContentsMargins(16, 3, 16, 10)
        self.status = label(bottom, "就緒  ·  僅在記憶體內檢視")
        bottom.addStretch()
        self.cancel_button = button(bottom, "停止讀取", self.stop)
        self.cancel_button.hide()
        self.log_button = button(bottom, "讀取紀錄", self.show_log)
        self.log_button.setEnabled(False)
        QShortcut(QKeySequence("Esc"), self, activated=self.stop)
        self.refresh()

    def choose_files(self):
        names, _ = QFileDialog.getOpenFileNames(
            self, "加入光譜", "", "光譜檔案 (*.asc *.txt *.csv *.xlsx)")
        self.start(names)

    def choose_folder(self):
        name = QFileDialog.getExistingDirectory(self, "加入資料夾（包含子資料夾）")
        if name:
            self.start([name])

    def dragEnterEvent(self, event):
        if not self.job and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths and not self.job:
            event.acceptProposedAction()
            self.start(paths)

    def start(self, paths):
        if self.job or not paths:
            return
        self.cancelled = False
        self.added = self.skipped = 0
        self.fit_batch = not any(c.isVisible() for _, c in self.records)
        self.last_fit = 0.0
        self.job = ImportJob(paths, self.paths, self)
        self.status.setText("掃描與讀取中…")
        for widget in (self.files, self.folder, self.clear_button):
            widget.setEnabled(False)
        self.cancel_button.show()
        self.job.start()
        self.timer.start()

    def stop(self):
        if self.job:
            self.cancelled = True
            self.job.requestInterruption()
            self.status.setText("正在停止，等待目前檔案讀取完成…")
        else:
            self.rect.setChecked(False)
            self.zoom_mode(False)

    def closeEvent(self, event):
        if self.job:
            self.closing = True
            self.stop()
            event.ignore()
        else:
            event.accept()

    @Slot()
    def drain(self):
        job = self.job
        if not job:
            return
        before = self.added
        start = time.perf_counter()
        while time.perf_counter() - start < 0.012:
            try:
                path, spectrum, issue = job.items.get_nowait()
            except Empty:
                break
            if self.cancelled:
                continue
            if issue:
                self.skipped += 1
                self.notes.append(f"{path}\n{issue}")
                continue
            try:
                self.add_sample(path, spectrum)
            except Exception as exc:
                self.skipped += 1
                self.notes.append(f"{path}\n無法繪圖：{exc}")
                continue
            self.added += 1
        if self.added != before:
            self.refresh()
            if self.fit_batch and time.perf_counter() - self.last_fit > 0.25:
                self.fit()
                self.last_fit = time.perf_counter()
        self.log_button.setEnabled(bool(self.notes))
        self.log_button.setText(f"讀取紀錄  {len(self.notes)}")
        if not (job.isFinished() and job.items.empty()):
            if not job.isInterruptionRequested():
                self.status.setText(f"讀取中   ·   已加入 {self.added} 筆   ·   略過 {self.skipped} 筆")
            return
        self.timer.stop()
        if self.fit_batch and self.added:
            self.fit()
        self.last_read_seconds = job.read_seconds
        self.job = None
        job.deleteLater()
        self.cancel_button.hide()
        for widget in (self.files, self.folder, self.clear_button):
            widget.setEnabled(True)
        state = "已停止" if self.cancelled else "讀取完成"
        self.status.setText(f"{state}   ·   加入 {self.added} 筆   ·   略過 {self.skipped} 筆")
        self.completed.emit()
        if self.closing:
            self.close()

    def add_sample(self, path, spectrum):
        index = len(self.records)
        color = COLORS[index % len(COLORS)]
        curve = pg.PlotDataItem(
            spectrum.x_raw, spectrum.y_raw, pen=pg.mkPen(color, width=1),
            clipToView=False, autoDownsample=False, skipFiniteCheck=True)
        self.plot.addItem(curve)
        self.paths.add(path)
        self.records.append((spectrum, curve))
        warnings = spectrum.metadata.warning_messages
        if warnings:
            self.notes.append(str(path) + "\n" + "\n".join(warnings))
        swatch = QPixmap(13, 13)
        swatch.fill(QColor(color))
        item = self.sample_item_type(QIcon(swatch), f"{index + 1}  {path.name}" + ("  ⚠" if warnings else ""))
        item.setToolTip("\n".join([str(path), *warnings]))
        item.setCheckState(CHECK)
        parent = getattr(self,"parents",{}).get(index)
        if parent is None:
            self.samples.addItem(item)
        else:
            self.samples.addItem(item,parent)
        if index == 0:
            self.samples.setCurrentRow(0)

    def toggle(self, item):
        self.records[self.samples.row(item)][1].setVisible(item.checkState() == CHECK)
        self.refresh()

    def select(self, visible):
        self.samples.blockSignals(True)
        try:
            for i, (_, curve) in enumerate(self.records):
                self.samples.item(i).setCheckState(CHECK if visible else Qt.CheckState.Unchecked)
                curve.setVisible(visible)
        finally:
            self.samples.blockSignals(False)
        self.refresh()

    def clear(self):
        if self.job:
            return
        self.plot.clear()
        self.samples.blockSignals(True)
        try:
            self.samples.clear()
        finally:
            self.samples.blockSignals(False)
        self.records.clear()
        self.paths.clear()
        self.notes.clear()
        self.detail.clear()
        self.readout.clear()
        self.status.setText("已清空檢視，來源檔案保持不變")
        self.log_button.setEnabled(False)
        self.log_button.setText("讀取紀錄")
        self.refresh()

    def refresh(self):
        size = len(self.records)
        # The tree can change checks with signals blocked before curves redraw.
        count = sum(self.samples.item(i).checkState()==CHECK for i in range(size))
        self.count.setText(f"顯示 {count} / {size}")
        self.stack.setCurrentIndex(int(count > 0))
        self.mode.setText("原始疊圖" if count > 1 else "原始光譜")
        self.prompt.setText("勾選樣品以顯示光譜" if size else "拖入光譜檔案或資料夾")
        self.subtitle.setText("左側可全選或逐筆勾選" if size else "ASC   /   TXT   /   CSV   /   XLSX")
        self.readout.setText("滾輪縮放   ·   拖曳平移   ·   雙擊回到全圖")

    def focus_row(self, index):
        if not 0 <= index < len(self.records):
            return
        s, _ = self.records[index]
        self.detail.setText(f"{len(s.x_raw):,} 點   ·   {s.x_raw[0]:g} – {s.x_raw[-1]:g} cm⁻¹")

    def fit(self):
        if self.records:
            self.view.autoRange(padding=0.04)

    def zoom_mode(self, enabled):
        self.view.setMouseMode(pg.ViewBox.RectMode if enabled else pg.ViewBox.PanMode)
        self.rect.setText("切回平移" if enabled else "框選放大")

    def graph_click(self, event):
        if event.double():
            self.fit()

    def cursor_at(self, pos):
        i = self.samples.currentRow()
        if not 0 <= i < len(self.records) or not self.view.sceneBoundingRect().contains(pos):
            return
        spectrum, curve = self.records[i]
        if not curve.isVisible():
            self.readout.setText("選取一條可見曲線以查看最近的量測點")
            return
        x = self.view.mapSceneToView(pos).x()
        xs = curve.xData
        if not xs[0] <= x <= xs[-1]:
            self.readout.setText("游標在目前樣品範圍外")
            return
        j = min(int(np.searchsorted(xs, x)), len(xs)-1)
        if j and x - xs[j-1] < xs[j] - x:
            j -= 1
        self.readout.setText(f"樣品 {i+1}   ·   {xs[j]:.3f} cm⁻¹   ·   {self.point_text(i, j)}")

    def point_text(self, i, j):
        return f"{self.records[i][0].y_raw[j]:.4g} counts"

    def show_log(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("讀取紀錄")
        dialog.resize(650, 400)
        box = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText("\n\n".join(self.notes))
        box.addWidget(text)
        dialog.exec()
        dialog.deleteLater()
