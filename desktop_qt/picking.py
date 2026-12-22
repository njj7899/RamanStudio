"""Graph picking shared by the workbench and its parameter editors."""
from PySide6.QtCore import QObject,Qt,QEvent
from PySide6.QtWidgets import QVBoxLayout,QWidget
import pyqtgraph as pg
import numpy as np

from .window import button,label,row


class Picker(QObject):
    def __init__(self,plot,hint):
        super().__init__(plot)
        self.plot=plot
        self.hint=hint
        self.active=False
        self.marks=[]
        self.viewport=plot.viewport()
        self.viewport.installEventFilter(self)

    def begin(self,x,y,receive,mode="x",source=None,title="選取區間",repeat=False):
        self.stop()
        self.x,self.y=x,y
        self.source=x if source is None else source
        self.mode,self.receive,self.repeat=mode,receive,repeat
        self.title=title
        self.active=True
        self.first=None
        self.drag_origin=None
        self.viewport.setCursor(Qt.CrossCursor)
        self.hint.setText(title+("  ·  點一下曲線" if mode=="point" else "  ·  點起點，再點終點")+"  ·  右鍵取消")
        self.line=pg.InfiniteLine(angle=0 if mode=="y" else 90,movable=False,pen=pg.mkPen("#087d86",width=2))
        self.line.hide()
        self.mark(self.line)

    def mark(self,item):
        self.marks.append(item)
        item.setZValue(20)
        self.plot.addItem(item,ignoreBounds=True)

    def clear(self):
        for item in self.marks:
            self.plot.removeItem(item)
        self.marks.clear()

    def stop(self,clear=True):
        if self.active:
            self.viewport.unsetCursor()
            self.hint.setText("")
        self.active=False
        self.receive=None
        if clear:
            self.clear()

    def eventFilter(self,obj,event):
        if not self.active:
            return False
        kind=event.type()
        if kind==QEvent.KeyPress and event.key()==Qt.Key_Escape:
            self.stop()
            return True
        if kind==QEvent.MouseButtonRelease:
            start=self.drag_origin
            self.drag_origin=None
            if start is None or (event.position()-start).manhattanLength()<6:
                return False
        elif kind not in (QEvent.MouseMove,QEvent.MouseButtonPress,QEvent.MouseButtonDblClick):
            return False
        click=kind!=QEvent.MouseMove
        if click and event.button()==Qt.RightButton:
            self.stop()
            return True
        scene=self.plot.mapToScene(event.position().toPoint())
        vb=self.plot.getViewBox()
        if not vb.sceneBoundingRect().contains(scene):
            return False
        p=vb.mapSceneToView(scene)
        j=int(np.clip(np.searchsorted(self.x,p.x()),0,len(self.x)-1))
        if j and abs(self.x[j-1]-p.x())<abs(self.x[j]-p.x()):
            j-=1
        axis_y=self.mode=="y"
        height=self.y[j] if abs(p.y()-self.y[j])<abs(vb.viewPixelSize()[1])*10 else p.y()
        value=float(height if axis_y else self.source[j])
        location=float(height if axis_y else self.x[j])
        self.line.setValue(location)
        self.line.show()
        message=f"{self.title}  ·  {value:.7g}"
        if not axis_y:
            message+=f" cm⁻¹   Y {self.y[j]:.6g}"
        self.hint.setText(message+("  ·  點終點" if self.first is not None else "  ·  點一下" if self.mode=="point" else "  ·  點起點"))
        if self.first is not None:
            self.region.setRegion(sorted((self.anchor,location)))
        if not click or event.button()!=Qt.LeftButton:
            return True
        if self.first is None and self.mode!="point":
            self.drag_origin=event.position()
            self.first=value
            if hasattr(self,"region") and self.region in self.marks:
                self.marks.remove(self.region)
                self.plot.removeItem(self.region)
            self.region=pg.LinearRegionItem((location,location),movable=False,
                orientation="horizontal" if axis_y else "vertical",brush=(10,155,165,48))
            self.anchor=location
            self.mark(self.region)
            self.hint.setText(f"已選 {value:.7g}  ·  再點一次選終點，右鍵取消")
            return True
        if self.first is not None and self.first==value:
            self.hint.setText("兩端重合，請點另一個位置")
            return True
        values=(value,) if self.mode=="point" else tuple(sorted((self.first,value)))
        receive=self.receive
        if self.repeat:
            if self.first is not None:
                self.region.setRegion(sorted((self.anchor,location)))
            self.first=None
        else:
            self.stop()
        receive(values)
        if not self.active or receive is self.receive:
            self.hint.setText("已取值  ·  "+" – ".join(f"{v:.7g}" for v in values))
        return True


class Chart(QWidget):
    """Editable plot inside a dialog. Data stay independent of the workspace."""
    def __init__(self,w,box,*,source=False,slot=None,publication=False):
        super().__init__()
        box.addWidget(self,1)
        self.setMinimumWidth(540)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        self.tools=row(layout)
        self.plot=pg.PlotWidget(background="w")
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()
        self.plot.setMinimumHeight(155)
        self.plot.showGrid(x=True,y=True,alpha=.14)
        self.plot.setLabel("bottom","Raman shift (cm⁻¹)",color="#304962")
        for side in ("bottom","left"):
            axis=self.plot.getAxis(side)
            axis.setTextPen("#304962")
            axis.setPen("#9aadc1")
            axis.enableAutoSIPrefix(False)
        layout.addWidget(self.plot,1)
        self.hint=label(layout,"","soft")
        self.picker=Picker(self.plot,self.hint)
        shot=w.publication_snapshot() if publication else w.snapshot()
        self.shot=shot
        i=w.focus()
        self.ref=next((t for t in shot.traces if t.number-1==i),shot.traces[0])
        self.curves={}
        for t in shot.traces:
            if source and t is not self.ref:
                continue
            x=t.raw_x if source and t.raw_x is not None else t.x
            y=t.preview.intensity if source else t.shown
            self.curves[t.number-1]=self.plot.plot(x,y,pen=pg.mkPen(t.color,width=1.6))
        if shot.mode=="baseline" and not source:
            self.plot.plot(w.baseline.xData,w.baseline.yData,pen=pg.mkPen("#c34914",style=Qt.DashLine))
        unit="Intensity (counts)" if source or shot.unit=="counts" else "Relative intensity"
        shifted=not source and any((t.details or {}).get("offset") for t in shot.traces)
        if shifted:
            unit="Counts + ΔY" if shot.unit=="counts" else "Relative + ΔY"
        self.plot.setLabel("left",unit,color="#304962")
        self.reference=self.curves[self.ref.number-1]
        if not source and len(shot.traces)>1:
            legend=row(layout)
            for t in shot.traces[:4]:
                tag=label(legend,f"●  {t.number}  {t.name[:11]}")
                tag.setStyleSheet(f"color:{t.color};font-weight:600")
                tag.setToolTip(t.name)
            if len(shot.traces)>4:
                label(legend,f"+ {len(shot.traces)-4}")
            legend.addStretch()
        shift=w.display.shift(i) if source and i in w.prepared else 0
        self.limits=[a-shift for a in shot.bounds[0]]
        self.plot.setXRange(*self.limits,padding=0)
        self.plot.setYRange(*shot.bounds[1],padding=0)
        if source:
            self.fit_y()
        self.full=button(self.tools,"全圖",self.show_full)
        self.current=button(self.tools,"目前視野",self.reset)
        if slot:
            self.range_button(slot)

    def restart(self):
        if self.picker.active:
            self.arm(self.picker.receive,self.picker.mode,self.picker.title)
        else:
            self.picker.stop()

    def show_full(self):
        self.restart()
        self.plot.autoRange(padding=.03)

    def reset(self):
        self.restart()
        self.plot.setXRange(*self.limits,padding=0)
        self.fit_y()

    def fit_y(self):
        a,b=self.plot.viewRange()[0]
        ys=[c.yData[(c.xData>=a)&(c.xData<=b)] for c in self.plot.listDataItems() if c.xData is not None]
        ys=[y for y in ys if len(y)]
        if ys:
            self.plot.setYRange(min(y.min() for y in ys),max(y.max() for y in ys),padding=.06)

    def arm(self,slot,mode="x",title=None):
        self.picker.begin(self.reference.xData,self.reference.yData,slot,mode,
                          title=title or f"第 {self.ref.number} 列",repeat=True)

    def range_button(self,slot,name="圖上選區間",mode="x"):
        control=button(self.tools,name,lambda:self.arm(slot,mode),"primary")
        control.setToolTip("在預覽圖點兩端，右鍵取消；X 會吸附至參考列的實際量測點。")
        if mode=="x":
            self.arm(slot,mode)
        return control

    def export_range(self,crop):
        from .annotations import Layer,shot_marks
        from .graph_range import Frame
        self.labels=Layer(self.plot,lambda:shot_marks(self.shot))
        self.frame=Frame(self,crop)
        self.layout().insertWidget(1,self.frame)
        for t,width in zip(self.shot.traces,(self.shot.context or {}).get("widths",[])):
            self.curves[t.number-1].setPen(pg.mkPen(t.color,width=width))
        original=self.bounds()
        self.current.clicked.connect(lambda:self.plot.setRange(xRange=original[0],yRange=original[1],padding=0))
        def select(values):
            self.plot.setXRange(*values,padding=0)
            if self.frame.auto.isChecked():
                self.fit_y()
            if not self.frame.explicit_crop:
                crop.setChecked(True)
            self.restart()
        self.export_slot=select
        self.range_button(select,"點兩端或拖曳")
        def adjust():
            self.picker.stop()
            if hasattr(self,"handles"):
                self.plot.removeItem(self.handles)
            self.handles=pg.LinearRegionItem(self.bounds()[0],brush=(0,130,161,25))
            self.plot.addItem(self.handles,ignoreBounds=True)
            left,right=self.bounds()[0]
            self.plot.setXRange(left,right,padding=.09)
            def moved():
                for field,value in zip(self.frame.inputs,self.handles.getRegion()):
                    field.setText(str(value))
                    field.setModified(True)
            moved()
            self.handles.sigRegionChanged.connect(moved)
            def finish():
                self.frame.apply()
                self.plot.removeItem(self.handles)
                del self.handles
            self.handles.sigRegionChangeFinished.connect(finish)
        button(self.tools,"拖邊界",adjust)
        self.frame.inputs[0].setPlaceholderText("cm⁻¹")
        self.full.clicked.connect(lambda:None if self.frame.explicit_crop else crop.setChecked(False))
        self.plot.setMouseEnabled(x=False,y=False)

    def bounds(self):
        return tuple(map(tuple,self.plot.viewRange()))


def pick_main(w,kind):
    ids=w.visible_ids()
    if not ids:
        raise ValueError("請勾選要取值的光譜")
    m=w.modules
    i=w.focus() if w.focus()>=0 else ids[0]
    curve=w.records[i][1]
    if not curve.isVisible():
        raise ValueError("請先返回處理圖")
    if kind.startswith("cut") and i not in w.targets():
        raise ValueError("請先選一條要切割的樣品")
    x,y=curve.xData,curve.yData
    raw=w.results[i].xy(w.records[i][0])[0]
    def done(values):
        if kind=="norm":
            m.fill(values)
        elif kind=="view":
            w.view.setXRange(*values,padding=0)
            w.fit_vertical([k for k in ids if w.records[k][1].isVisible()],w.inspect.isChecked())
        else:
            fields={"cut":(m.cut_low,m.cut_high),"cut_low":(m.cut_low,),"cut_high":(m.cut_high,)}[kind]
            for field,v in zip(fields,values):
                field.setText(str(v))
            m.preview_cut()
    title={"cut":"切割","cut_low":"切割下限","cut_high":"切割上限","norm":"歸一化","view":"放大"}[kind]
    w.picker.begin(x,y,done,"point" if kind in ("cut_low","cut_high") else "x",
                   raw if kind.startswith("cut") else x,title=f"{title} · 第 {i+1} 列")
    w.plot.setFocus()
