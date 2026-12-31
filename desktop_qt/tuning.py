"""Non-destructive previews. Only the release of a drag commits a batch."""
from math import log10

import pyqtgraph as pg
from PySide6.QtCore import Qt, QSignalBlocker, QTimer
from PySide6.QtWidgets import QSlider, QCheckBox, QWidget, QVBoxLayout

from .preview_worker import PreviewJob
from .window import label, row


class Steps(QSlider):
    def __init__(self, owner, layout, key, values, left, right):
        super().__init__(Qt.Horizontal)
        self.owner, self.key, self.steps = owner, key, values
        self.setAccessibleName(left+" 至 "+right)
        self.setRange(0,len(values)-1)
        self.setTracking(False)
        self.setTickPosition(QSlider.TicksBelow)
        self.setFocusPolicy(Qt.StrongFocus)
        layout.addWidget(self)
        ends=row(layout)
        self.left=label(ends,left,"soft")
        ends.addStretch()
        self.right=label(ends,right,"soft")
        self.sliderPressed.connect(self.begin)
        self.sliderMoved.connect(self.preview)
        self.sliderReleased.connect(self.release)
        self.valueChanged.connect(self.step)

    def sync(self,value):
        if self.isSliderDown():return
        with QSignalBlocker(self):
            self.setValue(min(range(len(self.steps)),key=lambda i:abs(log10(self.steps[i])-log10(value))))
        self.setToolTip("快速設定："+"、".join(f"{v:,}" for v in self.steps)+"。精確值請在數字欄輸入。")

    def begin(self):
        self.owner.start(self)

    def preview(self,i):
        self.owner.move(self,self.steps[i])

    def release(self):
        self.owner.end(self,self.steps[self.sliderPosition()])

    def step(self,i):
        if self.owner.drag is not self:
            self.owner.commit(self,self.steps[i])

    def keyPressEvent(self,e):
        if e.key()==Qt.Key_Escape and self.owner.drag is self:
            self.owner.cancel()
            e.accept()
        else:super().keyPressEvent(e)

    def wheelEvent(self,e):
        e.ignore()


class Tune:
    def __init__(self,modules,base,smooth):
        self.m=modules
        self.w=w=modules.viewer
        self.drag=self.job=self.next=None
        self.token=0
        self.changed=False
        self.box=QWidget()
        stack=QVBoxLayout(self.box)
        stack.setContentsMargins(0,0,0,0)
        self.caption=label(stack,"","soft")
        self.plot=pg.PlotWidget(background="w")
        self.plot.setMaximumHeight(210)
        self.plot.setMinimumHeight(95)
        self.plot.setMouseEnabled(x=False,y=False)
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()
        self.plot.setLabel("left","Counts")
        stack.addWidget(self.plot)
        self.box.hide()
        w.chart_layout.insertWidget(w.chart_layout.indexOf(w.stack)+1,self.box,1)
        self.checks={}
        self.lam=Steps(self,base,"lam",[10**k for k in range(2,12)],"更貼近原始數據","較平緩")
        self.sg=Steps(self,smooth,"window",[5,7,11,15,21,31,51],"保留細節","更平滑")
        for layout,key,title in [(base,"lam","對照基線與扣後訊號"),(smooth,"window","對照平滑前後")]:
            check=self.checks[key]=QCheckBox(title)
            layout.addWidget(check)
            check.toggled.connect(lambda on,k=key:self.toggle(k,on))
        self.refresh=QTimer(modules,singleShot=True,interval=42)
        self.refresh.timeout.connect(self.launch)
        w.view.sigXRangeChanged.connect(lambda *_:self.range())

    def toggle(self,key,on):
        if on:
            for k,c in self.checks.items():
                if k!=key:
                    with QSignalBlocker(c):c.setChecked(False)
        self.show_current()

    def identity(self):
        w=self.w
        return w.session,w.generation,tuple(w.targets()),w.focus(),getattr(w,"active",None)

    def start(self,slider):
        self.drag=slider
        self.origin=self.identity()
        self.changed=False

    def move(self,slider,value):
        if self.drag is not slider:return
        if self.origin!=self.identity():
            self.cancel()
            return
        self.changed=True
        m=self.m
        field=self.w.lam if slider is self.lam else m.sg
        with QSignalBlocker(field):
            field.setSuffix("")
            field.setValue(value)
        self.token+=1
        self.next=None
        if slider is self.sg and not m.valid_window(value):
            self.box.hide()
            return
        i=self.reference()
        if i is None:return
        w=self.w
        self.next=(self.token,i,slider.key,w.draft.edit([i],**{slider.key:value}))
        if not self.refresh.isActive():self.refresh.start()
        if self.box.isHidden():self.draw(i,slider.key,w.results[i])
        self.caption.setText(f"試算樣品 {i+1}　·　放開套用至 {len(w.targets())} 筆，Esc 取消")

    def reference(self):
        w=self.w
        ids=w.targets()
        return w.focus() if w.focus() in ids else next(iter(ids),None)

    def launch(self):
        if not self.next or self.job:return
        token,i,key,state=self.next
        self.next=None
        w=self.w
        if not self.drag or self.origin!=self.identity():return
        job=self.job=PreviewJob(token,state,[(i,w.records[i][0],w.results[i])],self.m)
        def finished():
            self.job=None
            job.deleteLater()
            if self.drag and token==self.token and self.origin==self.identity():
                if i in job.changes:self.draw(i,key,job.changes[i])
                else:
                    self.box.hide()
                    if job.errors:self.w.status.setText("無法試算 · "+job.errors[0])
            if self.next:self.refresh.start()
        job.finished.connect(finished)
        job.start()

    def cancel(self):
        if not self.drag:return
        slider=self.drag
        with QSignalBlocker(slider):
            slider.setSliderPosition(slider.value())
            slider.setSliderDown(False)
        self.drag=self.next=None
        self.token+=1
        self.w.sync()
        self.w.status.setText("已取消試算，原設定不變")

    def end(self,slider,value):
        if self.drag is not slider:return
        commit=self.changed and self.origin==self.identity()
        # Qt emits valueChanged after sliderReleased when tracking is off.
        with QSignalBlocker(slider):slider.setValue(slider.sliderPosition())
        self.drag=self.next=None
        self.token+=1
        if commit:self.commit(slider,value)
        else:self.w.sync()

    def commit(self,slider,value):
        w=self.w
        if slider is self.sg and not self.m.valid_window(value):
            w.sync()
            return
        if any(getattr(w.draft.recipes[i],slider.key)!=value for i in w.targets()):
            w.change(**{slider.key:value})
        else:w.sync()

    def sync(self,recipes,sg):
        if self.drag:
            if self.identity()!=self.origin:self.cancel()
            return
        for widget in (self.sg,self.sg.left,self.sg.right):widget.setVisible(sg)
        self.sg.setEnabled(self.m.sg.isEnabled())
        self.checks["window"].setVisible(sg)
        self.lam.setEnabled(self.w.lam.isEnabled())
        if recipes:
            self.lam.sync(recipes[0].lam)
            self.sg.sync(recipes[0].window)
        self.show_current()

    def show_current(self):
        i=self.reference()
        key=next((k for k,c in self.checks.items() if c.isChecked() and c.isVisibleTo(self.m)),None)
        if i is None or not key or self.w.job or self.w.pending or i>=len(self.w.results):
            self.box.hide()
            return
        self.draw(i,key,self.w.results[i])

    def draw(self,i,key,r):
        w=self.w
        x,y=r.xy(w.records[i][0])
        x=x+w.display.shift(i)
        self.plot.clear()
        self.x=x
        self.ys=[]
        def trace(v,color,dash=False):
            self.ys.append(v)
            self.plot.plot(x,v,pen=pg.mkPen(color,width=1.6,style=Qt.DashLine if dash else Qt.SolidLine))
        if key=="window":
            trace(y,"#708399")
            if r.smoothed is not None:trace(r.smoothed,"#0768b5")
            title="灰：原始　藍：平滑後"
        else:
            trace(y if r.smoothed is None else r.smoothed,"#0768b5")
            if r.baseline is not None:
                trace(r.baseline,"#d04417",True)
                trace(r.intensity,"#008572")
            title="藍：扣除前　紅虛線：基線　綠：扣除後"
        self.caption.setText(f"樣品 {i+1}　{title}"+("　·　試算中，Esc 取消" if self.drag else ""))
        self.box.show()
        self.range()

    def range(self):
        if self.box.isHidden() or not hasattr(self,"x"):return
        lo,hi=self.w.view.viewRange()[0]
        self.plot.setXRange(lo,hi,padding=0)
        a,b=self.x.searchsorted([lo,hi])
        if b>a:
            self.plot.setYRange(min(float(v[a:b].min()) for v in self.ys),
                                max(float(v[a:b].max()) for v in self.ys),padding=.06)

    def close(self):
        self.next=self.drag=None
        self.refresh.stop()
        if self.job:
            self.job.stop.set()
            self.job.wait()
