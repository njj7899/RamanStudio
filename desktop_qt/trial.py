from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QSignalBlocker, Qt, QUrl, QStandardPaths
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QLineEdit, QMessageBox, QVBoxLayout)

from application.trial_export import Snapshot, Trace
from .analysis_window import AnalysisWindow
from .window import COLORS, button, label, row
from .trial_image import plot_image


class Trial(AnalysisWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Raman Data Tool  ·  M3 實驗室試用版")
        self.edition.setText(" /  M3")
        self.sources = []
        self.colors = []
        self.directory = Path(QStandardPaths.writableLocation(
            QStandardPaths.DocumentsLocation)) / "Raman-M3" / "exports"
        self.options = (True, True, False)
        self.copy_plot = button(self.toolbar, "複製圖片", self.copy)
        self.send = button(self.toolbar, "匯出…", self.open_output, "primary")
        self.send.setShortcut("Ctrl+E")
        sidebar = self.samples.parentWidget().layout()
        actions = row(sidebar)
        self.rename = button(actions, "名稱與顏色", self.edit)
        self.axes = button(actions, "座標範圍", self.ranges)
        self.samples.itemDoubleClicked.connect(lambda *_: self.edit())
        self.setStyleSheet(self.styleSheet() + """
          QLineEdit {background:white; padding:6px; border:1px solid #b8cde0;border-radius:4px}
          QPushButton#primary {background:#0968af;color:white}
          QPushButton#primary:disabled {background:#dce5ee;color:#67788a}
        """)
        self.sync()

    def add_sample(self, path, spectrum):
        self.sources.append(Path(path).name)
        self.colors.append(COLORS[len(self.colors) % len(COLORS)])
        super().add_sample(path, spectrum)

    def clear(self):
        if not self.job:
            self.sources.clear()
            self.colors.clear()
        super().clear()

    def sync(self):
        super().sync()
        if not hasattr(self, "axes"):
            return
        ready = not (self.job or self.pending or self.closing)
        self.rename.setEnabled(ready and self.samples.currentRow() >= 0)
        for b in (self.copy_plot, self.send, self.axes):
            b.setEnabled(ready and bool(self.visible_ids()))

    def decorate(self, index, name, color):
        spectrum, curve = self.records[index]
        spectrum.metadata.display_name = name.strip() or self.sources[index]
        self.colors[index] = color.name()
        curve.setPen(pg.mkPen(color, width=1))
        icon = QPixmap(14, 14)
        icon.fill(color)
        with QSignalBlocker(self.samples):
            self.samples.item(index).setIcon(QIcon(icon))
        self.render(fit_y=False)

    def form(self, title):
        d = QDialog(self)
        d.setWindowTitle(title)
        d.setMinimumWidth(390)
        layout = QVBoxLayout(d)
        layout.setSpacing(12)
        return d, layout

    @staticmethod
    def confirm(d, layout, text):
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(text)
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        layout.addWidget(buttons)

    def edit(self):
        if not self.rename.isEnabled():
            return
        i = self.samples.currentRow()
        d, box = self.form(f"樣品 {i+1}  ·  名稱與顏色")
        label(box, self.sources[i], "soft").setWordWrap(True)
        name = QLineEdit(self.records[i][0].metadata.display_name)
        box.addWidget(name)
        color = QColor(self.colors[i])

        def choose():
            nonlocal color
            chosen = QColorDialog.getColor(color, d, "曲線顏色")
            if chosen.isValid():
                color = chosen
                style()

        def style():
            ink = "white" if color.lightness() < 135 else "#142d45"
            pick.setStyleSheet(f"background:{color.name()};color:{ink}")

        if hasattr(self,"widths"):
            from PySide6.QtWidgets import QDoubleSpinBox
            uid=self.samples.item(i).uid
            label(box,"線寬　·　設為 0 沿用本圖設定")
            width=QDoubleSpinBox()
            width.setRange(0,5)
            width.setSingleStep(.5)
            width.setSpecialValueText("沿用本圖")
            width.setValue(self.widths.get(uid,0))
            box.addWidget(width)
        pick = button(box, "選擇顏色…", choose)
        style()
        self.confirm(d, box, "套用")
        if d.exec():
            if hasattr(self,"widths"):
                if width.value():
                    self.widths[uid]=max(.5,width.value())
                else:
                    self.widths.pop(uid,None)
            if hasattr(self,"paper") and uid in self.paper.get("lines",{}):
                self.paper["lines"][uid].update(color=color.name(),width=self.widths.get(uid,self.display.width))
            self.decorate(i, name.text(), color)

    def ranges(self):
        d, box = self.form("座標範圍")
        if hasattr(self,"picker"):
            from .picking import Chart
            chart=Chart(self,box,publication=hasattr(self,"catalog"))
            chart.range_button(lambda v:fill(0,v),"選 X 區間")
            chart.range_button(lambda v:fill(2,v),"選 Y 高度","y")
        form = QFormLayout()
        box.addLayout(form)
        fields = []
        for axis, pair in zip(("X  (cm⁻¹)", "Y"), self.view.viewRange()):
            for end, value in zip(("下限", "上限"), pair):
                field = QLineEdit(f"{value:.12g}")
                form.addRow(axis + "  " + end, field)
                fields.append(field)
        def fill(start,values):
            for field,value in zip(fields[start:],values):
                field.setText(str(float(value)))

        def fit_axis(axis):
            arrays=[]
            try:
                if axis:
                    lo,hi=(float(f.text()) for f in fields[:2])
                curves=[c for _,c in self.records]
                if hasattr(self,"catalog"):
                    curves.extend(c for plot,c in self.catalog.lines if plot is self.plot)
                for curve in curves:
                    if not curve.isVisible():
                        continue
                    if not axis:
                        arrays.append(curve.xData)
                    else:
                        mask=(curve.xData>=lo)&(curve.xData<=hi)
                        arrays.append(curve.yData[mask])
                        if self.inspect.isChecked():
                            arrays.append(self.baseline.yData[mask])
                values=[a for a in arrays if len(a)]
                low=min(a.min() for a in values)
                high=max(a.max() for a in values)
                pad=(high-low)*.06 if axis else 0.
                if low==high:
                    pad=max(1.,abs(low)*.05)
                fill(axis*2,(low-pad,high+pad))
            except ValueError:
                QMessageBox.warning(d,"無法調整","請確認 X 範圍內有可見的資料點。")

        buttons=row(box)
        button(buttons,"自動調整 X",lambda:fit_axis(0))
        button(buttons,"自動調整 Y",lambda:fit_axis(1))
        if hasattr(self,"catalog"):
            lock=QCheckBox("切換處理樹曲線時固定 Y 範圍")
            lock.setChecked(getattr(self.catalog,"keep_y",False))
            box.addWidget(lock)
        self.confirm(d, box, "套用")
        while d.exec():
            try:
                bounds = [float(f.text()) for f in fields]
                x, y = bounds[:2], bounds[2:]
                if not np.isfinite(bounds).all() or x[0]>=x[1] or y[0]>=y[1] or max(map(abs,bounds))>1e100:
                    raise ValueError
            except ValueError:
                QMessageBox.warning(self, "範圍無效", "請輸入有限數值，下限須小於上限。")
                continue
            before=self.view.viewRange()
            for i,limits in enumerate((x,y)):
                for j,value in enumerate(before[i]):
                    if fields[2*i+j].text()==f"{value:.12g}":
                        limits[j]=value
            if hasattr(self,"catalog"):self.catalog.keep_y=lock.isChecked()
            self.view.setRange(xRange=x,yRange=y,padding=0)
            break

    def snapshot(self):
        if self.pending or self.job or self.closing:
            raise ValueError("請等待讀取或處理完成")
        mode = "baseline" if self.inspect.isChecked() else "raw" if self.raw.isChecked() else "preview"
        unit = "relative" if mode=="preview" and self.current.normalized else "counts"
        traces = []
        for i, (s, curve) in enumerate(self.records):
            if curve.isVisible():
                traces.append(Trace(i+1, s.metadata.display_name, self.sources[i], self.colors[i],
                                    *self.results[i].xy(s), self.results[i], curve.yData))
        if not traces:
            raise ValueError("請先勾選樣品")
        return Snapshot(tuple(traces), mode, unit, tuple(map(tuple, self.view.viewRange())))

    def copy(self):
        try:
            image = plot_image(self.plot, self.snapshot())
            QApplication.clipboard().setImage(image)
            self.status.setText("已複製圖表與圖例，可直接貼上")
        except Exception as exc:
            QMessageBox.warning(self, "無法複製", str(exc))

    def open_output(self):
        self.export_dialog()

    def export_dialog(self):
        shot = self.snapshot()
        d, box = self.form("匯出目前圖表與數據")
        d.setMinimumWidth(480)
        mode = {"raw":"原始", "baseline":"原始與基線", "preview":"目前處理設定"}[shot.mode]
        unit = "相對強度" if shot.unit=="relative" else "counts"
        n = sum(t.preview.recipe.enabled for t in shot.traces)
        label(box, f"{len(shot.traces)} 條   ·   {mode}   ·   {unit}", "heading")
        label(box, "、".join(t.label() for t in shot.traces[:5]) +
              (" …" if len(shot.traces)>5 else "")).setWordWrap(True)
        (a,b),(c,e) = shot.bounds
        description=label(box, f"X  {a:.6g} – {b:.6g} cm⁻¹     Y  {c:.6g} – {e:.6g}", "soft")
        png, data, crop = [QCheckBox(s) for s in ("PNG 圖片與圖例（目前視野）",
            "CSV 數據（保留的全部資料點）", "　只匯出目前 X 範圍的資料點")]
        cut=sum(t.preview.recipe.cropped for t in shot.traces)
        chart=None
        if hasattr(self,"picker"):
            from .picking import Chart
            from dataclasses import replace
            d.resize(800,690)
            box.setSpacing(6)
            data.setText("CSV 數據")
            chart=Chart(self,box)
            chart.export_range(crop)
            chart.plot.showGrid(x=self.display.grid,y=self.display.grid,alpha=.13)
            for curve in chart.curves.values():
                pen=curve.opts["pen"]
                pen.setWidthF(self.display.width)
                curve.setPen(pen)
            def describe():
                (lo,hi),(bottom,top)=chart.bounds()
                description.setText(f"預覽 X  {lo:.7g} – {hi:.7g} cm⁻¹     Y  {bottom:.6g} – {top:.6g}")
            chart.plot.getViewBox().sigRangeChanged.connect(describe)
            png.setText("PNG 圖片與圖例（預覽範圍）")
            crop.setText("　CSV 只輸出預覽 X 範圍")
        if cut:
            label(box,f"{cut} 條已切割，原始值欄也只輸出保留區間。","soft")
        for check, state in zip((png,data,crop),self.options):
            check.setChecked(state)
            box.addWidget(check)
        crop.setEnabled(data.isChecked())
        extra=QCheckBox("另存完整原圖與上下對照圖（包含已切除的區間）")
        if hasattr(self,"comparison_images"):
            extra.setChecked(self.keep_original)
            extra.setEnabled(png.isChecked())
            png.toggled.connect(extra.setEnabled)
            box.addWidget(extra)
        data.toggled.connect(crop.setEnabled)
        label(box, f"處理欄含 {n} 條扣背景結果。畫面值另列，設定與來源檔名附於 JSON。","soft").setWordWrap(True)
        target = label(box, str(self.directory), "soft")
        target.setWordWrap(True)

        def browse():
            folder = QFileDialog.getExistingDirectory(d, "選擇輸出位置", target.text())
            if folder:
                target.setText(folder)

        links=row(box)
        button(links, "變更輸出位置…", browse)
        if chart:
            from PySide6.QtWidgets import QLabel
            def preview():
                chart.picker.stop()
                shown=replace(shot,bounds=chart.bounds())
                image=plot_image(chart.plot,shown)
                preview_dialog,layout=self.form("PNG 成圖預覽")
                picture=QLabel()
                layout.addWidget(picture)
                picture.setPixmap(QPixmap.fromImage(image.scaled(820,480,Qt.KeepAspectRatio,Qt.SmoothTransformation)))
                button(layout,"返回調整",preview_dialog.accept)
                preview_dialog.exec()
                preview_dialog.deleteLater()
                chart.arm(chart.export_slot)
            button(links,"成圖預覽",lambda:self.guard(preview))
            button(links,"匯出完整專案…",lambda:d.done(3))
        self.confirm(d, box, "建立新資料夾並匯出")
        while d.exec():
            if d.result()==3:
                self.guard(self.export_project)
                return
            try:
                prefs = png.isChecked(), data.isChecked(), crop.isChecked()
                folder = Path(target.text())
                folder.mkdir(parents=True, exist_ok=True)
                if chart:
                    chart.picker.stop()
                    shot=replace(shot,bounds=chart.bounds())
                image = plot_image(chart.plot if chart else self.plot, shot) if prefs[0] else None
                pair=self.comparison_images(shot,image) if prefs[0] and extra.isChecked() else None
                dest = shot.save(folder, image, *prefs[1:],pair=pair)
                self.keep_original=extra.isChecked()
            except Exception as exc:
                QMessageBox.warning(self, "匯出失敗，請調整後重試", str(exc))
                continue
            self.options, self.directory = prefs, folder
            self.status.setText("已匯出  ·  " + dest.name)
            if QMessageBox.question(self, "匯出完成", f"{dest}\n\n開啟資料夾？") == QMessageBox.Yes:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest)))
            break
