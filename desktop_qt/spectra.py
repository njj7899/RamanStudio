"""Secondary tools live in the same viewer. All numerical processing uses core."""
from dataclasses import asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox,QComboBox,QFileDialog,QFormLayout,QLineEdit,
    QSpinBox,QPlainTextEdit,QMenu,QSlider,QHBoxLayout)

from application.display import Display, origin
from application.preview import Recipe
from application.project import stamp
from core.processing import detect_peaks
from core.raman_config import PeakConfig
from .window import button,label,row
from .projects import Projects
from .trial_image import plot_image


METHODS={"none":"原始單位","maximum":"各自最大值","global_maximum":"全圖最大值",
         "range_maximum":"區間最大值","range_maximum_global":"區間最大值再全圖壓縮"}
SMOOTH={"none":"不平滑","simple":"移動平均（比例）","savgol":"Savitzky–Golay",
        "percentile_savgol":"百分位去尖峰 + SG"}


def combo(options,selected):
    box=QComboBox()
    for key,name in options.items():
        box.addItem(name,key)
    box.setCurrentIndex(box.findData(selected))
    return box


class Spectra(Projects):
    def __init__(self,root=None):
        self.display=Display()
        self.prepared={}
        super().__init__(root)
        self.tools_button=button(self.toolbar,"工具 ▾",lambda:None)
        self.toolbar.insertWidget(3,self.tools_button)
        self.tools=QMenu(self)
        self.tools.setStyleSheet(self.menu.styleSheet())
        self.tools_button.setMenu(self.tools)
        for title,callback in [("背景與平滑…",self.processing),("尋峰與峰表…",self.peaks),
                               ("歸一化、平移與瀑布圖…",self.overlay),
                               ("重設疊圖",lambda:self.apply_display(Display())),
                               ("儲存處理模板…",self.template_save),("套用處理模板…",self.template_load),
                               ("匯出 Origin 表格…",self.export_origin),("逐條輸出圖片與數據…",self.batch_dialog)]:
            self.tool(title,callback)
        panel=self.panel.widget().layout()
        advanced=button(panel,"背景與平滑…",lambda:self.guard(self.processing))
        panel.insertWidget(panel.indexOf(self.defaults)+1,advanced)
        self.normalize.clicked.disconnect()
        self.normalize.clicked.connect(self.quick_normalize)
        self.applied.connect(self.method_label)
        self.samples.currentRowChanged.connect(self.method_label)
        self.scope.currentIndexChanged.connect(self.method_label)

    def tool(self,title,callback):
        self.tools.addAction(title).triggered.connect(lambda *_:self.guard(callback))

    def method_label(self,*_):
        if len(self.results)!=len(self.records):
            return
        methods={self.results[i].recipe.method for i in self.targets()}
        self.correct.setText(("混合" if len(methods)>1 else "AirPLS" if methods=={"airpls"} else "AsLS")+" 扣背景")
        self.defaults.setText("重設背景參數")
        if methods=={"airpls"}:
            self.prob.setEnabled(False)

    def reset_session(self):
        self.display=Display()
        self.prepared={}
        super().reset_session()

    def extra_view(self):
        return asdict(self.display)

    def validate_view(self,obj):
        super().validate_view(obj)
        opt=Display(**obj.view.get("extra",{}))
        opt.validate()
        if opt.method!="none" and obj.view["normalized"]:
            raise ValueError("歸一化設定重複")
        if not isinstance(opt.grid,bool) or not isinstance(opt.shifts,(list,tuple)):
            raise ValueError("格線設定錯誤")

    def restore_extra(self,view):
        self.display=Display(**view.get("extra",{}))

    def processing(self):
        ids=self.targets()
        if not ids:
            raise ValueError("請勾選要處理的樣品")
        initial=self.results[ids[0]].recipe
        d,box=self.form("背景與平滑")
        label(box,f"將下列設定套用至 {len(ids)} 筆  ·  初值來自樣品 {ids[0]+1}")
        form=QFormLayout()
        box.addLayout(form)
        method=combo({"none":"不扣背景","asls":"AsLS","airpls":"AirPLS"},
                     initial.method if initial.enabled else "none")
        smooth=combo(SMOOTH,initial.smoothing)
        window=QSpinBox()
        window.setRange(3,9999)
        window.setSingleStep(2)
        window.setValue(initial.window)
        form.addRow("背景",method)
        form.addRow("平滑",smooth)
        form.addRow("SG 窗口（奇數點）",window)
        window.setEnabled("savgol" in smooth.currentData())
        smooth.currentIndexChanged.connect(lambda *_:window.setEnabled("savgol" in smooth.currentData()))
        label(box,"移動平均使用核心預設比例 1%。各曲線保留自己的 λ、p 與負值設定。","soft").setWordWrap(True)
        self.confirm(d,box,"套用")
        if d.exec():
            if window.isEnabled() and window.value()%2==0:
                raise ValueError("SG 窗口請使用奇數")
            self.change(enabled=method.currentData()!="none",
                        method="airpls" if method.currentData()=="airpls" else "asls",
                        smoothing=smooth.currentData(),window=window.value())

    def quick_normalize(self,on):
        self.display=replace(self.display,method="none")
        self.request(replace(self.draft,normalized=on))
        self.changed()

    def overlay(self):
        if not self.visible_ids():
            raise ValueError("請先勾選光譜")
        i=self.focus()
        o=self.display
        d,box=self.form("疊圖設定")
        from .picking import Chart
        if self.raw.isChecked() or self.inspect.isChecked():
            raise ValueError("請先返回處理圖再調整疊圖")
        chart=Chart(self,box,publication=hasattr(self,"publication_snapshot"))
        d.resize(800,680)
        tools=row(box)
        form=QFormLayout()
        box.addLayout(form)
        method=combo(METHODS,"maximum" if self.current.normalized else o.method)
        form.addRow("強度",method)
        a,b=self.view.viewRange()[0] if "range" not in o.method else (o.low,o.high)
        edits=[]
        sliders=[]
        def add_slider(name,field):
            strip=QHBoxLayout()
            slider=QSlider(Qt.Horizontal)
            sliders.append(slider)
            slider.setRange(-1000,1000)
            if len(sliders)==3:
                slider.setRange(5,50)
            field.setMaximumWidth(145)
            strip.addWidget(slider,1)
            strip.addWidget(field)
            form.addRow(name,strip)
        for name,value in zip(["區間下限","區間上限","每條 Y 間距",f"樣品 {i+1} 的 X 平移" if i>=0 else "請選可見樣品以平移","線寬（0.5–5）"],
                              [a,b,o.offset,o.shift(i) if i>=0 else 0,o.width]):
            edit=QLineEdit(f"{value:.12g}")
            if len(edits)==0:
                pair=row(box)
                label(pair,"歸一化區間")
                pair.addWidget(edit)
            elif len(edits)==1:
                label(pair,"–")
                pair.addWidget(edit)
            else:
                add_slider(name,edit)
            edits.append(edit)
        edits[3].setEnabled(i>=0)
        sliders[1].setEnabled(i>=0)
        steps=[1.,max(.000001,(chart.limits[1]-chart.limits[0])/2000),.1]
        def scale(index,value):
            edits[index+2].setText(f"{steps[index]*value:.9g}")
        for index,slider in enumerate(sliders):
            slider.valueChanged.connect(lambda value,k=index:scale(k,value))
        grid=QCheckBox("顯示格線")
        grid.setChecked(o.grid)
        box.addWidget(grid)
        label(box,"區間依平移後的 X 計算。Y 間距只影響顯示，尋峰使用未平移的處理值。","soft").setWordWrap(True)
        notice=label(box,"","soft")
        def options():
            low,high,offset,shift,width=[float(e.text()) for e in edits]
            shifts=[o.shift(j) for j in range(len(self.records))]
            if i>=0:
                shifts[i]=shift
            return Display(method.currentData(),low,high,offset,tuple(shifts),width,grid.isChecked())
        def preview(*_):
            try:
                config=options()
                rows=config.prepare(self.records,self.results,self.visible_ids())
            except ValueError as exc:
                notice.setText("預覽未更新，請檢查數值  "+str(exc)[:70])
                return
            steps[0]=max(1e-12,max(np.ptp(y) for _,y,_,_ in rows.values())/500)
            for k,slider in enumerate(sliders):
                slider.blockSignals(True)
                try:
                    slider.setValue(round(float(np.clip(float(edits[k+2].text())/steps[k],slider.minimum(),slider.maximum()))))
                finally:
                    slider.blockSignals(False)
            for j,(x,y,_,_) in rows.items():
                chart.curves[j].setData(x,y,pen=pg.mkPen(self.colors[j],width=config.width))
            chart.plot.showGrid(x=config.grid,y=config.grid,alpha=.13)
            unit="Counts" if config.method=="none" else "Relative"
            chart.plot.setLabel("left",unit+(" + ΔY" if config.offset else ""),color="#304962")
            chart.fit_y()
            notice.setText("預覽中  ·  按套用才會更新主圖")
        def spacing():
            config=replace(options(),offset=0)
            rows=config.prepare(self.records,self.results,self.visible_ids())
            edits[2].setText(f"{max(np.ptp(y) for _,y,_,_ in rows.values())*.65:.7g}")
        def interval(values):
            edits[0].setText(str(values[0]))
            edits[1].setText(str(values[1]))
            if "range" not in method.currentData():
                method.setCurrentIndex(method.findData("range_maximum"))
        def align():
            if i<0:
                return
            original=float(edits[3].text())
            def first(v):
                def second(to):
                    edits[3].setText(f"{original+to[0]-v[0]:.9g}")
                    chart.picker.stop()
                chart.arm(second,"point","點對齊位置")
            chart.arm(first,"point","點目前曲線的峰")
        chart.range_button(interval,"選歸一化區間")
        chart.picker.stop()
        button(chart.tools,"兩點對齊",lambda:self.guard(align)).setEnabled(i>=0)
        button(tools,"重疊",lambda:edits[2].setText("0"))
        button(tools,"自動瀑布",lambda:self.guard(spacing))
        button(tools,"取消平移",lambda:edits[3].setText("0")).setEnabled(i>=0)
        for edit in edits:
            edit.textChanged.connect(preview)
        method.currentIndexChanged.connect(preview)
        grid.toggled.connect(preview)
        preview()
        self.confirm(d,box,"套用疊圖")
        while d.exec():
            try:
                self.apply_display(options())
                break
            except ValueError as exc:
                notice.setText("請調整數值  "+str(exc)[:70])

    def apply_display(self,options):
        options.prepare(self.records,self.results,self.visible_ids())
        self.exit_compare()
        self.display=options
        if self.current.normalized:
            self.current=self.draft=replace(self.current,normalized=False)
        self.render()
        self.changed()

    def render(self,fit_y=True):
        super().render(fit_y=False)
        self.method_label()
        self.prepared={}
        o=self.display
        self.plot.showGrid(x=o.grid,y=o.grid,alpha=.13)
        checking=self.inspect.isChecked()
        normal=not checking and not self.raw.isChecked()
        ids=self.visible_ids()
        if normal and self.current.normalized and o.method!="none":
            o=self.display=replace(o,method="none")
        if normal and ids and (o.offset or any(o.shifts) or o.method!="none"):
            try:
                method="maximum" if self.current.normalized else o.method
                self.prepared=replace(o,method=method).prepare(self.records,self.results,ids)
            except ValueError as exc:
                self.status.setText(f"歸一化無效，已停用歸一化  ·  {exc}")
                self.display=replace(o,method="none") if o.method!="none" else Display()
                return self.render(fit_y)
            for i,(x,y,_,_) in self.prepared.items():
                self.records[i][1].setData(x,y)
            unit="Relative intensity" if method!="none" else "Intensity (counts)"
            self.plot.setLabel("left",unit+(" + offset" if o.offset else ""))
            self.info.setText(f"{METHODS[method]}  ·  {len(ids)} 條"+(f"\nY 間距 {o.offset:g}" if o.offset else ""))
        self.normalize.setChecked(self.current.normalized or o.method!="none")
        note="每條曲線使用全範圍最大值，縮放不改變分母。"
        if "range" in o.method:
            note=f"固定區間 {o.low:g}–{o.high:g} cm⁻¹，以顯示 X 計算。"
            if o.method.endswith("_global"):
                note+="再以可見曲線全圖最大值壓縮。"
        elif o.method=="global_maximum":
            note="所有可見曲線共用一個全圖最大值。"
        self.normalization_note.setText(note)
        self.normalize.setText("各自最大值歸一化" if o.method=="none" else METHODS[o.method]+"（取消以重設）")
        for i in ids:
            width=self.widths.get(self.samples.item(i).uid,o.width) if hasattr(self,"widths") else o.width
            curve=self.records[i][1]
            style=getattr(self,"paper",{}).get("lines",{}).get(getattr(self.samples.item(i),"uid",""),{})
            pen=pg.mkPen(self.colors[i],width=width)
            if style:
                pen.setStyle({"--":Qt.DashLine,":":Qt.DotLine,"-.":Qt.DashDotLine,"None":Qt.NoPen}.get(style.get("line"),Qt.SolidLine))
                marker=style.get("marker","")
                curve.setSymbol(marker or None)
                if marker:
                    curve.setSymbolSize(style.get("ms",3)*1.3)
                    curve.setSymbolBrush(self.colors[i])
                    curve.setSymbolPen(self.colors[i])
                curve.setOpacity(style.get("alpha",1))
                curve.setZValue(style.get("layer",2))
            curve.setPen(pen)
        active=[self.focus()] if checking else ids
        if active and (fit_y or (o.offset and normal)):
            self.fit_vertical(active,checking)

    def point_text(self,i,j):
        if i in self.prepared:
            unit="相對強度" if self.current.normalized or self.display.method!="none" else "counts"
            return f"{self.prepared[i][1][j]:.5g} {unit}（畫面值）"
        return super().point_text(i,j)

    def snapshot(self):
        s=super().snapshot()
        rows=[]
        for t in s.traces:
            if t.number-1 in self.prepared:
                x,y,divisor,offset=self.prepared[t.number-1]
                t=replace(t,x=x,shown=y,raw_x=t.x,details=dict(t.details,divisor=divisor,offset=offset))
            rows.append(t)
        unit="relative" if self.prepared and self.display.method!="none" else s.unit
        return replace(s,traces=tuple(rows),unit=unit,context=dict(s.context,display=asdict(self.display)))

    def peaks(self):
        i=self.focus()
        if i<0:
            raise ValueError("請先選取可見樣品")
        d,box=self.form("目前樣品尋峰")
        low,high=self.view.viewRange()[0]
        shift=self.display.shift(i) if i in self.prepared else 0
        from .picking import Chart
        limits=[low-shift,high-shift]
        chart=Chart(self,box,source=True)
        detail=label(box,"")
        def interval(values):
            limits[:]=values
            detail.setText(f"原始 X  {limits[0]:.7g} – {limits[1]:.7g} cm⁻¹  ·  處理後 counts")
        interval(limits)
        chart.range_button(interval)
        cfg=PeakConfig()
        prominence=self.number(box,"突出度比例",0,1,6,.001)
        prominence.setValue(cfg.prominence_fraction)
        distance=self.number(box,"最小距離 cm⁻¹",0,1e5,2,1)
        distance.setValue(cfg.minimum_distance_cm)
        self.confirm(d,box,"尋峰")
        if not d.exec():
            return
        x,_=self.results[i].xy(self.records[i][0])
        mask=(x>=limits[0])&(x<=limits[1])
        if mask.sum()<3:
            raise ValueError("請選擇至少三點")
        frame=detect_peaks(x[mask],self.results[i].intensity[mask],replace(cfg,
            prominence_fraction=prominence.value(),minimum_distance_cm=distance.value()))
        if frame.empty:
            self.status.setText("目前區間沒有符合條件的峰")
            return
        frame.columns=["X_cm-1","processed_counts","prominence"]
        d,box=self.form(f"峰表  ·  樣品 {i+1}")
        text=QPlainTextEdit(frame.to_string(index=False))
        text.setReadOnly(True)
        box.addWidget(text)
        self.confirm(d,box,"匯出峰表…")
        if d.exec():
            self.write_table(frame,"peaks")

    def write_table(self,frame,stem):
        name,_=QFileDialog.getSaveFileName(self,"另存表格",stem+"-"+stamp()+".csv","CSV (*.csv)")
        if name:
            frame.to_csv(Path(name).with_suffix(".csv"),index=False,encoding="utf-8-sig",mode="x")
            self.status.setText("表格已匯出")

    def export_origin(self):
        crop=QCheckBox("只匯出目前 X 範圍")
        shot=self.publication_snapshot() if hasattr(self,"publication_snapshot") else self.snapshot()
        d,box=self.form("Origin 表格")
        from .picking import Chart
        chart=Chart(self,box,publication=hasattr(self,"publication_snapshot"))
        chart.export_range(crop)
        crop.setText("只匯出預覽 X 範圍")
        label(box,f"畫面值  ·  {len(shot.traces)} 條  ·  {shot.unit}")
        box.addWidget(crop)
        self.confirm(d,box,"另存…")
        if d.exec():
            self.write_table(origin(replace(shot,bounds=chart.frame.commit()),crop.isChecked()),"Origin-"+shot.unit)

    def batch_dialog(self,include_original=False):
        from .picking import Chart
        if self.inspect.isChecked():
            raise ValueError("請先返回比較")
        d,box=self.form("逐條匯出預覽")
        d.resize(760,530)
        chart=Chart(self,box,publication=hasattr(self,"publication_snapshot"))
        crop=QCheckBox("CSV 只輸出預覽 X 範圍")
        chart.export_range(crop)
        box.addWidget(crop)
        label(box,"每條曲線沿用上圖的座標範圍及平移，各自建立輸出資料夾。")
        self.confirm(d,box,"選擇資料夾並匯出")
        if d.exec():
            self.batch(include_original,chart.frame.commit(),crop.isChecked())

    def batch(self,include_original=False,bounds=None,crop=False):
        shot=self.publication_snapshot() if hasattr(self,"publication_snapshot") else self.snapshot()
        if bounds is not None:
            shot=replace(shot,bounds=bounds)
        previous=self.view.viewRange()
        old_restoring=self.restoring
        if shot.mode=="baseline":
            raise ValueError("請先返回比較")
        lines=getattr(getattr(self,"catalog",None),"lines",[])
        if lines and (include_original or self.catalog.count_plot.isVisible()):
            raise ValueError("逐條輸出對照曲線請先關閉原圖對照，並將曲線顯示於同一圖。")
        parent=QFileDialog.getExistingDirectory(self,"逐條輸出可見樣品，沿用目前座標範圍")
        if not parent:
            return
        dest=Path(parent)/("batch-"+stamp())
        try:
            if bounds is not None:
                self.restoring=True
                self.view.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
            with TemporaryDirectory(dir=parent) as td:
                stage=Path(td)/"output"
                stage.mkdir()
                for t in shot.traces:
                    for i,(_,curve) in enumerate(self.records):
                        curve.setVisible(i==t.number-1)
                    for _,line in lines:
                        line.setVisible(line.source_stage==(t.details.get("root",0)-1,t.details.get("stage")))
                    single=replace(shot,traces=(t,))
                    image=plot_image(self.plot,single)
                    pair=self.comparison_images(single,image) if include_original else None
                    single.save(stage,image,cropped=crop,pair=pair).rename(stage/f"S{t.number:03d}")
                stage.rename(dest)
            self.status.setText("已輸出  ·  "+dest.name)
        finally:
            for _,line in lines:
                line.setVisible(True)
            for i,(_,curve) in enumerate(self.records):
                curve.setVisible(self.samples.item(i).checkState()==Qt.Checked)
            if bounds is not None:
                self.view.setRange(xRange=previous[0],yRange=previous[1],padding=0)
                self.restoring=old_restoring

    def template_save(self):
        i=self.focus()
        if i<0:
            raise ValueError("請先選取可見樣品")
        name,_=QFileDialog.getSaveFileName(self,"儲存目前樣品的處理設定","recipe-"+stamp()+".json","JSON (*.json)")
        if name:
            with Path(name).with_suffix(".json").open("x",encoding="utf8") as f:
                json.dump(asdict(self.results[i].recipe),f,indent=2)

    def template_load(self):
        if not self.targets():
            raise ValueError("請先勾選樣品")
        name,_=QFileDialog.getOpenFileName(self,"套用處理模板","","JSON (*.json)")
        if name:
            values=json.loads(Path(name).read_text(encoding="utf8"))
            recipe=Recipe(**values)
            recipe.config().validate_or_raise()
            self.change(**{k:v for k,v in asdict(recipe).items() if k in values})
