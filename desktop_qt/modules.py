"""Collapsible sections for the main desktop viewer."""
from dataclasses import replace

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (QComboBox, QFrame, QLineEdit, QPushButton,
    QSpinBox, QVBoxLayout, QWidget, QSizePolicy)

from application.display import Display
from .spectra import SMOOTH, combo
from .window import button, label, row


NORMALIZATIONS = {
    "none": "不歸一化",
    "maximum": "各自最大值",
    "range_maximum": "各自區間最大值",
    "global_maximum": "整批共用最大值",
    "range_maximum_global": "各自區間最大值再全圖壓縮",
}


class SideModules(QWidget):
    def __init__(self, viewer):
        super().__init__()
        self.viewer = w = viewer
        # Reuse the existing bound controls and their undo / preview handlers.
        previous = w.panel.takeWidget()
        previous.setParent(w)
        previous.hide()
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(10,10,10,8)
        self.layout_box.setSpacing(7)
        self.setStyleSheet("""
          QFrame#group {background:#ffffff; border:1px solid #d6e1ed; border-radius:6px}
          QFrame#group QLabel,QFrame#group QCheckBox {background:#ffffff}
          QPushButton#fold {text-align:left;padding:7px 9px;color:#203e5c;background:white}
          QPushButton#fold:checked {background:#e0efff;color:#0e518a;border:1px solid #b5d5f3}
          QPushButton#fold:hover {border-color:#578fc2}
          QComboBox {padding-left:4px;min-height:27px;border:1px solid #cbd6e2;border-radius:4px}
          QLabel#problem {color:#ad3b16;background:white}
        """)
        self.groups = {}
        self.sections=[]
        self.layout_box.addWidget(w.scope)
        self.layout_box.addWidget(w.target_text)

        cut = self.section("資料切割",True)
        label(cut,"保留原始 X 區間（cm⁻¹）","soft")
        bounds = row(cut)
        self.cut_low,self.cut_high = QLineEdit(),QLineEdit()
        for field,name in ((self.cut_low,"下限"),(self.cut_high,"上限")):
            field.setAccessibleName("切割"+name)
            field.setMinimumWidth(0)
            field.returnPressed.connect(self.apply_cut)
            field.textEdited.connect(self.preview_cut)
            bounds.addWidget(field)
            if field is self.cut_low:
                label(bounds,"–")
        picks=row(cut)
        button(picks,"點下限",lambda:w.pick("cut_low"))
        button(picks,"選兩端",lambda:w.pick("cut"),"primary")
        button(picks,"點上限",lambda:w.pick("cut_high"))
        self.cut_hint = label(cut,"","soft")
        self.cut_hint.setWordWrap(True)
        actions = row(cut)
        self.cut_reset = button(actions,"還原全段",self.restore_cut)
        self.cut_apply = button(actions,"套用切割",self.apply_cut,"primary")
        self.cut_key = None

        base = self.section("背景扣除",True)
        self.base = combo({"none":"不扣背景","asls":"AsLS","airpls":"airPLS"}, "none")
        self.base.setPlaceholderText("混合設定")
        self.base.activated.connect(self.background)
        base.addWidget(self.base)
        self.params = QFrame()
        self.params.setObjectName("inputs")
        params = QVBoxLayout(self.params)
        params.setContentsMargins(0,0,0,0)
        # Reserve room for the current value, not the longest possible lambda.
        for field in (w.lam,w.prob):
            field.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
            field.setMinimumWidth(120)
        label(params,"平滑強度 λ","soft")
        params.addWidget(w.lam)
        self.p_label = label(params,"不對稱係數 p","soft")
        params.addWidget(w.prob)
        params.addWidget(w.clip)
        reset=row(params)
        reset.addWidget(w.defaults)
        button(reset,"專案預設",lambda:w.change(lam=w.preferences["lam"],p=w.preferences["p"],
                                               clip=bool(w.preferences["clip"]))).setToolTip("套用設定中「新樣品」的基線參數")
        base.addWidget(self.params)

        norm = self.section("歸一化",True)
        self.method = combo(NORMALIZATIONS,"none")
        self.method.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.method.setMinimumContentsLength(8)
        self.method.activated.connect(self.choose)
        norm.addWidget(self.method)
        self.interval = QFrame()
        self.interval.setObjectName("inputs")
        fields = QVBoxLayout(self.interval)
        fields.setContentsMargins(0,0,0,0)
        fields.setSpacing(6)
        label(fields,"顯示 X 區間（含平移，cm⁻¹）","soft")
        limits = row(fields)
        self.low,self.high = QLineEdit(),QLineEdit()
        for field,name in ((self.low,"下限"),(self.high,"上限")):
            field.setPlaceholderText(name)
            field.setAccessibleName("歸一化區間"+name)
            field.setMinimumWidth(0)
            field.returnPressed.connect(self.apply_interval)
            field.textEdited.connect(self.modified)
            limits.addWidget(field)
            if field is self.low:
                label(limits,"–")
        presets = row(fields)
        button(fields,"從圖上選區間",lambda:w.pick("norm"))
        button(presets,"目前視野",self.use_view)
        self.apply_button = button(fields,"套用區間",self.apply_interval,"primary")
        norm.addWidget(self.interval)
        self.problem = label(norm,"","problem")
        self.problem.setWordWrap(True)
        self.problem.hide()
        norm.addWidget(w.normalization_note)
        from PySide6.QtWidgets import QCheckBox
        self.anchors=QCheckBox("顯示歸一化基準點（菱形）")
        self.anchors.toggled.connect(self.refresh_guides)
        norm.addWidget(self.anchors)
        self.editing = False
        self.last_session = None

        smooth = self.section("平滑")
        self.smoothing = combo(dict(SMOOTH,percentile_savgol="去尖峰 + SG"),"none")
        self.smoothing.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.smoothing.setMinimumContentsLength(8)
        self.smoothing.setToolTip("SG 為 Savitzky–Golay 平滑，去尖峰使用百分位濾波。")
        self.smoothing.setPlaceholderText("混合設定")
        self.smoothing.activated.connect(self.smooth)
        smooth.addWidget(self.smoothing)
        self.sg_label = label(smooth,"SG 窗口（奇數點）","soft")
        self.sg = QSpinBox()
        self.sg.setRange(3,9999)
        self.sg.setSingleStep(2)
        self.sg.setKeyboardTracking(False)
        self.sg_touched = False
        self.sg.lineEdit().textEdited.connect(self.sg_input)
        self.sg.valueChanged.connect(self.sg_input)
        self.sg.editingFinished.connect(self.window_changed)
        smooth.addWidget(self.sg)

        from .tuning import Tune
        self.tune=Tune(self,params,smooth)
        compare = self.section("疊圖與樣式")
        button(compare,"疊圖預覽與調整…",lambda:w.guard(w.overlay),"primary")
        button(compare,"重設疊圖",self.reset_display)
        analysis = self.section("尋峰與標點")
        button(analysis,"主圖標點",w.editor.toggle.click)
        button(analysis,"自動尋峰與標點…",lambda:w.guard(w.peaks))
        self.layout_box.addStretch()
        self.layout_box.addWidget(w.abort)
        self.layout_box.addWidget(w.info)

    def section(self,title,opened=False):
        header = QPushButton()
        header.setObjectName("fold")
        header.setCheckable(True)
        header.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        body = QFrame()
        body.setObjectName("group")
        contents = QVBoxLayout(body)
        contents.setContentsMargins(9,8,9,9)
        contents.setSpacing(6)
        def fold(active):
            header.setText(("▾   " if active else "▸   ")+title)
            body.setVisible(active)
            if hasattr(self,"tune"):
                self.tune.show_current()
                self.refresh_guides()
            if hasattr(self,"cut_key") and header is self.groups.get("資料切割"):
                self.sync_cut([self.viewer.draft.recipes[i] for i in self.viewer.targets()])
        header.toggled.connect(fold)
        header.setChecked(opened)
        fold(opened)
        self.layout_box.addWidget(header)
        self.layout_box.addWidget(body)
        self.groups[title] = header
        self.sections.extend((header,body))
        return contents

    def cut_values(self):
        limits={}
        for field,key in ((self.cut_low,"x_min"),(self.cut_high,"x_max")):
            value=field.text().strip()
            if value:
                try:
                    limits[key]=float(value)
                except ValueError:
                    raise ValueError("請輸入數值，或留白保留到端點") from None
            elif field.placeholderText()!="混合":
                limits[key]=None
        return limits

    def preview_cut(self,*_):
        w=self.viewer
        ids=w.targets()
        self.cut_apply.setEnabled(False)
        self.guide("cut")
        if not ids:
            self.cut_hint.setText("請選取樣品")
            return
        try:
            limits=self.cut_values()
            removed=0
            changed=False
            for i in ids:
                x=w.records[i][0].x_raw
                recipe=replace(w.draft.recipes[i],**limits)
                changed |= recipe!=w.draft.recipes[i]
                if "savgol" in recipe.smoothing and len(x[recipe.retained(x)])<recipe.window:
                    raise ValueError(f"樣品 {i+1} 切割後不足 SG 視窗 {recipe.window} 點")
                try:
                    keep=recipe.retained(x)
                except ValueError as exc:
                    raise ValueError(f"樣品 {i+1}：{exc}") from None
                removed+=len(x)-len(x[keep])
            if changed and not any(v is not None for v in limits.values()):
                self.cut_hint.setText("要取消切割，請按「還原全段」")
                return
            if changed and w.display.method.startswith("range_"):
                for i in ids:
                    x=w.records[i][0].x_raw
                    retained=x[replace(w.draft.recipes[i],**limits).retained(x)]+w.display.shift(i)
                    if retained.searchsorted(w.display.low)>=retained.searchsorted(w.display.high,side="right"):
                        raise ValueError(f"樣品 {i+1} 切割後無歸一化區間資料，請先調整歸一化。")
            if not removed and not changed:
                message="只填下限可去掉開頭，上限留白保留到末端。"
            else:
                message=("待套用" if changed else "已套用")+f"  ·  {len(ids)} 條共排除 {removed:,} 點"
            self.cut_hint.setText(message)
            self.cut_apply.setEnabled(changed and not w.pending and not w.job)
            if changed and self.groups["資料切割"].isChecked():
                bands=set()
                for i in ids:
                    x=w.records[i][0].x_raw
                    r=replace(w.draft.recipes[i],**limits)
                    dx=w.display.shift(i) if i in w.prepared else 0
                    bands.add(((r.x_min if r.x_min is not None else x[0])+dx,
                               (r.x_max if r.x_max is not None else x[-1])+dx))
                self.guide("cut",bands)
        except ValueError as exc:
            self.cut_hint.setText(str(exc))

    def apply_cut(self):
        self.preview_cut()
        if self.cut_apply.isEnabled():
            self.viewer.change(**self.cut_values())

    def restore_cut(self):
        self.cut_key=None
        self.viewer.change(x_min=None,x_max=None)

    def sync_cut(self,recipes):
        w=self.viewer
        enabled=bool(recipes) and not w.pending and not w.job
        self.cut_reset.setEnabled(enabled and any(r.cropped for r in recipes))
        key=(w.session,tuple(w.targets()),tuple((r.x_min,r.x_max) for r in recipes))
        for field,attr,name in ((self.cut_low,"x_min","下限"),(self.cut_high,"x_max","上限")):
            field.setEnabled(enabled)
            if key!=self.cut_key:
                values={getattr(r,attr) for r in recipes}
                field.setPlaceholderText("混合" if len(values)>1 else name)
                value=next(iter(values)) if len(values)==1 else None
                field.setText("" if value is None else str(value))
        self.cut_key=key
        cut=sum(r.cropped for r in recipes)
        suffix=f"  ·  已切 {cut}/{len(recipes)}" if cut else ""
        self.groups["資料切割"].setText(("▾   " if self.groups["資料切割"].isChecked() else "▸   ")+
                                     "資料切割"+suffix)
        self.preview_cut()

    def background(self):
        mode = self.base.currentData()
        self.viewer.change(enabled=mode!="none",method="airpls" if mode=="airpls" else "asls")

    def smooth(self):
        w=self.viewer
        if "savgol" in self.smoothing.currentData():
            for i in w.targets():
                x=w.records[i][0].x_raw
                r=w.draft.recipes[i]
                if r.window>len(x[r.retained(x)]):
                    w.status.setText(f"樣品 {i+1} 點數不足，請先調整切割或視窗")
                    self.sync()
                    return
        w.change(smoothing=self.smoothing.currentData())

    def sg_input(self,*_):
        self.sg_touched=True

    def window_changed(self):
        if not self.sg_touched:
            return
        self.sg_touched=False
        n = self.sg.value()
        if n%2==0:
            self.viewer.status.setText("SG 窗口請使用奇數點，已保留原設定")
            self.sync()
        elif not self.valid_window(n):
            self.sync()
        elif any(self.viewer.draft.recipes[i].window!=n for i in self.viewer.targets()):
            self.viewer.change(window=n)

    def window_limit(self):
        w=self.viewer
        return min(((len(x[r.retained(x)]),i) for i in w.targets()
                    for x,r in [(w.records[i][0].x_raw,w.draft.recipes[i])]),default=(9999,-1))

    def valid_window(self,n):
        length,i=self.window_limit()
        if n>length:
            self.viewer.status.setText(f"樣品 {i+1} 只有 {length} 點，無法套用 {n} 點 SG")
            return False
        return True

    def guide(self,key,bands=(),dots=()):
        import pyqtgraph as pg
        from PySide6.QtCore import Qt
        plot=self.viewer.plot
        if not hasattr(self,"guides"):self.guides={}
        for item in self.guides.get(key,[]):plot.removeItem(item)
        items=self.guides[key]=[]
        for bounds in bands:
            color=(26,132,100) if key=="norm" else (30,112,215)
            band=pg.LinearRegionItem(bounds,movable=False,brush=(*color,23),pen=color)
            band.setZValue(-10)
            for item in [band,*band.lines]:item.setAcceptedMouseButtons(Qt.NoButton)
            items.append(band)
        if dots:
            marker=pg.ScatterPlotItem(*zip(*dots),symbol="d",size=13,pen="w",brush="#008070")
            marker.setAcceptedMouseButtons(Qt.NoButton)
            items.append(marker)
        for item in items:plot.addItem(item,ignoreBounds=True)

    def refresh_guides(self,*_):
        if not hasattr(self,"anchors"):return
        import numpy as np
        w=self.viewer
        opt=w.display
        if w.current.normalized:opt=replace(opt,method="maximum")
        self.anchors.setEnabled(opt.method!="none" and not self.editing)
        bands=[]
        dots=[]
        if self.groups["歸一化"].isChecked():
            if self.editing and (self.method.currentData() or "").startswith("range_"):
                try:
                    a,b=float(self.low.text()),float(self.high.text())
                    if np.isfinite([a,b]).all() and a<b:bands.append((a,b))
                except ValueError:pass
            elif self.anchors.isEnabled() and self.anchors.isChecked() and not (w.raw.isChecked() or w.inspect.isChecked()):
                if opt.method.startswith("range_"):bands.append((opt.low,opt.high))
                for x,y,_,offset in w.prepared.values():
                    a,b=(x.searchsorted(opt.low),x.searchsorted(opt.high,"right")) if bands else (0,len(x))
                    if b<=a:continue
                    j=a+np.argmax(y[a:b])
                    if opt.method!="global_maximum" or abs(y[j]-offset-1)<1e-10:
                        dots.append((x[j],y[j]))
        self.guide("norm",bands,dots)

    def modified(self):
        self.editing = True
        self.refresh_guides()
        self.viewer.normalization_note.hide()
        self.problem.setText("尚未套用，圖表仍使用原設定")
        self.problem.show()

    def fill(self,limits):
        for field,value in zip((self.low,self.high),limits):
            field.setText(str(value))
        self.modified()

    def use_view(self):
        self.fill(self.viewer.view.viewRange()[0])

    def choose(self):
        if self.method.currentData().startswith("range_"):
            self.interval.show()
            if not self.low.text() or not self.high.text():
                self.use_view()
            self.modified()
        else:
            self.apply_interval()

    def reset_display(self):
        self.editing=False
        self.problem.hide()
        self.viewer.guard(lambda:self.viewer.apply_display(Display()))

    def apply_interval(self):
        method = self.method.currentData()
        w = self.viewer
        if not self.method.isEnabled():
            return
        try:
            opt = replace(w.display,method=method)
            if method.startswith("range_"):
                try:
                    low,high = float(self.low.text()),float(self.high.text())
                except ValueError:
                    raise ValueError("請輸入區間下限和上限") from None
                opt = replace(opt,low=low,high=high)
            w.apply_display(opt)
        except ValueError as exc:
            if not method.startswith("range_"):
                self.editing=False
                self.sync()
            self.problem.setText("未套用  ·  "+str(exc))
            self.problem.show()
            return
        self.editing=False
        self.problem.hide()
        self.sync()
        w.status.setText("已套用  ·  "+NORMALIZATIONS[method])

    def sync(self):
        w = self.viewer
        if self.last_session!=w.session:
            self.last_session=w.session
            self.editing=False
            self.low.clear()
            self.high.clear()
            self.problem.hide()
        recipes=[w.draft.recipes[i] for i in w.targets()]
        self.sync_cut(recipes)
        bases={r.method if r.enabled else "none" for r in recipes}
        smooth={r.smoothing for r in recipes}
        for field,values in ((self.base,bases),(self.smoothing,smooth)):
            field.setEnabled(w.correct.isEnabled())
            field.setCurrentIndex(field.findData(next(iter(values))) if len(values)==1 else -1 if values else 0)
        self.params.setVisible(any(r.enabled for r in recipes))
        for widget in (self.p_label,w.prob):
            widget.setVisible("asls" in bases)
        sg=any("savgol" in r.smoothing for r in recipes)
        self.sg.setVisible(sg)
        self.sg.setEnabled(w.correct.isEnabled())
        if sg:
            length,i=self.window_limit()
            self.sg_label.setText(f"SG 視窗 · 上限 {min(9999,length-(length%2==0))} 點（樣品 {i+1}）")
        self.sg_label.setVisible(sg)
        if recipes:
            self.sg_touched=False
            with QSignalBlocker(self.sg):
                self.sg.setValue(recipes[0].window)
                self.sg.setSuffix(" (混合)" if len({r.window for r in recipes})>1 else "")
        self.tune.sync(recipes,sg)
        ready=bool(w.visible_ids()) and not w.pending and not w.job and not w.writing
        self.method.setEnabled(ready)
        self.interval.setEnabled(ready)
        if not self.editing:
            mode="maximum" if w.current.normalized else w.display.method
            self.method.setCurrentIndex(self.method.findData(mode))
            self.interval.setVisible(mode.startswith("range_"))
            if mode.startswith("range_"):
                self.low.setText(str(w.display.low))
                self.high.setText(str(w.display.high))
        self.refresh_guides()
        w.normalization_note.setVisible(self.method.currentData()!="none" and not self.editing)
