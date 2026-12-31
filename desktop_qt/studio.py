"""Graph editor. Range changes stay local until explicitly applied or forked."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from PySide6.QtCore import Qt,QTimer,QUrl,QSignalBlocker
from PySide6.QtGui import QDesktopServices,QColor,QImage,QPixmap
from PySide6.QtWidgets import (QApplication,QCheckBox,QColorDialog,QComboBox,QDialog,
    QDoubleSpinBox,QFileDialog,QFormLayout,QHBoxLayout,QInputDialog,QLabel,QLineEdit,
    QListWidget,QMessageBox,QScrollArea,QStackedWidget,QTabWidget,QVBoxLayout,QWidget)
import numpy as np
from .window import label,button,row
from .picking import Chart
from .publication import figure,render,saved_shot


from .canvas import Proof


class CoordinateCheck(QCheckBox):
    def hitButton(self,pos):
        return self.rect().contains(pos)


class Studio(QDialog):
    def __init__(self,w,editing=False):
        super().__init__(w)
        self.embedded=False
        self.keep_open=editing
        self.w=w
        self.setWindowTitle("製圖與匯出   ·   "+w.names[w.active])
        self.resize(1220,760)
        self.setStyleSheet("QTabBar::tab {padding:7px 8px;color:#22445c;background:#eaf0f7}"
            "QTabBar::tab:selected {background:white;color:#0564aa;border-bottom:2px solid #0672ba}"
            "QDoubleSpinBox,QLineEdit,QComboBox {padding:3px;min-height:22px;background:white;border:1px solid #cad8e7}"
            "QScrollArea {border:none;background:white}")
        main=QVBoxLayout(self)
        top=row(main)
        label(top,"光譜製圖","heading")
        self.pointer=QComboBox()
        self.pointer.addItems(["選取物件","框選放大","插入局部放大圖","框選建立區段圖","框選整理峰標","點曲線標峰","平移","移除峰標"])
        top.addWidget(self.pointer)
        self.pointer.activated.connect(self.arm_pointer)
        self.box_mode=button(top,"框選",self.preview)
        self.box_mode.hide()
        self.box_mode.setCheckable(True)
        self.box_mode.setToolTip("從峰標或插圖上開始框選，可放大、建區段圖或插入放大圖")
        button(top,"平移",lambda:self.arm_pointer(6))
        button(top,"移除峰標",lambda:self.arm_pointer(7)).setToolTip("從此工作圖的資料處理與所有面板刪除。僅隱藏請在峰標上按右鍵。")
        button(top,"標峰",lambda:self.arm_pointer(5))
        button(top,"＋ 標註",lambda:self.tabs.setCurrentIndex(3))
        if w.paper.get("last_bounds"):
            def previous():
                x,y=w.paper["last_bounds"]
                self.chart.plot.setRange(xRange=x,yRange=y,padding=0)
                self.preview()
            button(top,"上次匯出範圍",previous)
        top.addStretch()
        button(top,"建立區段圖繼續編輯",lambda:self.done(2))
        button(top,"匯出專案副本",lambda:self.done(3))
        self.stack=QStackedWidget()
        area=row(main)
        area.addWidget(self.stack,1)
        left=QWidget()
        self.stack.addWidget(left)
        col=QVBoxLayout(left)
        self.chart=Chart(w,col,publication=True)
        self.crop=QCheckBox("CSV 只輸出預覽 X 範圍")
        self.crop.setChecked(w.options[2])
        self.chart.export_range(self.crop)
        self.chart.hint.setText("直接輸入數字按 Enter，或在圖上點兩端、拖曳。X 單位 cm⁻¹")
        self.chart.plot.showGrid(x=w.display.grid,y=w.display.grid,alpha=.13)
        self.shot=self.chart.shot
        self.series_index=next((j for j,t in enumerate(self.shot.traces) if t.number-1==w.focus()),0)
        self.ids=list(self.shot.context.get("ids") or [item.uid for item in w.samples.rows])
        n=w.catalog.currentItem() if hasattr(w,"catalog") else None
        if n and n.stage and not n.latest:
            self.series_index=next((j for j,t in enumerate(self.shot.traces)
                if t.details.get("stage")==n.stage and t.details.get("root")==n.index+1),self.series_index)
        self.proof=Proof(self)
        from PySide6.QtWidgets import QSizePolicy
        self.proof.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        self.stack.addWidget(self.proof)
        self.tabs=QTabWidget()
        self.tabs.setFixedWidth(350)
        area.addWidget(self.tabs)
        self.opts={}
        self.lines=deepcopy(w.paper.get("lines",{}))
        self.legend_size=w.paper.get("legend_size")
        self.labels=deepcopy(w.paper.get("labels",{}))
        self.overrides=deepcopy(w.paper.get("overrides",{}))
        from application.marks import collect
        doc=w.capture()
        self.pages={page.view["chart"]:page for page in (doc,*doc.sheets)}
        self.peaks={key:collect(page) for key,page in self.pages.items()}
        self.hidden={key:page.view.get("marks_hidden",False) for key,page in self.pages.items()}
        self.origin=w.active
        self.active_panel=None
        self.extras=deepcopy(w.paper.get("extras",[]))
        self.child_id=w.paper.get("child_id","detail")
        self.main_objects=[]
        self.deferred=[]
        for obj in deepcopy(w.paper.get("objects",[])):
            if obj.get("kind")=="強度差":
                from application.panels import valid_source
                if not valid_source(obj,{self.ids[t.number-1]:t for t in self.shot.traces},{}):
                    self.deferred.append(obj)
                    continue
            if obj.get("kind")=="峰距" and obj.get("series"):
                trace=next((t for t in self.shot.traces if self.ids[t.number-1]==obj["series"]),None)
                if trace is None or obj.get("source_version") not in (None,self.trace_version(trace)):
                    self.deferred.append(obj)
                    continue
                self.snap_distance(obj)
            self.objects.append(obj)
        self.presets=deepcopy(w.paper_templates)
        self.pref=getattr(w,"preferences",{})
        self.frame=w.paper.get("mm",[self.pref.get("width",160),self.pref.get("height",100)])
        self.anchor=w.paper.get("loc","best")
        self.timer=QTimer(self,singleShot=True,interval=220)
        self.timer.timeout.connect(self.preview)
        self.loading=True
        self.form("輸出")
        self.folder=QLineEdit(str(w.directory))
        self.formbox.addRow("資料夾",self.folder)
        button(self.column,"選擇輸出位置…",self.browse)
        group=row(self.column)
        self.formats={}
        for fmt in ("PNG","PDF","SVG","TIFF"):
            c=QCheckBox(fmt)
            c.setChecked(fmt in getattr(w,"output_formats",["PNG"] if w.options[0] else []))
            group.addWidget(c)
            self.formats[fmt]=c
        self.data=QCheckBox("CSV 數據與處理值（第一張圖）")
        self.data.setChecked(w.options[1])
        self.column.addWidget(self.data)
        self.column.addWidget(self.crop)
        self.data.toggled.connect(self.crop.setEnabled)
        self.crop.setEnabled(self.data.isChecked())
        self.extra=QCheckBox("另存完整原圖與對照圖")
        self.extra.setChecked(w.keep_original)
        if any((t.details or {}).get("stage") for t in self.shot.traces):
            self.extra.setChecked(False)
            self.extra.setEnabled(False)
        if hasattr(w,"catalog") and w.catalog.count_plot.isVisible():
            label(self.column,"此處只輸出上圖。請在處理樹單獨顯示下圖結果再製圖。","soft").setWordWrap(True)
        self.column.addWidget(self.extra)
        self.formbox=QFormLayout()
        self.column.addLayout(self.formbox)
        self.num("width","寬 mm",self.frame[0],50,420,1)
        self.num("height","高 mm",self.frame[1],40,420,1)
        self.combo("dpi","DPI",["150","300","600","1200"],str(w.paper.get("dpi",[300,150,600,1200][self.pref.get("dpi",0)])))
        self.check("transparent","透明背景",False)
        self.check("marks","保留峰位標點",True)
        label(self.column,"匯出會建立新資料夾。CSV 和原圖對照以目前圖為準。","soft").setWordWrap(True)
        self.column.addStretch()
        self.form("曲線")
        self.series=QComboBox()
        self.series.setMinimumWidth(100)
        self.series.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.series.addItems([t.label() for t in self.shot.traces])
        self.formbox.addRow("編輯",self.series)
        self.alias=QLineEdit()
        self.formbox.addRow("圖例文字",self.alias)
        self.alias.setToolTip("僅變更本圖圖例，樣品名稱由資料樹管理")
        self.pen=QComboBox()
        self.pen.addItems(["實線","虛線","點線","點畫線","無線條"])
        self.formbox.addRow("線型",self.pen)
        self.symbol=QComboBox()
        self.symbol.addItems(["無符號","圓點","方形","三角","十字"])
        self.formbox.addRow("取樣點",self.symbol)
        self.stroke=self.spin(.5,5,2)
        self.marker_size=self.spin(1,20,1)
        self.opacity=self.spin(.05,1,2)
        self.layer=self.spin(1,10,0)
        for name,field in zip(("線寬 pt","符號大小","不透明度","圖層順序"),self.line_numbers()):
            self.formbox.addRow(name,field)
            field.valueChanged.connect(self.store_line)
        self.ink=button(self.column,"線條顏色",self.pick_color)
        button(self.column,"將此線型與粗細套用到全部曲線",self.brush)
        self.series.currentIndexChanged.connect(self.load_line)
        self.pen.currentIndexChanged.connect(self.store_line)
        self.symbol.currentIndexChanged.connect(self.store_line)
        self.alias.textEdited.connect(self.store_line)
        self.check("legend","顯示圖例",True)
        self.check("border","圖例框線",False)
        self.num("columns","圖例欄數",1,1,6,0)
        self.loc=QComboBox()
        self.loc.addItems(["自動","左上","右上","左下","右下","手動位置","上方置中","下方置中"])
        self.locations=["best","upper left","upper right","lower left","lower right",None,"upper center","lower center"]
        self.loc.setCurrentIndex(self.locations.index(self.anchor) if self.anchor in self.locations else 5)
        self.loc.currentIndexChanged.connect(self.queue)
        self.formbox.addRow("圖例位置",self.loc)
        label(self.column,"在成圖預覽拖動圖例可調整位置。圖例改名不影響資料名稱。","soft").setWordWrap(True)
        self.column.addStretch()
        self.form("座標")
        for key,name in (("title","圖標題"),("xlabel","X 標題"),("ylabel","Y 標題")):
            field=QLineEdit(w.paper.get(key,""))
            field.setPlaceholderText("自動")
            field.textEdited.connect(self.queue)
            self.opts[key]=field
            self.formbox.addRow(name,field)
        self.combo("font","字體",["Microsoft JhengHei","Arial","Times New Roman","DejaVu Sans"],"Microsoft JhengHei")
        self.num("size","字級 pt",10,6,28,1)
        self.num("xtick","X 主刻度",0,0,1e8,5)
        self.num("ytick","Y 主刻度",0,0,1e10,7)
        self.combo("direction","刻度方向",["in","out","inout"],"in")
        self.check("ylabels","顯示 Y 數字",True)
        self.check("frame","四邊框",True)
        self.check("grid","顯示格線",w.display.grid)
        label(self.column,"刻度間距 0 代表自動。編輯軸標題不會換算量測單位。","soft").setWordWrap(True)
        self.column.addStretch()
        self.form("標註")
        self.formbox_note=self.formbox
        self.direct=False
        shortcuts=row(self.column)
        self.kind=QComboBox()
        self.kind.addItems(["文字","箭頭","參考線","標示區間","峰距","強度差"])
        self.target_label=QLabel("主圖")
        self.target_label.setWordWrap(True)
        self.formbox.addRow("編輯位置",self.target_label)
        self.measure_series=QComboBox()
        self.measure_series.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.measure_series.addItems([t.label() for t in self.shot.traces])
        self.measure_series.setCurrentIndex(self.series_index)
        self.formbox.addRow("量測曲線",self.measure_series)
        self.series.currentIndexChanged.connect(lambda i:self.measure_series.setCurrentIndex(i) if self.active_panel is None else None)
        self.other=QComboBox()
        self.other.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.other.addItems([t.label() for t in self.shot.traces])
        self.other.setCurrentIndex(min(1,len(self.shot.traces)-1))
        self.sign=QComboBox()
        self.sign.addItems(["絕對值 |Y₂ − Y₁|","第二點 − 第一點","第一點 − 第二點"])
        self.same=QCheckBox("相同 X（點一次，第二條可內插）")
        self.formbox.addRow("第二條曲線",self.other)
        self.formbox.addRow("計算方式",self.sign)
        self.formbox.addRow(self.same)
        self.formbox.addRow("物件",self.kind)
        button(self.column,"量測強度差 ΔY",lambda:self.arm_note(5))
        for control in (self.other,self.sign,self.measure_series):
            control.activated.connect(self.change_delta)
        self.same.clicked.connect(self.change_delta)
        for i,title in enumerate(("文字","箭頭","直線","區間","峰距")):
            button(shortcuts,title,lambda _,j=i:self.arm_note(j))
        self.note_size=self.spin(5,54,1)
        self.note_size.setValue(w.paper.get("size",10))
        self.formbox.addRow("文字 pt",self.note_size)
        self.note=QLineEdit()
        self.note.editingFinished.connect(self.commit_text)
        self.formbox.addRow("內容",self.note)
        self.advanced=CoordinateCheck("精確座標")
        self.formbox.addRow(self.advanced)
        self.advanced.toggled.connect(lambda _:self.show_coords())
        self.thickness=self.spin(.2,12,1)
        self.thickness.setValue(1)
        self.angle=self.spin(-180,180,0)
        self.formbox.addRow("線寬 pt",self.thickness)
        self.formbox.addRow("旋轉 °",self.angle)
        self.coords=[]
        for key,v in zip(("X","Y","終點 X","終點 Y"),np.mean(self.shot.bounds,axis=1).tolist()*2):
            field=QLineEdit(str(v))
            self.formbox.addRow(key,field)
            self.coords.append(field)
        self.second=False
        self.kind.currentIndexChanged.connect(self.note_fields)
        self.measure=label(self.column,"在成圖預覽點選位置，或直接輸入座標。峰距會吸附至「曲線」選中的量測列。","soft")
        self.measure.setWordWrap(True)
        self.obj_color="#184e74"
        self.note_fields(0)
        group=row(self.column)
        self.color_button=button(group,"顏色",self.object_color)
        self.color_button.setStyleSheet("border-left:18px solid "+self.obj_color)
        button(group,"加入標註",self.add_object,"primary")
        self.objectlist=QListWidget()
        self.objectlist.itemDoubleClicked.connect(self.edit_object)
        self.objectlist.currentRowChanged.connect(self.select_note)
        self.column.addWidget(self.objectlist)
        self.refresh_objects()
        layer=row(self.column)
        button(layer,"更新所選",self.update_note,"primary")
        button(layer,"鎖定／解鎖",lambda:self.change_note("lock"))
        button(layer,"刪除",self.remove_object)
        layer=row(self.column)
        button(layer,"往前",lambda:self.change_note("up"))
        button(layer,"往後",lambda:self.change_note("down"))
        button(layer,"複製",lambda:self.change_note("copy"))
        layer=row(self.column)
        for caption,cmd in [("群組","group"),("解組","ungroup"),("齊左","left"),("齊上","top"),("等距","space")]:
            button(layer,caption,lambda _,c=cmd:self.proof.batch(c))
        self.form("排版")
        self.combo("layout","排列",["1×1","1×2","2×1","2×2"],"1×1")
        self.check("sharex","共用目前 X 範圍",False)
        self.check("sharey","共用目前 Y 範圍",False)
        self.others={}
        for key in w.order:
            if key==w.active:
                continue
            check=QCheckBox(w.names[key])
            check.setChecked(key in w.paper.get("panels",[]))
            check.toggled.connect(self.queue)
            self.column.addWidget(check)
            self.others[key]=check
        self.check("zoom","加入局部放大插圖",bool(w.paper.get("inset")))
        self.inset_source=QComboBox()
        self.inset_source.addItem("取用區段圖範圍…")
        for k in self.others:
            self.inset_source.addItem(w.names[k],k)
        self.column.addWidget(self.inset_source)
        self.inset_source.activated.connect(self.from_chart)
        self.inset_fields=[]
        for key,v in zip(("X 下限","X 上限","Y 下限","Y 上限"),w.paper.get("inset") or sum(self.shot.bounds,())):
            field=QLineEdit(str(v))
            field.editingFinished.connect(self.queue)
            self.formbox.addRow(key,field)
            self.inset_fields.append(field)
        for key,title,v in zip(("ix","iy","iw","ih"),("左緣 %","底部 %","寬 %","高 %"),w.paper.get("inset_pos",[.54,.5,.43,.45])):
            self.num(key,title,v*100,0 if key in ("ix","iy") else 10,100,1)
        label(self.column,"插圖使用本圖資料與歸一化結果，只引用其他圖的座標。多圖請勾選其他圖籤。","soft").setWordWrap(True)
        self.column.addStretch()
        self.show_coords()
        self.loading=False
        self.note_size.valueChanged.connect(self.resize_note)
        self.angle.valueChanged.connect(lambda v:self.apply_property("angle",v,("文字",)))
        self.thickness.valueChanged.connect(lambda v:self.apply_property("stroke",v,("箭頭","參考線","強度差")))
        for f in self.coords:
            f.editingFinished.connect(self.commit_text)
        self.kind.activated.connect(lambda *_:self.update_note() if self.proof.selected else None)
        self.series.setCurrentIndex(self.series_index)
        self.load_line(self.series_index)
        self.hint=label(main,"峰標與處理區共用。匯出只寫檔，完成編輯後請回到處理區儲存。","soft")
        self.hint.setWordWrap(True)
        toolbar=row(main)
        button(toolbar,"選取範圍",lambda:self.stack.setCurrentIndex(0))
        button(toolbar,"成圖預覽",self.preview)
        button(toolbar,"複製圖",self.copy_image)
        button(toolbar,"存為樣式",self.save_preset)
        button(toolbar,"套用樣式",self.use_preset)
        button(toolbar,"復原物件",lambda:self.proof.undo())
        button(toolbar,"重做",lambda:self.proof.undo(True))
        toolbar.addStretch()
        self.close_button=button(toolbar,"關閉",self.reject)
        self.back_button=button(toolbar,"套用至本圖",lambda:self.done(4))
        self.send=button(toolbar,"匯出",self.accept,"primary")
        self.tabs.currentChanged.connect(self.tab_changed)
        if editing:
            self.tabs.setCurrentIndex(1)
        self.saved_state=self.edit_state()
        self.chart.frame.before_change=self.proof.remember

    def showEvent(self,event):
        super().showEvent(event)
        if self.stack.currentIndex()==0:
            self.chart.labels.grab()

    def keyPressEvent(self,event):
        if event.modifiers()==Qt.ControlModifier and event.key() in (Qt.Key_Z,Qt.Key_Y):
            self.proof.undo(event.key()==Qt.Key_Y)
        elif event.key()==Qt.Key_Escape and (self.second or self.direct or self.pointer.currentIndex()):
            self.cancel_tool()
        else:
            super().keyPressEvent(event)

    def edit_state(self):
        try:
            return deepcopy((self.style_values(),self.presets,self.chart.bounds(),self.peaks,self.hidden))
        except ValueError:
            return None

    def tab_changed(self,i):
        self.direct=self.second=False
        self.preview()

    def form(self,name):
        scroll=QScrollArea()
        scroll.setWidgetResizable(True)
        page=QWidget()
        self.column=QVBoxLayout(page)
        self.formbox=QFormLayout()
        self.column.addLayout(self.formbox)
        scroll.setWidget(page)
        self.tabs.addTab(scroll,name)

    def spin(self,lo,hi,digits):
        s=QDoubleSpinBox()
        s.setDecimals(digits)
        s.setRange(lo,hi)
        s.setSingleStep(1 if not digits else .1)
        s.setKeyboardTracking(False)
        return s

    def num(self,key,name,default,lo,hi,digits):
        s=self.spin(lo,hi,digits)
        if key in ("xtick","ytick"):s.setSpecialValueText("自動")
        s.setValue(self.w.paper.get(key,default))
        s.valueChanged.connect(self.queue)
        self.formbox.addRow(name,s)
        self.opts[key]=s

    def check(self,key,name,default):
        c=QCheckBox(name)
        c.setChecked(self.w.paper.get(key,default))
        c.toggled.connect(self.queue)
        self.formbox.addRow(c)
        self.opts[key]=c

    def combo(self,key,name,choices,default):
        c=QComboBox()
        c.addItems(choices)
        c.setCurrentText(str(self.w.paper.get(key,default)))
        c.currentIndexChanged.connect(self.queue)
        self.formbox.addRow(name,c)
        self.opts[key]=c

    def line_numbers(self):
        return self.stroke,self.marker_size,self.opacity,self.layer

    def uid(self):
        return self.ids[self.shot.traces[self.series.currentIndex()].number-1]

    def load_line(self,i):
        self.loading=True
        t=self.shot.traces[i]
        s=self.lines.get(self.uid(),{})
        self.alias.setText(s.get("name",t.name))
        self.pen.setCurrentIndex(["-","--",":","-.","None"].index(s.get("line","-")))
        self.symbol.setCurrentIndex(["","o","s","^","+"].index(s.get("marker","")))
        for field,k,v in zip(self.line_numbers(),("width","ms","alpha","layer"),(self.shot.context["widths"][i],3,1,2)):
            field.setValue(s.get(k,v))
        self.color=s.get("color",t.color)
        self.ink.setStyleSheet("border-left:24px solid "+self.color)
        self.loading=False

    def store_line(self,*_):
        if self.loading:
            return
        self.lines[self.uid()]=dict(name=self.alias.text(),color=self.color,width=self.stroke.value(),
             line=["-","--",":","-.","None"][self.pen.currentIndex()],
             marker=["","o","s","^","+"][self.symbol.currentIndex()],
             ms=self.marker_size.value(),alpha=self.opacity.value(),layer=self.layer.value())
        self.queue()

    def pick_color(self):
        c=QColorDialog.getColor(QColor(self.color),self)
        if c.isValid():
            self.color=c.name()
            self.ink.setStyleSheet("border-left:24px solid "+self.color)
            self.store_line()

    def brush(self):
        self.store_line()
        for j,t in enumerate(self.shot.traces):
            key=self.ids[t.number-1]
            old=self.lines.get(key,{})
            self.lines[key]=dict(self.lines[self.uid()],name=old.get("name",t.name),color=old.get("color",t.color))

    def from_chart(self,index):
        if index:
            v=self.w.pages[self.inset_source.itemData(index)].view
            for field,val in zip(self.inset_fields,np.ravel(v["bounds"])):
                field.setText(str(val))
            self.opts["zoom"].setChecked(True)
            self.queue()

    def arm_pointer(self,i):
        self.cancel_tool()
        self.pointer.setCurrentIndex(i)
        self.box_mode.setChecked(i!=0)
        self.preview()
        self.proof.setFocus()
        if i in (6,7):
            self.proof.setCursor(Qt.OpenHandCursor if i==6 else Qt.CrossCursor)
            self.hint.setText("拖曳平移，Esc 結束" if i==6 else "點峰標或圓點從工作圖刪除，僅隱藏請按右鍵，Esc 結束")
            return
        if i==5:
            self.hint.setText("點曲線標峰，拖空白平移，選峰標後按 Delete 移除，Esc 結束")
            return
        self.hint.setText(self.pointer.currentText()+"　拖曳框選 · Esc 取消")

    def cancel_tool(self):
        self.measure_series.setEnabled(True)
        self.proof.unsetCursor()
        self.pointer.setCurrentIndex(0)
        self.box_mode.setChecked(False)
        self.direct=self.second=False
        self.proof.ghost=None
        self.proof.update()
        self.hint.setText("已取消工具")

    def note_fields(self,index):
        self.direct=self.second=False
        self.show_coords()
        self.coords[1].setReadOnly(index in (4,5))
        self.measure.setText(["點文字工具後在圖上定位","先點箭頭尖端，再點文字位置","點圖放置垂直線","點兩端建立區間","點兩端量測，吸附目前曲線","選兩條曲線，依序點選位置。強度會扣除疊圖位移。"][index])
        self.proof.update()

    def show_coords(self):
        dy=self.kind.currentIndex()==5
        for f in (self.other,self.sign,self.same):
            self.formbox_note.setRowVisible(f,dy)
        self.coords[3].setReadOnly(dy)
        self.coords[2].setReadOnly(dy and self.same.isChecked())
        self.formbox_note.setRowVisible(self.thickness,self.kind.currentIndex() in (1,2,5))
        self.formbox_note.setRowVisible(self.angle,self.kind.currentIndex()==0)
        for j,f in enumerate(self.coords):
            self.formbox_note.setRowVisible(f,self.advanced.isChecked() and (j<2 or self.kind.currentIndex() in (1,3,4,5)))

    def arm_note(self,index):
        self.cancel_tool()
        self.proof.selected.clear()
        self.single_fields(True)
        self.auto_label=""
        self.angle.setValue(0)
        self.thickness.setValue(1)
        if self.objectlist.currentRow()>=0:
            self.note.clear()
            self.note_size.setValue(self.opts["size"].value())
        self.kind.setCurrentIndex(index)
        self.objectlist.setCurrentRow(-1)
        for field in self.coords:
            field.setModified(False)
        self.peak_end_y=None
        self.second=False
        self.direct=True
        self.proof.setFocus()
        self.hint.setText("點圖放置"+self.kind.currentText()+("，再點終點" if index in (1,3,4,5) else ""))

    @property
    def objects(self):
        if self.active_panel is None:
            return self.main_objects
        return self.overrides[self.active_panel]["objects"]

    @objects.setter
    def objects(self,items):
        if self.active_panel is None:
            self.main_objects=items
        else:
            self.overrides[self.active_panel]["objects"]=items

    def target(self,ax):
        key=None if ax is self.proof.fig.axes[0] else ax.panel_id
        if key!=self.active_panel:
            if self.second:
                self.hint.setText("請在同一面板完成標註，或按 Esc 取消")
                return False
            self.active_panel=key
            self.update_panel(ax)
            if key:
                self.overrides.setdefault(key,{}).setdefault("objects",deepcopy(ax.paper.get("objects",[])))
            self.refresh_objects()
        return True

    def update_panel(self,ax):
        name=ax.shot.context.get("chart","主圖")
        if hasattr(ax,"owner"):
            lo,hi=ax.get_xlim()
            name+=f" · 插圖 {lo:.6g}–{hi:.6g}"
        self.target_label.setText(name)
        self.other.clear()
        self.other.addItems([t.label() for t in ax.shot.traces])
        self.other.setCurrentIndex(min(1,len(ax.shot.traces)-1))
        self.measure_series.clear()
        self.measure_series.addItems([t.label() for t in ax.shot.traces])
        if ax.shot.context.get("chart_id")==self.w.active:
            self.measure_series.setCurrentIndex(self.series.currentIndex())

    def local_trace(self):
        traces=self.proof.active_axes().shot.traces
        return traces[min(max(0,self.measure_series.currentIndex()),len(traces)-1)]

    def pick_object(self,x,y):
        if self.tabs.currentIndex()!=3:
            return
        if self.kind.currentIndex()==5:
            i=self.other.currentIndex() if self.second else self.measure_series.currentIndex()
            t=self.proof.active_axes().shot.traces[i]
            j=int(np.abs(t.x-x).argmin())
            k=2 if self.second else 0
            for f,v in zip(self.coords[k:k+2],(t.x[j],t.shown[j])):
                f.setText(str(v))
            if not self.second and not self.same.isChecked():
                self.second=True
                self.hint.setText("已取第一點，再點第二條曲線的位置")
                return
            self.second=False
            n=len(self.objects)
            self.add_object()
            if len(self.objects)>n:self.select_note(n)
            return
        cursor_y=y
        pair=self.kind.currentIndex() in (1,3,4,5)
        if self.kind.currentIndex()==4:
            t=self.local_trace()
            j=np.abs(t.x-x).argmin()
            x,y=t.x[j],t.shown[j]
        for f,v in zip(self.coords[2:] if pair and self.second else self.coords[:2],(x,y)):
            f.setText(str(v))
        self.second=pair and not self.second
        self.measure_series.setEnabled(not self.second)
        if self.kind.currentIndex()==4 and not self.second:
            a,b,c,d=map(lambda f:float(f.text()),self.coords)
            self.peak_end_y=d
            if self.direct:
                self.coords[-1].setText(str(cursor_y))
            offset=(t.details or {}).get("offset",0)
            ratio=f"{(d-offset)/(b-offset):.5g}" if b!=offset else "未定義"
            self.measure.setText(f"{t.name}　ΔX {abs(c-a):.6g} cm⁻¹　ΔY {d-b:.6g}　強度比 Y₂/Y₁ {ratio}（扣除顯示位移）")

        if self.direct:
            if self.second:
                self.hint.setText("已取起點，請點終點")
            else:
                self.direct=False
                if self.kind.currentIndex()==0 and not self.note.text():
                    self.proof.inline(x,y)
                    return
                self.add_object()
                self.direct=bool(self.pref.get("repeat"))
                if self.direct:
                    self.note.clear()
                elif self.objects:
                    self.select_note(len(self.objects)-1)

    def object_color(self):
        col=QColorDialog.getColor(QColor(self.obj_color),self)
        if col.isValid():
            self.obj_color=col.name()
            self.color_button.setStyleSheet("border-left:18px solid "+self.obj_color)
            self.apply_property("color",self.obj_color)

    def apply_property(self,key,value,kinds=None):
        ids=[i for i in self.proof.selected if i<len(self.objects) and not self.objects[i].get("locked")
             and (not kinds or self.objects[i]["kind"] in kinds) and self.objects[i].get(key)!=value]
        if not ids or self.direct:
            return
        self.proof.remember()
        for i in ids:
            self.objects[i][key]=value
        self.preview()

    def change_delta(self,*_):
        if self.kind.currentIndex()!=5:return
        self.show_coords()
        if not self.direct and len(self.proof.selected)==1:
            self.update_note()
        else:
            self.second=False

    def delta_fields(self,x,a):
        from application.panels import intensity,sources
        shot=self.proof.active_axes().shot
        ids=list(sources(shot))
        if min(self.measure_series.currentIndex(),self.other.currentIndex())<0:raise ValueError("請重新選擇量測來源")
        return intensity(shot,ids[self.measure_series.currentIndex()],ids[self.other.currentIndex()],
                         x,a,self.sign.currentIndex(),self.same.isChecked())

    def add_object(self):
        try:
            x,y,a,b=[float(f.text()) for f in self.coords]
            if not np.isfinite([x,y,a,b]).all():
                raise ValueError
        except ValueError:
            self.hint.setText("請輸入有效座標")
            return
        if self.kind.currentIndex()==5:
            try:delta=self.delta_fields(x,a)
            except ValueError as exc:
                self.hint.setText(str(exc))
                return
        exact=self.kind.currentIndex()==4 and any(self.coords[j].isModified() for j in (0,2))
        if self.kind.currentIndex()==4:
            trace=self.local_trace()
            if x==a or not all(trace.x[0]<=v<=trace.x[-1] for v in (x,a)):
                self.hint.setText("峰距兩端須在曲線範圍內且不可相同")
                return
        self.direct=False
        self.proof.remember()
        from uuid import uuid4
        self.objects.append(dict(id=uuid4().hex,x=x,y=y,a=a,b=b,stroke=self.thickness.value(),angle=self.angle.value(),text=self.note.text(),color=self.obj_color,kind=self.kind.currentText(),size=self.note_size.value()))
        if self.kind.currentIndex()==4:
            self.objects[-1]["end_y"]=self.peak_end_y if getattr(self,"peak_end_y",None) is not None else b
            self.objects[-1]["series"]=self.proof.active_axes().shot.context["ids"][trace.number-1]
            if exact:
                self.objects[-1]["exact_x"]=True
            self.snap_distance(self.objects[-1])
        if self.kind.currentIndex()==5:
            ax=self.proof.active_axes()
            lo,hi=ax.get_ylim()
            n=sum(o["kind"]=="強度差" for o in self.objects)-1
            center=(delta["y"]+delta["b"])/2
            level=center+(1 if center<(lo+hi)/2 else -1)*(hi-lo)*(.12+.13*(n%3))
            self.objects[-1].update(delta,guide=(x+delta["a"])/2,label_y=float(level))
        self.refresh_objects()
        self.preview()

    def refresh_objects(self):
        self.proof.selected.clear()
        with QSignalBlocker(self.objectlist):
            self.objectlist.clear()
        self.note.clear()
        self.single_fields(True)
        for field in self.coords:
            field.setProperty("original",None)
            field.setText("0")
        self.objectlist.addItems([("鎖定 · " if o.get("locked") else "")+f'{o["kind"]}　{o["x"]:.5g}　{o["text"]}' for o in self.objects])

    def single_fields(self,on):
        for field in (self.note,self.kind,*self.coords):
            field.setEnabled(on)
        if on:
            self.coords[1].setReadOnly(self.kind.currentIndex() in (4,5))

    def select_note(self,index):
        if index<0 or index>=len(self.objects):
            self.proof.selected.clear()
            return
        o=self.objects[index]
        self.proof.selected={index} if not o.get("locked") else set()
        self.proof.update()
        with QSignalBlocker(self.objectlist):
            self.objectlist.setCurrentRow(index)
        self.kind.setCurrentText(o["kind"])
        self.single_fields(not o.get("locked"))
        self.auto_label=""
        if o["kind"]=="峰距" and not o["text"]:
            self.auto_label=f"ΔX = {abs(o['a']-o['x']):.4g} cm⁻¹"
        if o["kind"]=="強度差":
            from application.panels import sources
            ids=list(sources(self.proof.active_axes().shot))
            for c,key in ((self.measure_series,"series"),(self.other,"series2")):
                c.setCurrentIndex(ids.index(o[key]) if o[key] in ids else -1)
            self.sign.setCurrentIndex(o["mode"])
            self.same.setChecked(o["same"])
            self.show_coords()
            self.auto_label=o["caption"]
            v1,v2=o["values"]
            self.measure.setText(f"Y₁ {v1:.7g} · Y₂ {v2:.7g} · "+o["caption"]+("（線性內插）" if any(o["interpolated"]) else ""))
        self.note.setText(o["text"] or self.auto_label)
        if o["kind"]=="峰距":
            self.measure.setText(f"ΔX {abs(o['a']-o['x']):.6g} cm⁻¹　拖端點改峰位，拖中間改高度")
        self.note_size.blockSignals(True)
        self.note_size.setValue(o.get("size",self.opts["size"].value()))
        self.note_size.blockSignals(False)
        self.obj_color=o["color"]
        self.color_button.setStyleSheet("border-left:18px solid "+self.obj_color)
        with QSignalBlocker(self.angle),QSignalBlocker(self.thickness):
            self.angle.setValue(o.get("angle",0))
            self.thickness.setValue(o.get("stroke",1))
        for k,f in zip(("x","y","a","b"),self.coords):
            f.setText(format(o[k],f".{self.pref.get('digits',7)}g"))
            f.setProperty("original",float(o[k]))
            f.setModified(False)
        self.direct=self.second=False
        if o["kind"]=="強度差":
            self.hint.setText("拖圓點改測點，拖文字調整標示位置。Y 由曲線取得，數值已扣除疊圖位移。")
            return
        self.hint.setText("Enter 或離開欄位即套用。"+("手輸 X 保留原值，Y 沿曲線內插，終點 Y 控制標示高度。" if o["kind"]=="峰距" else "拖曳端點調整方向與長度。" if o["kind"]=="箭頭" else ""))

    def commit_text(self):
        i=self.objectlist.currentRow()
        if (self.note.isModified() or any(f.isModified() for f in self.coords)) and self.proof.selected=={i} and not self.direct and not self.objects[i].get("locked"):
            self.update_note()

    def resize_note(self,size):
        ids=[i for i in self.proof.selected if i<len(self.objects) and not self.objects[i].get("locked")]
        if ids and not self.direct:
            self.proof.remember()
            for i in ids:
                self.objects[i]["size"]=size
            self.preview()

    @staticmethod
    def trace_version(t):
        from application.panels import version
        return version(t)

    def snap_distance(self,obj):
        shot=self.proof.active_axes().shot if self.proof.valid else self.shot
        trace=next((t for t in shot.traces if shot.context.get("ids",self.ids)[t.number-1]==obj.get("series")),None)
        if trace is None:
            return
        obj["source_version"]=self.trace_version(trace)
        for x,y in (("x","y"),("a","end_y")):
            if obj.get("exact_x"):
                obj[y]=float(np.interp(obj[x],trace.x,trace.shown))
                continue
            j=np.abs(trace.x-obj[x]).argmin()
            obj[x],obj[y]=float(trace.x[j]),float(trace.shown[j])

    def update_note(self):
        i=self.objectlist.currentRow()
        if i<0 or self.proof.selected!={i} or self.objects[i].get("locked"):
            self.hint.setText("請選取未鎖定的標註")
            return
        try:
            vals=[float(f.text()) if f.isModified() or f.property("original") is None else f.property("original") for f in self.coords]
            if not np.isfinite(vals).all():
                raise ValueError
        except ValueError:
            self.select_note(i)
            self.hint.setText("座標無效，已還原原值")
            return
        if self.kind.currentIndex()==4:
            uid=self.objects[i].get("series",self.uid())
            shot=self.proof.active_axes().shot
            trace=next((t for t in shot.traces if shot.context["ids"][t.number-1]==uid),None)
            if trace is None or not all(trace.x[0]<=v<=trace.x[-1] for v in (vals[0],vals[2])) or vals[0]==vals[2]:
                self.select_note(i)
                self.hint.setText("峰距兩端須在曲線範圍內且不可相同，已還原")
                return
        previous=deepcopy(self.objects[i])
        self.objects[i].update(angle=self.angle.value(),stroke=self.thickness.value())
        self.objects[i].update(dict(zip(("x","y","a","b"),vals)),text=self.note.text(),kind=self.kind.currentText(),
                               size=self.note_size.value(),color=self.obj_color)
        obj=self.objects[i]
        if obj["kind"]=="強度差":
            try:obj.update(self.delta_fields(vals[0],vals[2]))
            except ValueError as exc:
                self.objects[i]=previous
                self.select_note(i)
                self.hint.setText(str(exc))
                return
            if previous.get("same") and obj["same"]:
                obj["guide"]+=obj["x"]-previous["x"]
            obj.setdefault("guide",(obj["x"]+obj["a"])/2)
            obj.setdefault("label_y",(obj["y"]+obj["b"])/2)
            if obj["text"]==self.auto_label:obj["text"]=""
        elif obj["kind"]=="峰距":
            obj.setdefault("series",self.uid())
            if obj["text"]==getattr(self,"auto_label",""):
                obj["text"]=""
            if vals[0]!=previous["x"] or vals[2]!=previous["a"]:
                obj["exact_x"]=True
            self.snap_distance(obj)
        else:
            for key in ("series","source_version","exact_x","end_y"):
                obj.pop(key,None)
        if previous==obj:
            self.select_note(i)
            return
        self.objects[i]=previous
        self.proof.remember()
        self.objects[i]=obj
        self.refresh_objects()
        self.select_note(i)
        self.preview()

    def change_note(self,command):
        i=self.objectlist.currentRow()
        if i<0:
            return
        o=self.objects[i]
        if command=="copy":
            if not o.get("locked"):
                self.proof.batch("copy")
                self.proof.batch("paste")
            return
        self.proof.remember()
        if command=="lock":
            o["locked"]=not o.get("locked")
        else:
            other=max(0,min(len(self.objects)-1,i+(1 if command=="up" else -1)))
            self.objects[i],self.objects[other]=self.objects[other],self.objects[i]
            i=other
        self.refresh_objects()
        self.select_note(i)
        self.preview()

    def edit_object(self,item):
        index=self.objectlist.row(item)
        if index<0:
            return
        obj=self.objects[index]
        if obj.get("locked"):
            return
        text,ok=QInputDialog.getText(self,"修改標註","顯示文字",text=obj["text"])
        if ok:
            self.proof.remember()
            obj["text"]=text
            self.refresh_objects()
            self.preview()

    def remove_object(self):
        if len(self.proof.selected)>1:
            self.proof.batch("delete")
            return
        i=self.objectlist.currentRow()
        if i>=0 and not self.objects[i].get("locked"):
            self.proof.remember()
            self.objects.pop(i)
            self.refresh_objects()
            self.preview()

    def browse(self):
        path=QFileDialog.getExistingDirectory(self,"輸出位置",self.folder.text())
        if path:
            self.folder.setText(path)


    def style_values(self):
        p={}
        for key,field in self.opts.items():
            if isinstance(field,QCheckBox):
                p[key]=field.isChecked()
            elif isinstance(field,QComboBox):
                p[key]=field.currentText()
            elif isinstance(field,QDoubleSpinBox):
                p[key]=field.value()
            else:
                p[key]=field.text()
        p["dpi"]=int(p["dpi"])
        p["columns"]=int(p["columns"])
        p["mm"]=[p.pop("width"),p.pop("height")]
        if any(s.get("line")=="None" and not s.get("marker") for s in self.lines.values()):
            raise ValueError("隱藏線條時，請至少選擇一種量測點符號")
        p["lines"]=deepcopy(self.lines)
        p["objects"]=deepcopy(self.main_objects)
        p.update(child_id=self.child_id,extras=deepcopy(self.extras))
        p["legend_size"]=self.legend_size
        p["labels"]=deepcopy(self.labels)
        p["overrides"]=deepcopy(self.overrides)
        p["loc"]=self.locations[self.loc.currentIndex()] if self.loc.currentIndex()!=5 else (
            self.anchor if isinstance(self.anchor,list) else [.03,.97])
        p["inset_pos"]=[p.pop(k)/100 for k in ("ix","iy","iw","ih")]
        p["inset"]=None
        if p.pop("zoom"):
            vals=[float(f.text()) for f in self.inset_fields]
            l,b,w,h=p["inset_pos"]
            if not np.isfinite(vals).all() or vals[0]>=vals[1] or vals[2]>=vals[3] or l+w>1 or b+h>1:
                raise ValueError("請檢查插圖上下限與位置，插圖需在框內")
            p["inset"]=vals
        p["panels"]=[k for k,c in self.others.items() if c.isChecked()] if p["layout"]!="1×1" else []
        return p

    def save_preset(self):
        name,ok=QInputDialog.getText(self,"製圖樣式","名稱（按套用至本圖或匯出後保留）")
        if not ok or not name.strip():
            return
        try:
            style=self.style_values()
        except ValueError as e:
            self.hint.setText(str(e))
            return
        subset={k:v for k,v in style.items() if k not in ("labels","local_marks","overrides","extras","child_id","panels","objects","inset","lines","title","ylabel","layout")}
        subset["strokes"]=[{k:v for k,v in self.lines.get(self.ids[t.number-1],{}).items() if k!="name"}
                           for t in self.shot.traces]
        self.presets[name.strip()]=subset
        self.hint.setText("樣式已加入，套用至本圖後請儲存專案。")

    def use_preset(self):
        if not self.presets:
            self.hint.setText("本專案還沒有製圖樣式")
            return
        name,ok=QInputDialog.getItem(self,"製圖樣式","依曲線順序套用",list(self.presets),0,False)
        if not ok:
            return
        p=deepcopy(self.presets[name])
        p["width"],p["height"]=p["mm"]
        self.anchor=p.get("loc","best")
        self.loc.setCurrentIndex(self.locations.index(self.anchor) if self.anchor in self.locations else 5)
        for k,f in self.opts.items():
            if k not in p:
                continue
            if isinstance(f,QComboBox):
                f.setCurrentText(str(p[k]))
            elif isinstance(f,QCheckBox):
                f.setChecked(p[k])
            elif isinstance(f,QDoubleSpinBox):
                f.setValue(p[k])
            else:
                f.setText(p[k])
        for t,s in zip(self.shot.traces,p["strokes"]):
            self.lines.setdefault(self.ids[t.number-1],{}).update(s)
        self.load_line(self.series.currentIndex())
        self.preview()

    def prepare(self):
        bounds=self.chart.frame.commit()
        p=self.style_values()
        if not any(np.any((t.x>=bounds[0][0])&(t.x<=bounds[0][1])) for t in self.shot.traces):
            raise ValueError("範圍內沒有可見曲線資料")
        r,c=map(int,p["layout"].split("×"))
        if len(p["panels"])!=r*c-1:
            raise ValueError(f"請在排版勾選另外 {r*c-1} 張圖")
        current=replace(self.shot,bounds=bounds,context=dict(self.shot.context,ids=self.ids,paper=p))
        shots=[current]+[saved_shot(self.w.pages[key]) for key in p["panels"]]
        from application.marks import project
        shots=[project(self.pages[key],self.peaks[key],shot,self.hidden[key])
               for key,shot in zip([self.origin,*p["panels"]],shots)]
        self.chart.shot=shots[0]
        self.chart.labels.update()
        if len(shots)>1:
            shots[0]=replace(shots[0],context=dict(shots[0].context,panels=[
                dict(chart=s.context["chart"],id=s.context["chart_id"],bounds=s.bounds,
                     series=[t.name for t in s.traces],unit=s.unit) for s in shots[1:]]))
        return p,shots

    def queue(self,*_):
        if not self.loading and (self.stack.currentIndex() or (hasattr(self,"send") and not self.send.isEnabled())):
            self.timer.start()

    def preview(self,*_):
        self.timer.stop()
        try:
            p,shots=self.prepare()
            fig=figure(shots,p,interactive=True)
            self.send.setEnabled(True)
            self.stack.setCurrentIndex(1)
            self.proof.show_figure(fig)
            self.hint.setText(f'成圖預覽　{p["mm"][0]:g} × {p["mm"][1]:g} mm　·　{p["dpi"]} DPI　·　插圖內拖曳平移、拖邊框移位　｜　選峰標按 Delete 移除')
            if any(ax.stale for ax in self.proof.panels()):
                self.hint.setText("舊標記或量測無法核對來源，保留紀錄但不繪出。請核對曲線版本。")
            if self.deferred:
                self.hint.setText(f"隱藏 {len(self.deferred)} 個量測，來源曲線未顯示或資料已變更。請恢復原圖或重新量測。")
            if fig.conflicts:
                self.hint.setText("注意　排版可能重疊或超出邊界，請拖開　"+"、".join(fig.conflicts[:6]))
        except Exception as e:
            self.proof.drag=self.proof.hover=self.proof.rubber=None
            self.proof.valid=False
            self.proof.clear()
            if hasattr(self.proof,"original"):
                del self.proof.original
            self.proof.setText("請修正設定後重新預覽")
            self.send.setEnabled(False)
            self.hint.setText("無法更新預覽　"+str(e)[:110])

    def retained_paper(self,p):
        return deepcopy(dict(p,objects=p["objects"]+self.deferred))

    def publish_marks(self,doc):
        from dataclasses import asdict
        for page in (doc,*doc.sheets):
            key=page.view["chart"]
            if page is doc:
                key=self.origin
            elif key==self.origin:
                continue
            if key in self.peaks:
                page.view.update(marks=[asdict(m) for m in self.peaks[key].values()],
                                 marks_hidden=self.hidden[key])

    def apply_to(self,p,bounds):
        w=self.w
        doc=w.capture()
        self.publish_marks(doc)
        from .annotations import read_marks
        w.editor.marks=read_marks(doc)
        w.editor.hidden=self.hidden[self.origin]
        for page in doc.sheets:
            key=page.view["chart"]
            if key!=self.origin and key in self.peaks:
                w.pages[key]=page
        w.editor.refresh()
        w.paper=self.retained_paper(p)
        w.paper_templates=deepcopy(self.presets)
        w.display=replace(w.display,grid=p["grid"])
        for i,item in enumerate(w.samples.rows):
            s=p["lines"].get(item.uid,{})
            if "width" in s:
                w.widths[item.uid]=s["width"]
            if "color" in s:
                from PySide6.QtGui import QIcon,QPixmap
                from PySide6.QtCore import QSignalBlocker
                w.colors[i]=s["color"]
                pix=QPixmap(13,13)
                pix.fill(QColor(s["color"]))
                with QSignalBlocker(w.samples):
                    item.setIcon(QIcon(pix))
        if hasattr(w,"catalog"):
            for uid,cfg in w.catalog.config.items():
                for key,style in p["lines"].items():
                    if key.startswith(uid+"/"):
                        cfg.setdefault("styles",{})[key[len(uid)+1:]]={k:style[k] for k in ("color","width","name") if k in style}
            w.catalog.signature=None
        w.render(fit_y=False)
        w.view.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
        w.changed()
        w.journal.flush()

    def write(self,p,shots):
        fmt=[k.lower() for k,c in self.formats.items() if c.isChecked()]
        if not fmt and not self.data.isChecked():
            raise ValueError("請至少選擇一種圖片格式或 CSV")
        w=self.w
        if not self.folder.text().strip():
            raise ValueError("請選擇輸出資料夾")
        root=Path(self.folder.text())
        root.mkdir(parents=True,exist_ok=True)
        files={}
        pair=None
        if fmt:
            fig=figure(shots,p,p["dpi"])
            for k in fmt:
                files[k]=render(fig,k,p)
            if self.extra.isChecked():
                image=QImage.fromData(files.get("png") or render(fig,"png",p))
                if image.isNull():
                    raise ValueError("無法建立對照圖")
                pair=w.comparison_images(shots[0],image)
        def publish(dirpath):
            for k,data in files.items():
                (dirpath/("plot."+k)).write_bytes(data)
        dest=shots[0].save(root,None,self.data.isChecked(),self.crop.isChecked(),pair=pair,publication=publish)
        w.keep_original=self.extra.isChecked()
        w.output_formats=[k.upper() for k in fmt]
        w.options=("png" in fmt,self.data.isChecked(),self.crop.isChecked())
        w.directory=root
        return dest

    def attach(self):
        from PySide6.QtGui import QShortcut,QKeySequence
        w=self.w
        self.embedded=True
        self.back_button.setText("返回資料處理")
        self.back_button.setToolTip("保留目前編輯，回到同一工作圖")
        self.close_button.setText("捨棄變更")
        self.close_button.setToolTip("還原至進入製圖時或上次儲存的狀態")
        self.base=w.takeCentralWidget()
        self.base.hide()
        self.base.setParent(w)
        self.actions_before=[a for a in w.actions() if a.isEnabled()]
        self.shortcuts_before=[a for a in w.findChildren(QShortcut) if a.isEnabled()]
        for action in self.actions_before+self.shortcuts_before:
            action.setEnabled(False)
        w.design=self
        self.setWindowFlags(Qt.Widget)
        w.setCentralWidget(self)
        self.save_key=QShortcut(QKeySequence("Ctrl+S"),self,activated=lambda:self.done(5))
        self.copy_key=QShortcut(QKeySequence("Ctrl+Shift+C"),self,activated=self.copy_image)
        self.layout().itemAt(0).layout().addWidget(self.make_save_button())
        self.show()
        self.proof.setFocus()

    def make_save_button(self):
        from PySide6.QtWidgets import QPushButton
        b=QPushButton("儲存")
        b.setToolTip("儲存目前專案 (Ctrl+S)")
        b.clicked.connect(lambda:self.done(5))
        return b

    def detach(self):
        w=self.w
        self.timer.stop()
        self.embedded=False
        self.hide()
        w.takeCentralWidget()
        w.setCentralWidget(self.base)
        self.base.show()
        for action in self.actions_before+self.shortcuts_before:
            action.setEnabled(True)
        w.design=None
        w.plot.setFocus()
        self.deleteLater()

    def leave(self):
        if self.edit_state()!=self.saved_state:
            answer=QMessageBox.question(self,"關閉製圖","保留目前編輯並回到專案？",
                QMessageBox.Yes|QMessageBox.No|QMessageBox.Cancel,QMessageBox.Yes)
            if answer==QMessageBox.Cancel:
                return False
            if answer==QMessageBox.Yes:
                self.done(4)
                return not self.embedded
        self.detach()
        return True

    def reject(self):
        if not self.embedded:
            return super().reject()
        if self.edit_state()!=self.saved_state and QMessageBox.question(self,"捨棄製圖變更",
            "捨棄本次尚未儲存的製圖變更？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        self.detach()

    def accept(self):
        if self.embedded:
            self.done(1)
        else:
            super().accept()

    def copy_image(self):
        try:
            self.commit_text()
            p,shots=self.prepare()
            image=QImage.fromData(render(figure(shots,p,p["dpi"]),"png",p))
            if image.isNull():
                raise ValueError("無法建立圖片")
            QApplication.clipboard().setImage(image)
            self.hint.setText("已複製目前成圖")
        except Exception as exc:
            QMessageBox.warning(self,"複製失敗",str(exc))

    def done(self,mode):
        if not self.embedded:
            return super().done(mode)
        try:
            self.timer.stop()
            self.commit_text()
            p,shots=self.prepare()
            if mode==1:
                self.export_files(p,shots)
                return
            if mode==3:
                self.export_copy(p,shots)
                return
            if mode==2:
                from application.panels import copy_paper
                old=self.w.active
                self.w.fork_region(shots[0].bounds)
                p=copy_paper(p,old,self.w.active)
            if mode==2 or self.edit_state()!=self.saved_state:
                self.apply_to(p,shots[0].bounds)
                self.saved_state=self.edit_state()
            if mode==5:
                if self.w.store():
                    self.hint.setText("專案已儲存")
                return
            self.detach()
        except Exception as exc:
            QMessageBox.warning(self,"請調整後重試",str(exc)[:500])

    def export_copy(self,p,shots):
        project=self.w.capture()
        self.publish_marks(project)
        project.view.update(paper=self.retained_paper(p),paper_templates=deepcopy(self.presets),bounds=shots[0].bounds)
        return self.w.export_project(project)

    def export_files(self,p,shots):
        if any(c.isChecked() for c in self.formats.values()):
            proof=figure(shots,p,p["dpi"])
            if proof.conflicts and QMessageBox.question(self,"檢查排版",
                "以下項目可能重疊或出界，仍要匯出嗎？\n"+"、".join(proof.conflicts[:8]),
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return False
            del proof
        dest=self.write(p,shots)
        self.w.status.setText("已匯出　"+str(dest))
        if QMessageBox.question(self.w,"匯出完成",str(dest)+"\n開啟資料夾？")==QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest)))
        return True

    def run(self):
        while True:
            if not self.exec():
                if self.edit_state()!=self.saved_state or self.saved_state is None:
                    answer=QMessageBox.question(self,"保留製圖修改","要把物件變更套用到本圖嗎？",
                        QMessageBox.Yes|QMessageBox.No|QMessageBox.Cancel,QMessageBox.Yes)
                    if answer==QMessageBox.Cancel:
                        continue
                    if answer==QMessageBox.Yes:
                        try:
                            p,shots=self.prepare()
                            self.apply_to(p,shots[0].bounds)
                        except ValueError as error:
                            QMessageBox.warning(self,"設定無效",str(error))
                            continue
                return
            self.timer.stop()
            try:
                mode=self.result()
                self.commit_text()
                p,shots=self.prepare()
                if mode==3:
                    if self.export_copy(p,shots):
                        return
                    continue
                if mode in (2,4):
                    if mode==2:
                        from application.panels import copy_paper
                        old=self.w.active
                        self.w.fork_region(shots[0].bounds)
                        p=copy_paper(p,old,self.w.active)
                    self.apply_to(p,shots[0].bounds)
                    return
                if self.export_files(p,shots) and not self.keep_open:
                    return
            except Exception as exc:
                QMessageBox.warning(self,"請調整後重試",str(exc)[:500])

