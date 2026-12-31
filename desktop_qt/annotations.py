"""Labels refer to a measurement index, independent of zoom or display transforms."""
from dataclasses import dataclass, replace, asdict
from math import isfinite
from collections import defaultdict

import numpy as np
from PySide6.QtCore import Qt,QEvent,QPointF,QRectF
from PySide6.QtGui import QColor,QPainter,QPen,QFont,QFontMetricsF
from PySide6.QtWidgets import (QWidget,QHBoxLayout,QMenu,QLineEdit,QFormLayout,
    QComboBox,QSpinBox,QCheckBox,QColorDialog,QMessageBox)
from .window import button,label,row


from application.marks import Mark, describe, anchor

def read_marks(project):
    result={}
    for data in project.view.get("marks",[]):
        m=Mark(**data)
        if not (type(m.row) is int and 0<=m.row<len(project.entries)
                and type(m.index) is int and 0<=m.index<len(project.entries[m.row].spectrum.x_raw)
                and m.style in ("x","xy","y","note") and type(m.size) is int and 9<=m.size<=28
                and type(m.digits) is int and 0<=m.digits<=6
                and isinstance(m.stage,str) and isinstance(m.version,str) and isinstance(m.note,str) and len(m.note)<=80
                and isinstance(m.color,str) and (not m.color or QColor.isValidColorName(m.color))
                and type(m.line) is bool and type(m.auto) is bool
                and ((m.dx is None and m.dy is None) or all(
                    type(v) in (int,float) and isfinite(v) and abs(v)<=10000 for v in (m.dx,m.dy)))):
            raise ValueError("標點設定無效")
        result[m.key()]=m
    return result


def visible(m,bounds):
    return bounds[0][0]<=m["x"]<=bounds[0][1] and bounds[1][0]<=m["y"]<=bounds[1][1]


def draw_labels(p,rect,bounds,marks,scale=1.):
    """Use a single layout for live plots and high-resolution PNGs."""
    hits={}
    (x1,x2),(y1,y2)=bounds
    if x1>=x2 or y1>=y2 or rect.width()<25 or rect.height()<25:
        return hits
    area=rect.adjusted(2,2,-2,-2)
    p.save()
    try:
        p.setClipRect(rect)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        used=[]
        cards=[]
        for m in sorted(marks,key=lambda a:(a["dx"] is None,a["x"])):
            if not visible(m,bounds):
                continue
            anchor=QPointF(rect.left()+(m["x"]-x1)*rect.width()/(x2-x1),
                           rect.bottom()-(m["y"]-y1)*rect.height()/(y2-y1))
            font=QFont("Microsoft JhengHei UI")
            font.setPixelSize(round(m["size"]*scale))
            font.setBold(True)
            fm=QFontMetricsF(font)
            text=fm.elidedText(m["text"],Qt.ElideRight,max(1.,area.width()-14*scale))
            width,height=fm.horizontalAdvance(text)+12*scale,fm.height()+5*scale
            if m["dx"] is not None:
                positions=[(m["dx"]*scale,m["dy"]*scale)]
            else:
                positions=[(dx*width,sign*(height*(.8+k)+10*scale))
                           for k in range(5) for sign in (-1,1) for dx in (0,1,-1,2,-2)]
            for dx,dy in positions:
                left=max(area.left(),min(area.right()-width,anchor.x()+dx-width/2))
                top=max(area.top(),min(area.bottom()-height,anchor.y()+dy-height/2))
                box=QRectF(left,top,width,height)
                if m["dx"] is not None or (not box.adjusted(-3,-3,3,3).contains(anchor)
                        and not any(box.intersects(other) for other in used)):
                    break
            used.append(box.adjusted(-2,-2,2,2))
            color=QColor(m["ink"])
            if m["line"]:
                p.setPen(QPen(color,1.2*scale))
                p.drawLine(anchor,box.center())
            cards.append((box,anchor,color,font,text))
            hits[(m["row"],m["index"])+((m["stage"],) if m.get("stage") else ())]=(box,anchor)
        for box,anchor,color,font,text in cards:
            p.setBrush(QColor(255,255,255,240))
            p.setPen(QPen(color,.9*scale))
            p.drawRoundedRect(box,4*scale,4*scale)
            p.setFont(font)
            p.setPen(color)
            p.drawText(box,Qt.AlignCenter,text)
            p.setPen(QPen(Qt.white,1.3*scale))
            p.setBrush(color)
            p.drawEllipse(anchor,4*scale,4*scale)
    finally:
        p.restore()
    return hits


def shot_marks(shot):
    return [m for t in shot.traces for m in (t.details or {}).get("annotations",[])]


class Layer(QWidget):
    def __init__(self,plot,source):
        super().__init__(plot.viewport())
        self.plot=plot
        self.source=source
        self.hits={}
        self.hover=None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setGeometry(self.parent().rect())
        self.parent().installEventFilter(self)
        plot.getViewBox().sigRangeChanged.connect(self.update_view)
        plot.getViewBox().sigResized.connect(self.update_view)
        self.show()

    def update_view(self,*_):
        self.update()

    def eventFilter(self,obj,event):
        if event.type()==QEvent.Resize:
            self.setGeometry(obj.rect())
        return False

    def paintEvent(self,event):
        vb=self.plot.getViewBox()
        p=QPainter(self)
        try:
            self.hits=draw_labels(p,vb.sceneBoundingRect(),vb.viewRange(),self.source())
            selected=self.hits.get(getattr(self,"selected_key",None))
            if selected:
                p.setPen(QPen(QColor("#136fd1"),1,Qt.DashLine))
                p.drawRect(selected[0].adjusted(-3,-3,3,3))
            if getattr(self,"box_start",None) is not None:
                p.fillRect(self.selection,QColor(18,125,214,36))
                p.setPen(QPen(QColor("#087acd"),1,Qt.DashLine))
                p.drawRect(self.selection)
            if self.hover is not None:
                p.setRenderHint(QPainter.Antialiasing)
                p.setBrush(QColor(255,255,255,190))
                p.setPen(QPen(QColor("#df600d"),2))
                p.drawEllipse(self.hover,5.,5.)
        finally:
            p.end()


class Editor(Layer):
    def __init__(self,w):
        self.w=w
        self.drag=None
        self.selected_key=None
        self.marks={}
        self.hidden=False
        super().__init__(w.plot,self.projected)
        self.press=None
        self.box_start=None
        self.box=button(w.plot_controls,"框選工具",self.arm_box)
        self.box.setCheckable(True)
        self.box.setToolTip("拖框建立區段圖、插入放大圖、放大或刪除框內標記")
        self.toggle=button(w.plot_controls,"標點",self.mode)
        self.toggle.setCheckable(True)
        self.toggle.setToolTip("點選曲線標峰，拖曳標籤調整位置，右鍵編輯")
        self.toggle.setStyleSheet("QPushButton:checked {background:#087d86;color:white}")
        self.bar=QWidget()
        tools=QHBoxLayout(self.bar)
        tools.setContentsMargins(0,0,0,0)
        tools.setSpacing(5)
        self.snap=QComboBox()
        self.snap.addItems(["吸附峰頂","任意資料點"])
        tools.addWidget(self.snap)
        button(tools,"自動尋峰",lambda:w.guard(w.peaks))
        self.delete_button=button(tools,"刪除標點",self.remove_current)
        self.hide_button=button(tools,"隱藏",self.visibility)
        button(tools,"清除此列",self.clear_row)
        self.done=button(tools,"完成",self.toggle.click,"primary")
        layout=w.stack.parentWidget().layout()
        layout.insertWidget(layout.indexOf(w.stack),self.bar)
        self.bar.hide()
        self.refresh()

    def refresh(self):
        self.delete_button.setEnabled(self.selected_key in self.marks and not self.hidden)
        self.hide_button.setText("顯示" if self.hidden else "隱藏")
        self.update()

    def arm_box(self,on):
        self.box_start=None
        if on:
            self.w.picker.stop()
            if self.toggle.isChecked():
                self.toggle.click()
            self.w.status.setText("拖出矩形後選擇動作，Esc 取消")
            self.plot.setFocus()
            self.parent().setCursor(Qt.CrossCursor)
        else:
            self.parent().unsetCursor()
        self.update()

    def box_action(self,pos):
        w=self.w
        lo=w.view.mapSceneToView(self.selection.topLeft())
        hi=w.view.mapSceneToView(self.selection.bottomRight())
        bounds=((lo.x(),hi.x()),(hi.y(),lo.y()))
        keys=[k for k,(_,p) in self.hits.items() if self.selection.contains(p)]
        menu=QMenu(w)
        zoom=menu.addAction("放大查看")
        fork=menu.addAction("建立區段圖")
        inset=menu.addAction("插入放大圖…")
        delete=menu.addAction(f"刪除框內 {len(keys)} 個標記") if keys else None
        act=menu.exec(pos)
        menu.deleteLater()
        if not act:
            return
        if act==zoom:
            w.view.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
        elif act==fork:
            w.fork_region(bounds)
        elif act==inset:
            from .studio import Studio
            studio=Studio(w,True)
            try:
                studio.proof.remember()
                studio.proof.insert_detail(studio.proof.fig.axes[0],list(sum(bounds,())))
                studio.tabs.setCurrentIndex(4)
                studio.run()
            finally:
                studio.deleteLater()
        elif act==delete:
            self.commit({k:m for k,m in self.marks.items() if k not in keys})
            if not self.toggle.isChecked():
                self.toggle.click()

    def mode(self,checked):
        self.press=None
        if checked and self.box.isChecked():
            self.box.click()
        self.w.picker.stop()
        self.hover=None
        self.bar.setVisible(checked)
        if checked:
            self.w.status.setText("點曲線標點  ·  拖空白平移  ·  拖曳標籤移動  ·  右鍵編輯或刪除")
            self.plot.setFocus()
        else:
            self.drag=None
            self.w.status.setText("標點已保留在圖上，按儲存寫入專案")
        self.refresh()

    def visibility(self):
        self.hidden=not self.hidden
        self.w.changed()
        self.refresh()

    def commit(self,marks):
        if marks!=self.marks:
            self.w.journal.flush()
            removed=set(self.marks)-set(marks)
            if removed:
                ids=[item.uid for item in self.w.samples.rows]
                for key in removed:
                    m=self.marks[key]
                    tag=anchor(ids[m.row],m)
                    self.w.paper.get("labels",{}).pop(tag,None)
                    for panel,settings in self.w.paper.get("overrides",{}).items():
                        if panel.startswith(self.w.active+"/"):
                            settings.get("labels",{}).pop(tag,None)
            self.marks=marks
            self.w.changed()
        self.refresh()

    def undo(self):
        self.w.journal.step()

    def remove_current(self):
        if not self.hidden and self.selected_key in self.marks:
            self.commit({k:m for k,m in self.marks.items() if k!=self.selected_key})
            self.selected_key=None

    def clear_row(self):
        i=self.w.samples.currentRow()
        if not any(m.row==i for m in self.marks.values()):
            self.w.status.setText("目前這列沒有標點")
            return
        if QMessageBox.question(self.w,"清除標點",f"清除第 {i+1} 列全部標點？資料不會改變。",
                                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)==QMessageBox.Yes:
            self.commit({k:m for k,m in self.marks.items() if m.row!=i})

    def traces(self):
        w=self.w
        if len(w.results)!=len(w.records):
            return
        for i,(s,c) in enumerate(w.records):
            if c.isVisible() and c.xData is not None:
                yield (i,""),(c,w.results[i].recipe.retained(s.x_raw).start or 0,w.colors[i])
        for plot,line in getattr(getattr(w,"catalog",None),"lines",[]):
            if plot is w.plot and line.isVisible() and line.xData is not None:
                yield line.source_stage,(line,line.first,line.ink)

    @staticmethod
    def version(curve):
        from hashlib import sha256
        return sha256(curve.yData.tobytes()).hexdigest()

    def projected(self):
        if self.hidden:
            return []
        items=[]
        w=self.w
        curves=dict(self.traces())
        for m in self.marks.values():
            i=m.row
            if i>=len(w.results) or i>=len(w.records):
                continue
            s=w.records[i][0]
            if (i,m.stage) not in curves:
                continue
            curve,start,ink=curves[i,m.stage]
            if m.version and m.version!=self.version(curve):
                continue
            j=m.index-start
            if not 0<=j<len(curve.xData):
                continue
            x=float(curve.xData[j])
            y=float(curve.yData[j])
            raw=float(s.x_raw[m.index])
            items.append(describe(m,raw,x,y,ink))
        return items

    def nearest(self,pos,quiet=False,curve_only=False):
        """Find the trace in screen space, then optionally snap to its local maximum."""
        vb=self.plot.getViewBox()
        a=vb.mapSceneToView(pos)
        sx,sy=map(abs,vb.viewPixelSize())
        if min(sx,sy)<=0:
            return
        best=None
        node=self.w.catalog.currentItem() if hasattr(self.w,"catalog") else None
        preferred=(node.index,node.stage if node.stage and not node.latest else "") if node else (self.w.focus(),"")
        for (i,stage),(curve,first,_) in self.traces():
            if stage and (curve_only or stage not in ("cut","raw","despike","smooth","baseline","correct","clip")):
                continue
            if not curve.isVisible() or curve.xData is None:
                continue
            x,y=curve.xData,curve.yData
            left=x.searchsorted(a.x()-18*sx)
            right=x.searchsorted(a.x()+18*sx,side="right")
            if right<=left:
                continue
            dist=((x[left:right]-a.x())/sx)**2+((y[left:right]-a.y())/sy)**2
            j=int(np.argmin(dist))
            score=float(dist[j])
            if score<=18**2 and (best is None or score<best[0] or
                    (score==best[0] and (i,stage)==preferred)):
                best=(score,i,left+j,left,right,stage,curve,first)
        if best is None:
            return
        _,i,j,left,right,self.hit_stage,curve,self.first=best
        self.hit_curve=curve
        s=self.w.records[i][0]
        if curve_only:
            return i if best[0]<=9**2 else None
        if self.snap.currentIndex()==0:
            x,y=curve.xData,curve.yData
            candidates=np.arange(max(left,1),min(right,len(y)-1))
            peaks=candidates[(y[candidates]>y[candidates-1]) & (y[candidates]>=y[candidates+1])]
            if not len(peaks):
                if not quiet:
                    self.w.status.setText("附近沒有局部峰頂，請靠近峰頂或改選「任意資料點」")
                return
            distance=((x[peaks]-a.x())/sx)**2+((y[peaks]-a.y())/sy)**2
            j=int(peaks[np.argmin(distance)])
            if not vb.sceneBoundingRect().contains(vb.mapViewToScene(QPointF(float(x[j]),float(y[j])))):
                return
        return i,int(j)+self.first

    def place(self,pos):
        self.w.status.setText("請點在曲線附近，或放大後再點")
        key=self.nearest(pos)
        if key is None:
            return
        i,index=key
        self.w.samples.setCurrentRow(i)
        self.hidden=False
        mark=Mark(i,index,stage=self.hit_stage,version=self.version(self.hit_curve) if self.hit_stage else "")
        key=mark.key()
        self.selected_key=key
        if key in self.marks and self.marks[key].version==mark.version:
            self.refresh()
            self.w.status.setText("此點已有標籤，右鍵可以編輯")
            return
        self.commit({**self.marks,key:mark})
        self.w.status.setText(f"第 {i+1} 列  ·  原始 X {self.w.records[i][0].x_raw[index]:.7g} cm⁻¹  ·  拖曳標籤可移動")

    def edit(self,key):
        m=self.marks[key]
        changed=self.properties(m,self.w.records[m.row][0].x_raw[m.index],self.w.colors[m.row])
        if changed is not None:
            self.commit({**self.marks,key:changed})

    def properties(self,m,raw_x,curve_color):
        d,box=self.w.form("編輯標點")
        label(box,f"第 {m.row+1} 列  ·  原始 X {raw_x:.9g} cm⁻¹")
        form=QFormLayout()
        box.addLayout(form)
        note=QLineEdit(m.note)
        note.setMaxLength(80)
        note.setPlaceholderText("例如 A₁g 或基板")
        form.addRow("自訂文字",note)
        style=QComboBox()
        for code,title in (("x","原始 X"),("xy","原始 X、顯示 Y"),("y","顯示 Y"),("note","僅文字")):
            style.addItem(title,code)
        style.setCurrentIndex(style.findData(m.style))
        form.addRow("標示數值",style)
        digits=QSpinBox()
        digits.setRange(0,6)
        digits.setValue(m.digits)
        form.addRow("小數位",digits)
        size=QSpinBox()
        size.setRange(9,28)
        size.setValue(m.size)
        form.addRow("字級",size)
        line=QCheckBox("顯示指引線")
        line.setChecked(m.line)
        box.addWidget(line)
        ink=m.color
        def choose():
            nonlocal ink
            color=QColorDialog.getColor(QColor(ink or curve_color),d)
            if color.isValid():
                ink=color.name()
                color_button.setStyleSheet(f"color:{ink}")
        def reset():
            nonlocal ink
            ink=""
            color_button.setStyleSheet(f"color:{curve_color}")
        colors=row(box)
        color_button=button(colors,"選擇顏色",choose)
        color_button.setStyleSheet(f"color:{ink or curve_color}")
        button(colors,"跟隨曲線",reset)
        self.w.confirm(d,box,"套用")
        changed=None
        if d.exec():
            changed=replace(m,auto=False,note=note.text().strip(),style=style.currentData(),
                digits=digits.value(),size=size.value(),line=line.isChecked(),color=ink)
        d.deleteLater()
        return changed

    def context(self,key,where):
        menu=QMenu(self.w)
        menu.setStyleSheet(self.w.menu.styleSheet())
        edit=menu.addAction("編輯標點…")
        reset=menu.addAction("重設位置")
        remove=menu.addAction("刪除此標點")
        action=menu.exec(where)
        if action is edit:
            self.edit(key)
        elif action is reset:
            self.commit({**self.marks,key:replace(self.marks[key],dx=None,dy=None)})
        elif action is remove:
            self.commit({k:m for k,m in self.marks.items() if k!=key})
        menu.deleteLater()

    def eventFilter(self,obj,event):
        kind=event.type()
        if kind==QEvent.Leave and self.hover is not None:
            self.hover=None
            self.update()
        if kind==QEvent.Resize:
            return super().eventFilter(obj,event)
        if kind not in (QEvent.MouseButtonPress,QEvent.MouseButtonRelease,QEvent.MouseMove,
                        QEvent.MouseButtonDblClick,QEvent.KeyPress) or not hasattr(self,"toggle"):
            return False
        if self.box.isChecked():
            if self.w.picker.active or self.w.pending or self.w.job or self.w.writing:
                self.box.click()
            elif kind==QEvent.KeyPress:
                if event.key()==Qt.Key_Escape:
                    self.box.click()
                    return True
                return False
            else:
                r=self.w.view.sceneBoundingRect()
                p=event.position()
                if kind==QEvent.MouseButtonPress:
                    if event.button()==Qt.RightButton:
                        self.box.click()
                    elif r.contains(p):
                        self.box_start=p
                        self.selection=QRectF(p,p)
                elif self.box_start is not None:
                    self.selection=QRectF(self.box_start,p).normalized().intersected(r)
                    self.update()
                    if kind==QEvent.MouseButtonRelease:
                        self.box.click()
                        if min(self.selection.width(),self.selection.height())>=5:
                            pos=event.globalPosition().toPoint()
                            self.w.guard(lambda:self.box_action(pos))
                return True
        if self.w.picker.active or self.w.pending or self.w.job or self.w.writing:
            self.drag=self.press=None
            return False
        if kind==QEvent.KeyPress:
            if event.key()==Qt.Key_Escape and self.toggle.isChecked():
                self.toggle.click()
                return True
            return False
        pos=event.position()
        if self.press is not None and kind in (QEvent.MouseMove,QEvent.MouseButtonRelease):
            start,bounds=self.press
            delta=pos-start
            if delta.manhattanLength()>=5:
                self.panning=True
            if self.panning:
                r=self.w.view.sceneBoundingRect()
                dx=-delta.x()*(bounds[0][1]-bounds[0][0])/max(1,r.width())
                dy=delta.y()*(bounds[1][1]-bounds[1][0])/max(1,r.height())
                self.w.view.setRange(xRange=[v+dx for v in bounds[0]],yRange=[v+dy for v in bounds[1]],padding=0)
            if kind==QEvent.MouseButtonRelease:
                self.press=None
                if not self.panning:
                    self.place(start)
            return True
        if kind==QEvent.MouseMove and self.toggle.isChecked() and not self.drag:
            self.hover=None
            key=self.nearest(pos,quiet=True)
            if key:
                i,index=key
                s,c=self.w.records[i]
                c=self.hit_curve
                j=index-self.first
                self.hover=self.w.view.mapViewToScene(QPointF(float(c.xData[j]),float(c.yData[j])))
                self.w.status.setText(f"點一下標示第 {i+1} 列  ·  原始 X {s.x_raw[index]:.7g} cm⁻¹")
            self.update()
            return False
        if self.drag:
            key,start,center,anchor,previous=self.drag
            if key not in self.marks:
                self.drag=None
                return False
            delta=pos-start
            if delta.manhattanLength()>=2:
                offset=center+delta-anchor
                self.marks={**previous,key:replace(previous[key],auto=False,dx=offset.x(),dy=offset.y())}
                self.update()
            if kind==QEvent.MouseButtonRelease:
                self.drag=None
                after=self.marks
                self.marks=previous
                self.commit(after)
            return True
        if kind not in (QEvent.MouseButtonPress,QEvent.MouseButtonDblClick):
            return False
        for key,(box,anchor) in reversed(list(self.hits.items())):
            if key not in self.marks or self.hidden or not (box.contains(pos) or (anchor-pos).manhattanLength()<7):
                continue
            self.selected_key=key
            self.plot.setFocus()
            self.refresh()
            if event.button()==Qt.RightButton:
                self.context(key,event.globalPosition().toPoint())
            elif event.button()==Qt.LeftButton:
                if kind==QEvent.MouseButtonDblClick:
                    self.edit(key)
                else:
                    self.drag=key,pos,box.center(),anchor,self.marks
            return True
        self.selected_key=None
        self.refresh()
        if self.toggle.isChecked() and self.plot.getViewBox().sceneBoundingRect().contains(pos):
            if event.button()==Qt.RightButton:
                self.toggle.click()
            elif event.button()==Qt.LeftButton:
                self.hover=None
                self.press=pos,self.w.view.viewRange()
                self.panning=False
            return True
        return False


class Annotations:
    def capture(self):
        obj=super().capture()
        obj.view.update(marks=[asdict(m) for m in self.editor.marks.values()],marks_hidden=self.editor.hidden)
        return obj

    def validate_view(self,obj):
        super().validate_view(obj)
        read_marks(obj)

    def reset_session(self):
        self.editor.marks={}
        self.editor.selected_key=None
        self.editor.hidden=False
        self.editor.drag=None
        if self.editor.box.isChecked():
            self.editor.box.click()
        if self.editor.toggle.isChecked():
            self.editor.toggle.click()
        super().reset_session()
        self.editor.refresh()

    def restore(self,project):
        marks=read_marks(project)
        super().restore(project)
        self.editor.marks=marks
        self.editor.hidden=bool(project.view.get("marks_hidden",False))
        self.editor.refresh()

    def render(self,fit_y=True):
        super().render(fit_y)
        if hasattr(self,"editor"):
            self.editor.hover=None
            self.editor.update()

    def snapshot(self):
        shot=super().snapshot()
        by_row=defaultdict(list)
        for m in self.editor.projected():
            if not m.get("stage"):
                by_row[m["row"]].append(m)
        return replace(shot,traces=tuple(replace(t,details=dict(t.details,annotations=by_row[t.number-1]))
                                      for t in shot.traces))

    def remove_sample(self,index,confirmed=False):
        count=len(self.records)
        super().remove_sample(index,confirmed)
        if len(self.records)!=count and self.records:
            editor=self.editor
            editor.selected_key=None
            editor.marks={n.key():n for m in editor.marks.values() if m.row!=index
                          for n in [replace(m,row=m.row-int(m.row>index))]}
            editor.refresh()

    def peaks(self):
        from core.processing import detect_peaks
        from core.raman_config import PeakConfig
        from .picking import Chart
        i=self.focus()
        node=self.catalog.currentItem() if hasattr(self,"catalog") else None
        if node and node.stage and not node.latest:
            raise ValueError("自動尋峰使用最新處理結果。請選取最新曲線，或以標點工具直接點選歷程曲線。")
        if i<0 or self.inspect.isChecked() or self.raw.isChecked():
            raise ValueError("請回到處理圖並選取一條已勾選的光譜")
        r=self.results[i]
        s=self.records[i][0]
        x,_=r.xy(s)
        start=r.recipe.retained(s.x_raw).start or 0
        d,box=self.form(f"尋峰標點  ·  第 {i+1} 列  {s.metadata.display_name[:32]}")
        d.resize(760,560)
        chart=Chart(self,box,source=True)
        cfg=self.peak_defaults() if hasattr(self,"peak_defaults") else PeakConfig()
        limits=chart.limits[:]
        dots=chart.plot.plot([],[],pen=None,symbol="o",symbolSize=9,symbolBrush="#e35a17",symbolPen="w")
        summary=label(box,"","soft")
        controls=row(box)
        from PySide6.QtWidgets import QSlider
        from PySide6.QtCore import QSignalBlocker
        height_pct=self.number(controls,"高度門檻",0,100,6,.1)
        height_pct.setSuffix(" %")
        height_pct.setValue(cfg.height_fraction*100)
        height_pct.setObjectName("peak_percent")
        slide=QSlider(Qt.Horizontal)
        slide.setRange(0,1000)
        slide.setValue(round(height_pct.value()*10))
        controls.addWidget(slide,1)
        label(controls,"只留強峰")
        def show_height(value):
            with QSignalBlocker(slide):
                slide.setValue(round(value*10))
        height_pct.valueChanged.connect(show_height)
        slide.valueChanged.connect(lambda v:height_pct.setValue(v/10))
        controls=row(box)
        prominence=self.number(controls,"突出度比例",0,1,6,.001)
        prominence.setValue(cfg.prominence_fraction)
        distance=self.number(controls,"最小距離 cm⁻¹",.01,1e5,2,1)
        distance.setValue(cfg.minimum_distance_cm)
        label(controls,"最多標示")
        limit=QSpinBox()
        limit.setRange(1,100)
        limit.setValue(cfg.max_label_peaks)
        controls.addWidget(limit)
        label(box,"橘點為候選峰。套用只更新這列所選區間的自動標點，手動點會保留。")
        actions=row(box)
        table=button(actions,"匯出峰表…",lambda:d.done(2))
        button(actions,"取消",d.reject)
        apply=button(actions,"標到主圖",d.accept,"primary")
        indices=[]
        frame=None
        def preview(*_):
            nonlocal frame
            indices.clear()
            lo,hi=limits
            a=int(x.searchsorted(lo))
            b=int(x.searchsorted(hi,side="right"))
            frame=detect_peaks(x[a:b],r.intensity[a:b],replace(cfg,
                height_fraction=height_pct.value()/100,prominence_fraction=prominence.value(),minimum_distance_cm=distance.value(),
                max_label_peaks=limit.value()))
            for peak,height,_ in frame.itertuples(index=False,name=None):
                # Core reports rounded X. Recover the measurement index, including fine grids.
                left=max(a,int(x.searchsorted(peak-.000051)))
                right=min(b,int(x.searchsorted(peak+.000051,side="right")))
                hits=[k for k in range(left,right) if r.intensity[k]==height and k not in indices]
                if hits:
                    indices.append(min(hits,key=lambda k:abs(x[k]-peak)))
            dots.setData(x[indices],r.intensity[indices])
            summary.setText(f"高度 {height_pct.value():g}% · 計算範圍 {lo:.6g} – {hi:.6g} cm⁻¹    ·    {len(indices)} 個候選峰")
            table.setEnabled(bool(indices))
            apply.setEnabled(bool(indices))
        def select(pair):
            limits[:]=pair
            preview()
        chart.range_button(select,"只在選區尋峰")
        chart.full.clicked.connect(lambda:select((float(x[0]),float(x[-1]))))
        chart.current.clicked.connect(lambda:select(chart.limits))
        for control in (height_pct,prominence,distance,limit):
            control.valueChanged.connect(preview)
        preview()
        action=d.exec()
        d.deleteLater()
        if action==2:
            frame.columns=["X_cm-1","processed_counts","prominence"]
            self.write_table(frame,"peaks")
        elif action and indices:
            editor=self.editor
            marks={k:m for k,m in editor.marks.items() if m.row!=i or not m.auto
                   or not limits[0]<=s.x_raw[m.index]<=limits[1]}
            for j in indices:
                key=(i,start+j)
                marks.setdefault(key,editor.marks.get(key,Mark(*key,auto=True)))
            editor.hidden=False
            editor.commit(marks)
            if not editor.toggle.isChecked():
                editor.toggle.click()
            self.status.setText(f"第 {i+1} 列已標示 {len(indices)} 個峰  ·  可拖曳文字或右鍵編輯")
