"""Direct manipulation in print coordinates. The source spectra stay immutable."""
from copy import deepcopy
import numpy as np
from PySide6.QtCore import Qt,QRect,QPoint
from PySide6.QtGui import QImage,QPixmap,QPainter,QPen,QColor
from PySide6.QtWidgets import QLabel,QMenu,QInputDialog


class Proof(QLabel):
    def __init__(self,studio):
        super().__init__()
        self.studio=studio
        self.selected=set()
        self.peak_selection=None
        self.clipboard=[]
        self.space=False
        self.editor=None
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(320,260)
        self.setStyleSheet("background:#e5ebf2")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.drag=self.hover=self.rubber=None
        self.ghost=None
        self.handle=None
        self.hover_kind=None
        self.history=[]
        self.future=[]
        self.valid=False

    def show_figure(self,fig):
        self.ghost=None
        current=self.state()
        before=getattr(self,"last_preview",None)
        if before and not getattr(self,"explicit",False) and before[-3:]!=current[-3:]:
            self.history=(self.history+[before])[-60:]
            self.future.clear()
        self.explicit=False
        self.last_preview=current
        self.peak_selection=None
        self.fig=fig
        if self.studio.active_panel and self.active_axes() is fig.axes[0]:
            self.studio.active_panel=None
            self.studio.update_panel(fig.axes[0])
            self.studio.refresh_objects()
        self.valid=True
        self.drag=self.hover=self.rubber=None
        self.frame()

    def frame(self):
        c=self.fig.canvas
        self.original=QPixmap.fromImage(QImage(c.buffer_rgba(),*c.get_width_height(),QImage.Format_RGBA8888).copy())
        self.scale()

    def scale(self):
        if hasattr(self,"original"):
            self.setPixmap(self.original.scaled(self.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))

    def resizeEvent(self,e):
        super().resizeEvent(e)
        self.scale()

    def position(self,e):
        p=e.position()
        pix=self.pixmap()
        return np.array([.5+(p.x()-self.width()/2)/pix.width(),.5-(p.y()-self.height()/2)/pix.height()])*self.fig.bbox.size

    def pixel(self,xy):
        x,y=xy/self.fig.bbox.size-.5
        return QPoint(round(self.width()/2+x*self.pixmap().width()),round(self.height()/2-y*self.pixmap().height()))

    def paintEvent(self,event):
        super().paintEvent(event)
        if self.ghost is not None and self.valid and self.studio.direct:
            self.paint_ghost()
        if self.valid and self.selected and not self.drag:
            p=QPainter(self)
            p.setPen(QPen(QColor("#136fd1"),1,Qt.DashLine))
            for i in self.selected:
                if i<len(self.active_axes().notes) and self.active_axes().notes[i]:
                    p.drawRect(self.note_box(i))
                    ax=self.active_axes()
                    for q in self.handles(ax,ax.paper["objects"][i]):
                        p.setBrush(QColor("white"))
                        p.drawEllipse(self.pixel(q),5,5)
                        p.setBrush(Qt.NoBrush)
            p.end()
        if self.valid and self.peak_selection and not self.drag:
            from matplotlib.text import Text
            ax,key=self.peak_selection
            box=Text.get_window_extent(ax.peaks[key][0],self.fig.canvas.get_renderer()).padded(4)
            p=QPainter(self)
            p.setPen(QPen(QColor("#087acd"),2,Qt.DashLine))
            p.drawRect(QRect(self.pixel(box.p0),self.pixel(box.p1)).normalized())
            p.end()
        if self.rubber or self.hover:
            p=QPainter(self)
            p.setPen(QPen(QColor("#087acd"),1,Qt.DashLine))
            if self.rubber:
                p.fillRect(self.rubber,QColor(32,138,231,32))
                p.drawRect(self.rubber)
            else:
                b=self.hover
                rect=QRect(self.pixel(b.p0),self.pixel(b.p1)).normalized()
                p.drawRect(rect)
                for c in (rect.topLeft(),rect.topRight(),rect.bottomLeft(),rect.bottomRight()) if self.hover_kind else ():
                    p.fillRect(c.x()-3,c.y()-3,6,6,QColor("#087acd"))
            p.end()

    def paint_ghost(self):
        s=self.studio
        ax=next((a for a in self.panels() if a.bbox.contains(*self.ghost)),self.active_axes())
        if not ax.bbox.contains(*self.ghost):
            return
        x,y=ax.transData.inverted().transform(self.ghost)
        kind=s.kind.currentText()
        if kind=="強度差":
            t=ax.shot.traces[min(len(ax.shot.traces)-1,s.other.currentIndex() if s.second else s.measure_series.currentIndex())]
            j=np.abs(t.x-x).argmin()
            x,y=t.x[j],t.shown[j]
        if kind=="峰距":
            t=s.local_trace()
            j=np.abs(t.x-x).argmin()
            x,y=t.x[j],t.shown[j]
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.setOpacity(.62)
            p.setPen(QPen(QColor(s.obj_color),2,Qt.DashLine))
            end=self.pixel(ax.transData.transform([x,y]))
            p.drawEllipse(end,4,4)
            if kind=="參考線":
                p.drawLine(end.x(),self.pixel(ax.bbox.p0).y(),end.x(),self.pixel(ax.bbox.p1).y())
            if kind=="文字":
                p.drawText(end,s.note.text() or "文字")
            elif s.second:
                try:
                    a,b=[float(f.text()) for f in s.coords[:2]]
                    if not np.isfinite([a,b]).all():
                        return
                except ValueError:
                    return
                start=self.pixel(ax.transData.transform([a,b]))
                if kind=="標示區間":
                    rect=QRect(QPoint(start.x(),self.pixel(ax.bbox.p0).y()),QPoint(end.x(),self.pixel(ax.bbox.p1).y())).normalized()
                    p.fillRect(rect,QColor(18,123,198,72))
                    p.drawRect(rect)
                else:
                    if kind=="強度差":
                        g=(start.x()+end.x())//2
                        p.drawLine(start,QPoint(g,start.y()))
                        p.drawLine(end,QPoint(g,end.y()))
                        start.setX(g)
                        end.setX(g)
                    if kind=="峰距":
                        level=self.pixel(self.ghost).y()
                        p.drawLine(end,QPoint(end.x(),level))
                        end.setY(level)
                        p.drawLine(start,QPoint(start.x(),end.y()))
                        start.setY(end.y())
                        p.drawText((start+end)/2+QPoint(-35,-8),f"ΔX {abs(a-x):.5g} cm⁻¹")
                    p.drawLine(start,end)
                    for tip,tail in ([(start,end),(end,start)] if kind=="峰距" else [(start,end)]):
                        d=tail-tip
                        d=d*(11/max(1,d.manhattanLength()))
                        for sign in (-1,1):
                            p.drawLine(tip,tip+d+QPoint(-d.y(),d.x())*(sign*.5))
            elif kind!="參考線":
                p.drawText(end+QPoint(7,-8),f"{kind}  {x:.6g}")
        finally:
            p.end()

    def corner(self,hit,pos):
        ax,kind,key,b=hit
        if kind not in ("legend","peak","note") or (kind=="note" and ax.paper["objects"][key]["kind"]!="文字"):
            return
        for x in (b.x0,b.x1):
            for y in (b.y0,b.y1):
                if (self.pixel([x,y])-self.pixel(pos)).manhattanLength()<=9:
                    return np.array([b.x0+b.x1-x,b.y0+b.y1-y])

    def handles(self,ax,o):
        if o["kind"]=="強度差":
            return ax.transData.transform([(o["x"],o["y"]),(o["a"],o["b"])])
        if o["kind"] not in ("箭頭","峰距"):
            return ()
        y=o["y"] if o["kind"]=="箭頭" else o["b"]
        return ax.transData.transform([(o["x"],y),(o["a"],o["b"])])

    def tolerance(self):
        return 10*self.fig.bbox.width/max(1,self.pixmap().width())

    def panels(self):
        for ax in self.fig.axes:
            if ax.get_visible():
                yield from reversed(ax.children_views)
                yield ax

    def active_axes(self):
        return next((ax for ax in self.panels() if ax.panel_id==self.studio.active_panel),self.fig.axes[0])

    def hit(self,pos):
        from matplotlib.text import Text
        from matplotlib.backend_bases import MouseEvent
        r=self.fig.canvas.get_renderer()
        for ax in self.panels():
            if hasattr(ax,"owner"):
                if not ax.bbox.padded(5).contains(*pos):
                    continue
                if not ax.bbox.padded(-5).contains(*pos) and not self.studio.direct:
                    return ax.owner,"inset",ax,ax.bbox.frozen()
            for i in reversed(range(len(ax.notes))):
                if not ax.notes[i]:
                    continue
                o=ax.paper["objects"][i]
                if not o.get("locked") and any(np.linalg.norm(q-pos)<self.tolerance() for q in self.handles(ax,o)):
                    return ax,"note",i,ax.notes[i][-1].get_window_extent(r)
            legend=ax.get_legend()
            if legend and legend.get_window_extent(r).padded(5).contains(*pos):
                return ax,"legend",None,legend.get_window_extent(r)
            for k,(t,_,_) in reversed(list(ax.peaks.items())):
                box=Text.get_window_extent(t,r)
                if box.padded(5).contains(*pos) or (
                        self.studio.pointer.currentIndex()!=5 and
                        np.linalg.norm(ax.transData.transform(t.xy)-pos)<self.tolerance()):
                    return ax,"peak",k,box
            for i,items in reversed(list(enumerate(ax.notes))):
                if ax.paper["objects"][i].get("locked"):
                    continue
                for t in reversed(items):
                    if ax.paper["objects"][i]["kind"]=="文字":
                        box=Text.get_window_extent(t,r)
                        if box.padded(5).contains(*pos):
                            return ax,"note",i,box
                    if t.contains(MouseEvent("motion_notify_event",self.fig.canvas,*pos))[0]:
                        return ax,"note",i,t.get_window_extent(r)
            for sub in reversed(ax.children_views):
                b=sub.connector.rectangle.get_window_extent(r)
                if b.padded(5).contains(*pos) and not b.padded(-6).contains(*pos):
                    return ax,"source",sub,b
            if ax.bbox.contains(*pos):
                return ax,"area",None,None
        return None

    def controls(self):
        from PySide6.QtWidgets import QComboBox,QCheckBox,QDoubleSpinBox
        s=self.studio
        pairs=[]
        for key,field in {**s.opts,**s.others}.items():
            name=("CurrentIndex" if isinstance(field,QComboBox) else
                  "Checked" if isinstance(field,QCheckBox) else
                  "Value" if isinstance(field,QDoubleSpinBox) else "Text")
            getter={"CurrentIndex":"currentIndex","Checked":"isChecked","Value":"value","Text":"text"}[name]
            pairs.append((key,name,getattr(field,getter)()))
        return pairs

    def state(self):
        s=self.studio
        return deepcopy((s.legend_size,s.labels,s.overrides,s.main_objects,s.peaks,s.hidden,s.active_panel,s.extras,s.child_id,s.anchor,s.loc.currentIndex(),
            [f.text() for f in s.inset_fields],[s.opts[k].value() for k in ("ix","iy","iw","ih")],
            s.opts["zoom"].isChecked(),s.opts["legend"].isChecked(),s.chart.bounds(),s.lines,self.controls()))

    def remember(self):
        self.explicit=True
        self.history=(self.history+[self.state()])[-60:]
        self.future.clear()

    def undo(self,redo=False):
        src,dst=(self.future,self.history) if redo else (self.history,self.future)
        if self.studio.timer.isActive():
            self.studio.preview()
            src,dst=(self.future,self.history) if redo else (self.history,self.future)
        if not src:
            return
        dst.append(self.state())
        s=self.studio
        self.explicit=True
        s.legend_size,s.labels,s.overrides,s.main_objects,s.peaks,s.hidden,s.active_panel,s.extras,s.child_id,s.anchor,i,vals,loc,on,legend,bounds,s.lines,controls=src.pop()
        from PySide6.QtCore import QSignalBlocker
        for key,name,value in controls:
            field=s.opts.get(key,s.others.get(key))
            with QSignalBlocker(field):
                getattr(field,"set"+name)(value)
        s.load_line(s.series.currentIndex())
        s.loc.setCurrentIndex(i)
        for f,v in zip(s.inset_fields,vals):
            f.setText(v)
        for k,v in zip(("ix","iy","iw","ih"),loc):
            s.opts[k].setValue(v)
        s.opts["zoom"].setChecked(on)
        s.opts["legend"].setChecked(legend)
        s.chart.plot.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
        s.refresh_objects()
        s.preview()
        if self.valid:
            s.update_panel(self.active_axes())

    def store(self,ax,**changes):
        s=self.studio
        if ax!=self.fig.axes[0]:
            s.overrides.setdefault(ax.panel_id,{}).update(changes)
            if "objects" in changes and ax==self.active_axes():
                s.refresh_objects()
            return
        for name in ("extras","child_id"):
            if name in changes:
                setattr(s,name,changes[name])
        if "legend_size" in changes:
            s.legend_size=changes["legend_size"]
        if "labels" in changes:
            s.labels=changes["labels"]
        if "loc" in changes:
            s.anchor=changes["loc"]
            s.loc.setCurrentIndex(s.locations.index(s.anchor) if s.anchor in s.locations else 5)
        if "columns" in changes:
            s.opts["columns"].setValue(changes["columns"])
        if "objects" in changes:
            s.main_objects=changes["objects"]
            s.refresh_objects()
        if "legend" in changes:
            s.opts["legend"].setChecked(changes["legend"])
        if "inset" in changes:
            vals=changes["inset"]
            s.opts["zoom"].setChecked(vals is not None)
            for f,v in zip(s.inset_fields,vals or []):
                f.setText(str(v))
        if "inset_pos" in changes:
            for k,v in zip(("ix","iy","iw","ih"),changes["inset_pos"]):
                s.opts[k].setValue(round(v*100,1))

    def labels(self,ax,keys,**updates):
        values=deepcopy(ax.paper.get("labels",{}))
        for key in keys:
            pref=values.setdefault(key,{})
            if updates.get("auto"):
                pref.pop("offset",None)
            pref.update(updates)
        self.store(ax,labels=values)

    def remove_peaks(self,ax,keys):
        keys=set(keys)
        s=self.studio
        chart=ax.shot.context["chart_id"]
        for key in keys:
            s.peaks[chart].pop(key,None)
        for panel in self.panels():
            if panel.shot.context["chart_id"]==chart:
                labels=deepcopy(panel.paper.get("labels",{}))
                for key in keys:
                    labels.pop(key,None)
                self.store(panel,labels=labels)
        self.peak_selection=None

    def delete_peaks(self,ax,keys):
        self.remember()
        self.remove_peaks(ax,keys)
        self.studio.preview()
        self.studio.hint.setText("已從本工作圖刪除峰標，Ctrl+Z 可復原")

    def mousePressEvent(self,e):
        if not self.valid:
            return
        pos=self.position(e)
        hit=self.hit(pos)
        if not hit:
            return
        ax,kind,key,box=hit
        if e.button()==Qt.RightButton and not self.studio.direct and not self.studio.target(ax):
            return
        self.peak_selection=None
        mode=self.studio.pointer.currentIndex()
        if e.button()==Qt.LeftButton and mode==7 and not self.space:
            if kind=="peak":
                self.delete_peaks(ax,[key])
            else:
                self.studio.hint.setText("請點峰標文字或圓點，Esc 結束")
            return
        if e.button()==Qt.LeftButton and (self.studio.direct or
                (self.studio.box_mode.isChecked() and mode!=6 and not (mode==5 and kind=="peak"))):
            kind,key,box="area",None,None
        self.setFocus()
        if e.button()==Qt.RightButton:
            if self.studio.direct or self.studio.second:
                self.studio.cancel_tool()
                return
            self.menu(e,ax,kind,key)
            return
        if e.button() not in (Qt.LeftButton,Qt.MiddleButton):
            return
        if self.studio.timer.isActive():
            self.studio.preview()
            if not self.valid:
                return
            hit=self.hit(self.position(e))
            if hit and kind=="area" and (self.studio.direct or (mode!=6 and self.studio.box_mode.isChecked())):
                hit=hit[0],"area",None,None
            if not hit or hit[1:3]!=(kind,key):
                return
            ax,kind,key,box=hit
        if not self.studio.target(ax):
            return
        if kind=="peak":
            self.peak_selection=(ax,key)
            self.studio.hint.setText("已選取峰標，Delete 移除，拖曳文字調整位置")
        if (self.space or (mode==6 and kind=="area") or e.button()==Qt.MiddleButton or
                (kind=="area" and not self.studio.direct and
                 (mode==5 or (mode==0 and hasattr(ax,"owner") and not e.modifiers()&Qt.ShiftModifier)))):
            self.selected.clear()
            self.peak_selection=None
            self.drag=(ax,"pan",None,None,pos)
            self.pan_limits=np.array([ax.get_xlim(),ax.get_ylim()])
            self.pan_scale=np.ptp(self.pan_limits,axis=1)/ax.bbox.size
            self.pan_mark=mode==5 and e.button()==Qt.LeftButton
            self.hover=None
            self.setCursor(Qt.ClosedHandCursor)
            return
        if kind=="note" and ax==self.active_axes():
            if e.modifiers()&(Qt.ControlModifier|Qt.ShiftModifier):
                self.select_set(self.selected.symmetric_difference(self.grouped({key})))
                return
            if key not in self.selected:
                self.selected=self.grouped({key})
        elif kind!="area":
            self.selected.clear()
        self.handle=self.corner((ax,kind,key,box),pos)
        self.ghost=None
        self.drag=(ax,kind,key,box,pos)
        self.hover=None
        self.background=None
        self.changes={}
        if kind=="note" and len(self.selected)>1 and ax==self.active_axes():
            self.handle=None
        if kind!="area":
            self.begin(ax,kind,key)
        self.update()

    def begin(self,ax,kind,key):
        if kind=="peak":
            artist=ax.peaks[key][0]
            self.origin=np.array(artist.get_position())
            self.moving=[artist]
        elif kind=="legend":
            self.moving=[ax.get_legend()]
        elif kind=="note":
            self.moving=ax.notes[key]
            if len(self.selected)>1:
                self.moving=[artist for i in self.selected for artist in ax.notes[i]]
        else:
            self.moving=[key,key.connector]
        c=self.fig.canvas
        c.restore_region(self.fig.backdrop)
        for item in self.fig.layers:
            if item not in self.moving:
                item.draw(c.get_renderer())
        if self.handle is not None:
            t=self.moving[0].get_texts()[0] if kind=="legend" else self.moving[-1]
            self.start_size=t.get_fontsize()
        self.background=c.copy_from_bbox(self.fig.bbox)

    def move(self,pos):
        ax,kind,key,box,start=self.drag
        delta=pos-start
        if kind=="pan":
            if np.linalg.norm(delta)>3:
                bounds=self.pan_limits-(delta*self.pan_scale)[:,None]
                ax.set_xlim(*bounds[0],emit=False)
                ax.set_ylim(*bounds[1],emit=False)
                self.fig.canvas.draw()
                self.frame()
            return
        if kind=="area":
            end=np.clip(pos,ax.bbox.p0,ax.bbox.p1)
            self.rubber=QRect(self.pixel(start),self.pixel(end)).normalized()
            self.update()
            return
        if self.background is None:
            self.begin(ax,kind,key)
        c=self.fig.canvas
        c.restore_region(self.background)
        trans=ax.transAxes.inverted()
        inv=ax.transData.inverted()
        item=self.moving[0]
        if kind=="note" and len(self.selected)>1:
            notes=deepcopy(ax.paper["objects"])
            dx,dy=inv.transform(pos)-inv.transform(start)
            for i in self.selected:
                o=notes[i]
                self.shift(o,dx,dy)
                self.position_artists(ax.notes[i],o)
            self.changes=dict(objects=notes)
        elif self.handle is not None:
            fixed=self.handle
            v=start-fixed
            ratio=np.dot(pos-fixed,v)/max(1,np.dot(v,v))
            size=round(float(np.clip(self.start_size*ratio,5,54)),1)
            if kind=="legend":
                from matplotlib.legend import Legend
                old=ax.get_legend()
                item=Legend(ax,old.legend_handles,[t.get_text() for t in old.get_texts()],
                    loc="lower left",fontsize=size,borderaxespad=0,
                    frameon=ax.paper.get("border",False),ncols=ax.paper.get("columns",1))
                for label,previous in zip(item.get_texts(),old.get_texts()):
                    label.set_family(previous.get_family())
                self.moving=[item]
            else:
                item.set_fontsize(size)
            from matplotlib.text import Text
            r=c.get_renderer()
            new=item.get_window_extent(r) if kind=="legend" else Text.get_window_extent(item,r)
            target=fixed-np.where(v<0,new.size,0)
            target=np.maximum(ax.bbox.p0,np.minimum(target,ax.bbox.p1-new.size))
            if kind=="legend":
                item.set_loc(tuple(trans.transform(target)))
                self.changes=dict(legend_size=size,loc=trans.transform(target+[0,new.height]).tolist())
            elif kind=="peak":
                off=(target+new.size/2-ax.transData.transform(item.xy))*72/self.fig.dpi
                item.set_position(off)
                self.changes=dict(size=size,offset=off.tolist())
            else:
                notes=deepcopy(ax.paper["objects"])
                xy=inv.transform(ax.transData.transform(item.get_position())+target-new.p0)
                item.xy=tuple(xy)
                item.set_position(xy)
                notes[key].update(size=size,x=float(xy[0]),y=float(xy[1]))
                self.changes=dict(objects=notes)
        elif kind in ("peak","legend"):
            pad=self.fig.dpi/24
            delta=np.clip(delta,ax.bbox.p0-box.p0+pad,ax.bbox.p1-box.p1-pad)
            if kind=="peak":
                offset=(self.origin+delta*72/self.fig.dpi).tolist()
                item.set_position(offset)
                self.changes=dict(offset=offset)
            else:
                loc=trans.transform(box.p0+delta).tolist()
                item.set_bbox_to_anchor(None)
                item.set_loc(tuple(loc))
                self.changes=dict(loc=[loc[0],float(trans.transform(box.p1+delta)[1])])
        elif kind=="note":
            notes=deepcopy(ax.paper["objects"])
            o=notes[key]
            dx,dy=inv.transform(pos)-inv.transform(start)
            t=self.moving[-1]
            a,b=o["a"],o["b"]
            x,y=o["x"],o["y"]
            name=o["kind"]
            if name=="強度差":
                from application.panels import intensity,sources
                dist=np.linalg.norm(self.handles(ax,o)-start,axis=1)
                if min(dist)<self.tolerance():
                    right=bool(np.argmin(dist))
                    tr=sources(ax.shot)[o["series2" if right else "series"]]
                    v=float(tr.x[np.abs(tr.x-inv.transform(pos)[0]).argmin()])
                    try:o.update(intensity(ax.shot,o["series"],o["series2"],v if not right or o["same"] else x,v if right else a,o["mode"],o["same"]))
                    except ValueError:return
                else:
                    o["guide"]+=dx
                    o["label_y"]+=dy
                self.position_artists(self.moving,o)
            elif name=="箭頭":
                if np.linalg.norm(start-ax.transData.transform((x,y)))<self.tolerance():
                    t.xy=(x+dx,y+dy)
                    o.update(x=x+dx,y=y+dy)
                else:
                    if np.linalg.norm(start-ax.transData.transform((a,b)))>=self.tolerance():
                        t.xy=(x+dx,y+dy)
                        o.update(x=x+dx,y=y+dy)
                    t.set_position((a+dx,b+dy))
                    o.update(a=a+dx,b=b+dy)
            elif name in ("峰距","標示區間"):
                near=np.argmin(abs(ax.transData.transform([(x,b),(a,b)])[:,0]-start[0]))
                edge=min(abs(ax.transData.transform([(x,b),(a,b)])[:,0]-start[0]))<self.tolerance()
                if edge:
                    if near: a+=dx
                    else: x+=dx
                elif name!="峰距":
                    x+=dx
                    a+=dx
                if name=="峰距" and edge:
                    if ax==self.active_axes():
                        trace=next((t for t in ax.shot.traces if ax.shot.context["ids"][t.number-1]==o.get("series")),None)
                        if trace is not None:
                            j=np.abs(trace.x-(a if near else x)).argmin()
                            if near:
                                a,o["end_y"]=float(trace.x[j]),float(trace.shown[j])
                            else:
                                x,y=float(trace.x[j]),float(trace.shown[j])
                    dy=0
                o.update(x=x,a=a,y=y+dy,b=b+dy)
                if name=="峰距":
                    item=self.moving[-2]
                    item.xy=(x,b+dy)
                    item.set_position((a,b+dy))
                    o["y"]=y
                    self.moving[0].set_data([x,x],[y,b+dy])
                    self.moving[1].set_data([a,a],[o.get("end_y",b),b+dy])
                    if not o["text"]:
                        t.set_text(f"ΔX = {abs(a-x):.4g} cm⁻¹")
                else:
                    item.set_x(x)
                    item.set_width(a-x)
                t.set_position(((x+a)/2,(b if name=="峰距" else y)+dy))
            else:
                o.update(x=x+dx,y=y+dy)
                if name=="參考線":
                    item.set_xdata([x+dx]*2)
                else:
                    t.xy=(x+dx,y+dy)
                t.set_position((x+dx,y+dy))
            self.changes=dict(objects=notes)
        else:
            lo,hi=box.p0.copy(),box.p1.copy()
            left,right=abs(start-lo)<10,abs(start-hi)<10
            if any(left|right) and (kind!="inset" or all(left|right)):
                gap=25 if kind=="inset" else 5
                lo=np.where(left,np.clip(lo+delta,ax.bbox.p0,hi-gap),lo)
                hi=np.where(right,np.clip(hi+delta,lo+gap,ax.bbox.p1),hi)
            else:
                d=np.clip(delta,ax.bbox.p0-lo,ax.bbox.p1-hi)
                lo+=d
                hi+=d
            if kind=="inset":
                l,b=trans.transform(lo)
                w,h=np.maximum(.1,trans.transform(hi)-[l,b])
                loc=[min(l,1-w),min(b,1-h),w,h]
                from matplotlib.transforms import Bbox
                item.set_axes_locator(None)
                item.set_position(Bbox.from_extents(*lo,*hi).transformed(self.fig.transFigure.inverted()))
                self.changes=dict(inset_pos=list(map(float,loc)))
            else:
                x,y=inv.transform(lo)
                a,b=inv.transform(hi)
                item.set_xlim(x,a)
                item.set_ylim(y,b)
                self.changes=dict(inset=[x,a,y,b])
        for artist in self.moving:
            if artist in ax.children_views:
                # Keep the trace and frame live, typeset ticks on release.
                artist.patch.draw(c.get_renderer())
                for line in artist.lines:
                    line.draw(c.get_renderer())
                for spine in artist.spines.values():
                    spine.draw(c.get_renderer())
            else:
                artist.draw(c.get_renderer())
        self.frame()

    def mouseMoveEvent(self,e):
        if not self.valid:
            return
        pos=self.position(e)
        if self.drag:
            self.move(pos)
            return
        hit=self.hit(pos)
        self.ghost=pos if self.studio.direct else None
        self.hover=hit[3] if hit and not self.studio.direct else None
        self.hover_kind=hit and (hit[1] in ("peak","legend","inset","source") or
            (hit[1]=="note" and hit[0].paper["objects"][hit[2]]["kind"]=="文字"))
        corner=self.corner(hit,pos) if hit and self.hover else None
        hand=hit and hit[1]=="area" and not self.studio.direct and (
            self.studio.pointer.currentIndex()==6 or
            (self.studio.pointer.currentIndex()==0 and hasattr(hit[0],"owner")))
        self.setCursor(Qt.OpenHandCursor if hand else Qt.SizeFDiagCursor if corner is not None else
            Qt.SizeAllCursor if self.hover and not self.studio.box_mode.isChecked() else Qt.CrossCursor)
        self.update()

    def detail(self,ax,child,**changes):
        if child.spec["id"]==ax.paper.get("child_id","detail"):
            self.store(ax,**changes)
        else:
            specs=deepcopy(ax.paper["extras"])
            row=next(r for r in specs if r["id"]==child.spec["id"])
            if "inset_pos" in changes:
                row["pos"]=changes["inset_pos"]
            if "inset" in changes:
                if changes["inset"] is None:
                    specs.remove(row)
                else:
                    row["bounds"]=changes["inset"]
            self.store(ax,extras=specs)

    def insert_detail(self,ax,bounds):
        from uuid import uuid4
        ax=getattr(ax,"owner",ax)
        specs=deepcopy(ax.paper.get("extras",[]))
        if ax.paper.get("inset"):
            specs.append(dict(id=ax.paper.get("child_id","detail"),bounds=ax.paper["inset"],pos=ax.paper["inset_pos"]))
        x,y=((.54,.54),(.08,.54),(.54,.08),(.08,.08))[len(specs)%4]
        self.store(ax,extras=specs,child_id=uuid4().hex,inset=bounds,inset_pos=[x,y,.4,.4])

    def mouseReleaseEvent(self,e):
        if not self.drag:
            return
        ax,kind,key,box,start=self.drag
        pos=self.position(e)
        s=self.studio
        if np.linalg.norm(pos-start)>3:
            self.move(pos)
        self.drag=self.rubber=None
        self.update()
        selection=self.selected.copy()
        if kind=="pan":
            self.setCursor(Qt.OpenHandCursor if s.pointer.currentIndex()==6 else Qt.ArrowCursor)
            if np.linalg.norm(pos-start)>3:
                bounds=(self.pan_limits-((pos-start)*self.pan_scale)[:,None]).tolist()
                self.remember()
                if hasattr(ax,"owner"):
                    self.detail(ax.owner,ax,inset=[*bounds[0],*bounds[1]])
                elif ax is self.fig.axes[0]:
                    s.chart.plot.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
                else:
                    self.store(ax,panel_bounds=bounds)
                s.preview()
                if s.proof.valid:
                    s.update_panel(self.active_axes())
                return
            if not self.pan_mark:
                s.preview()
                return
            kind="area"
        if kind=="area":
            end=np.clip(pos,ax.bbox.p0,ax.bbox.p1)
            if s.pointer.currentIndex()==5:
                from application.panels import nearest
                best=nearest(ax.shot,start,ax.transData.transform)
                if best is None or best[0]>self.tolerance()*2:
                    s.hint.setText("請靠近曲線點選")
                    return
                _,uid,trace,index=best
                from application.marks import locate
                chart=ax.shot.context["chart_id"]
                key,mark=locate(s.pages[chart],ax.shot,trace,index)
                previous=s.peaks[chart].get(key)
                if previous and previous.version==mark.version and key in ax.peaks:
                    self.peak_selection=(ax,key)
                    self.update()
                    s.hint.setText("此測點已有峰標，已選取。Delete 刪除，右鍵可只在這個面板隱藏")
                    return
                self.remember()
                s.hidden[chart]=False
                if not previous or previous.version!=mark.version:
                    s.peaks[chart][key]=mark
                self.labels(ax,[key],hidden=False)
                s.opts["marks"].setChecked(True)
                s.preview()
                s.hint.setText(f"{trace.name} · {trace.x[index]:.7g} cm⁻¹　繼續點選，Esc 結束")
                return
            if min(abs(end-start))>5:
                bounds=np.sort(ax.transData.inverted().transform([start,end]),axis=0).T.tolist()
                if s.pointer.currentIndex():
                    mode=s.pointer.currentIndex()
                    s.cancel_tool()
                    if mode==4:
                        self.region(ax,bounds,e)
                    elif mode==2:
                        self.remember()
                        self.insert_detail(ax,[*bounds[0],*bounds[1]])
                        s.preview()
                    elif ax!=self.fig.axes[0]:
                        if mode==3:
                            s.hint.setText("請在主圖建立區段圖")
                            return
                        self.remember()
                        if hasattr(ax,"owner"):
                            self.detail(ax.owner,ax,inset=[*bounds[0],*bounds[1]])
                        else:
                            self.store(ax,panel_bounds=bounds)
                        s.arm_pointer(6)
                    else:
                        self.remember()
                        s.chart.plot.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
                        if mode==3:
                            s.done(2)
                        else:
                            s.arm_pointer(6)
                elif ax==self.active_axes() and not s.direct:
                    rect=QRect(self.pixel(start),self.pixel(end)).normalized()
                    ids={i for i,o in enumerate(s.objects) if not o.get("locked") and self.note_box(i).intersects(rect)}
                    if e.modifiers()&(Qt.ControlModifier|Qt.ShiftModifier):
                        ids.update(selection)
                    self.select_set(self.grouped(ids))
            elif ax==self.active_axes():
                if s.direct:
                    s.pick_object(*ax.transData.inverted().transform(start))
                else:
                    self.select_set(set())
        elif not self.changes:
            if kind=="note" and ax==self.active_axes():
                self.select_set(selection)
            self.fig.canvas.draw()
            self.moving=self.background=None
        elif self.changes:
            self.remember()
            if kind=="peak":
                self.labels(ax,[key],**self.changes)
            elif kind in ("inset","source"):
                self.detail(ax,key,**self.changes)
            else:
                self.store(ax,**self.changes)
            self.moving=self.background=None
            if kind=="note" and ax==self.active_axes() and s.tabs.currentIndex()==3:
                s.select_note(key)
            s.preview()
            if kind=="note" and selection:
                self.select_set(selection)

    def region(self,ax,bounds,e):
        s=self.studio
        (x,a),(y,b)=bounds
        keys=[k for k,(t,_,_) in ax.peaks.items() if x<=t.xy[0]<=a and y<=t.xy[1]<=b]
        menu=QMenu(self)
        zoom=fork=None
        if ax==self.fig.axes[0]:
            zoom=menu.addAction("放大查看")
            fork=menu.addAction("建立區段圖")
        inset=menu.addAction("插入放大圖")
        remove=auto=size=None
        if keys:
            remove=menu.addAction(f"移除框內 {len(keys)} 個峰標")
            auto=menu.addAction("框內峰標自動排列")
            size=menu.addAction("框內峰標字級…")
        act=menu.exec(e.globalPosition().toPoint())
        if not act:
            return
        if act==size:
            val,ok=QInputDialog.getDouble(self,"峰標","字級 pt",10,5,32,1)
            if not ok:
                return
        self.remember()
        if act in (zoom,fork):
            s.chart.plot.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
            if act==fork:
                s.done(2)
                return
        elif act==remove:
            self.remove_peaks(ax,keys)
        elif act==inset:
            self.insert_detail(ax,[x,a,y,b])
        else:
            self.labels(ax,keys,**(dict(auto=True) if act==auto else dict(size=val)))
        s.preview()

    def menu(self,e,ax,kind,key):
        s=self.studio
        menu=QMenu(self)
        choices={}
        if kind=="legend":
            places=menu.addMenu("本格圖例位置")
            for i,loc in enumerate(s.locations):
                if loc:choices[places.addAction(s.loc.itemText(i))]=dict(loc=loc)
            cols=menu.addMenu("本格圖例欄數")
            for n in range(1,7):choices[cols.addAction(f"{n} 欄")]=dict(columns=n)
        if kind=="area":
            reset=menu.addAction("恢復本面板所有峰標與自動位置")
            add=menu.addAction("在此加文字…")
            show=menu.addAction("顯示本格圖例") if not ax.get_legend() else None
            act=menu.exec(e.globalPosition().toPoint())
            if not act:
                return
            if act==show:
                self.remember()
                self.store(ax,legend=True)
            elif act==add:
                text,ok=QInputDialog.getText(self,"文字","內容")
                if not ok or not text:
                    return
                x,y=ax.transData.inverted().transform(self.position(e))
                self.remember()
                from uuid import uuid4
                self.store(ax,objects=ax.paper.get("objects",[])+[dict(id=uuid4().hex,kind="文字",text=text,x=x,y=y,a=x,b=y,color="#184e74")])
            else:
                self.remember()
                self.store(ax,labels={})
        else:
            properties=menu.addAction("編輯共用標點…") if kind=="peak" else None
            auto=menu.addAction("恢復自動位置") if kind=="peak" else None
            hide=menu.addAction("只在此面板隱藏") if kind=="peak" else None
            delete=menu.addAction({"peak":"從工作圖刪除峰標","legend":"隱藏圖例","note":"刪除標註"}.get(kind,"移除插圖"))
            act=menu.exec(e.globalPosition().toPoint())
            if not act:
                return
            if act==properties:
                chart=ax.shot.context["chart_id"]
                m=s.peaks[chart][key]
                x=s.pages[chart].entries[m.row].spectrum.x_raw[m.index]
                updated=s.w.editor.properties(m,x,ax.peaks[key][0].get_color())
                if updated is not None:
                    self.remember()
                    s.peaks[chart][key]=updated
                    if updated.size!=m.size:
                        values=deepcopy(ax.paper.get("labels",{}))
                        values.get(key,{}).pop("size",None)
                        self.store(ax,labels=values)
                    s.preview()
                return
            self.remember()
            if kind=="peak":
                if act==hide:
                    self.labels(ax,[key],hidden=True)
                elif act==auto:
                    self.labels(ax,[key],auto=True)
                else:
                    self.remove_peaks(ax,[key])
            elif kind=="note":
                self.store(ax,objects=[o for i,o in enumerate(ax.paper["objects"]) if i!=key])
            elif kind=="legend":
                self.store(ax,**choices.get(act,dict(legend=False)))
            else:
                self.detail(ax,key,inset=None)
        s.preview()

    def mouseDoubleClickEvent(self,e):
        self.drag=None
        if not self.valid:
            return
        hit=self.hit(self.position(e))
        if not hit:
            return
        ax,kind,key,_=hit
        s=self.studio
        if kind=="legend" and ax==self.active_axes():
            for i,text in enumerate(ax.get_legend().get_texts()):
                if i<s.series.count() and text.get_window_extent().contains(*self.position(e)):
                    s.tabs.setCurrentIndex(1)
                    s.series.setCurrentIndex(i)
                    s.alias.setFocus()
                    s.alias.selectAll()
                    return
        if kind=="note" and ax==self.active_axes() and s.objects[key]["kind"]=="文字":
            o=s.objects[key]
            self.inline(o["x"],o["y"],key)
            return
        if kind in ("note","peak"):
            old=ax.peaks[key][0].get_text() if kind=="peak" else ax.paper["objects"][key]["text"]
            text,ok=QInputDialog.getText(self,"修改標註","顯示文字",text=old)
            if ok:
                if kind=="peak" and len(text.strip())>80:
                    s.hint.setText("峰標內容最多 80 字，本次未修改")
                    return
                self.remember()
                if kind=="peak":
                    from dataclasses import replace
                    table=s.peaks[ax.shot.context["chart_id"]]
                    table[key]=replace(table[key],note=text.strip()[:80],style="note" if text.strip() else "x",auto=False)
                    self.labels(ax,[key],text="")
                else:
                    notes=deepcopy(ax.paper["objects"])
                    notes[key]["text"]=text
                    self.store(ax,objects=notes)
                s.preview()

    def wheelEvent(self,e):
        if not self.valid or self.drag or self.studio.second or not e.angleDelta().y():
            return
        pos=self.position(e)
        ax=next((a for a in self.panels() if a.bbox.contains(*pos)),None)
        if ax is None:
            return
        center=ax.transData.inverted().transform(pos)[:,None]
        old=np.array([ax.get_xlim(),ax.get_ylim()])
        bounds=center+(old-center)*(.82**np.clip(e.angleDelta().y()/120,-3,3))
        if not np.isfinite(bounds).all() or np.any(np.ptp(bounds,axis=1)<1e-10):
            return
        if not any(np.any((t.x>=bounds[0,0])&(t.x<=bounds[0,1])) for t in ax.shot.traces):
            return
        self.remember()
        if hasattr(ax,"owner"):
            self.detail(ax.owner,ax,inset=bounds.ravel().tolist())
        elif ax is self.fig.axes[0]:
            self.studio.chart.plot.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
        else:
            self.store(ax,panel_bounds=bounds.tolist())
        self.studio.preview()
        e.accept()

    def keyReleaseEvent(self,e):
        if e.key()==Qt.Key_Space:
            self.space=False
            self.unsetCursor()
        else:
            super().keyReleaseEvent(e)

    def focusOutEvent(self,e):
        self.space=False
        super().focusOutEvent(e)

    def keyPressEvent(self,e):
        keys={Qt.Key_Left:(-1,0),Qt.Key_Right:(1,0),Qt.Key_Up:(0,1),Qt.Key_Down:(0,-1)}
        if e.key()==Qt.Key_Space:
            self.space=True
            self.setCursor(Qt.OpenHandCursor)
        elif not self.drag and e.modifiers()&Qt.ControlModifier and e.key()==Qt.Key_D and self.selected:
            self.batch("copy")
            self.batch("paste")
        elif not self.drag and self.peak_selection and e.key()==Qt.Key_Delete:
            ax,key=self.peak_selection
            self.delete_peaks(ax,[key])
        elif not self.drag and self.selected and e.key()==Qt.Key_Delete:
            self.batch("delete")
        elif not self.drag and self.selected and e.key() in keys:
            self.batch("move",*keys[e.key()])
        elif not self.drag and e.modifiers()&Qt.ControlModifier and e.key() in (Qt.Key_C,Qt.Key_V):
            self.batch("copy" if e.key()==Qt.Key_C else "paste")
        elif e.key()==Qt.Key_Escape and self.drag:
            self.drag=self.rubber=self.moving=self.background=None
            self.studio.cancel_tool()
            self.studio.preview()
        elif e.key()==Qt.Key_Escape and (self.studio.direct or self.studio.box_mode.isChecked()):
            self.studio.cancel_tool()
            pass
            self.studio.hint.setText("已取消工具")
        elif e.key()==Qt.Key_Escape:
            self.peak_selection=None
            self.select_set(set())
        elif e.modifiers()&Qt.ControlModifier and e.key() in (Qt.Key_Z,Qt.Key_Y):
            self.undo(e.key()==Qt.Key_Y)
        else:
            super().keyPressEvent(e)

    def inline(self,x,y,index=None):
        from PySide6.QtWidgets import QLineEdit
        from PySide6.QtGui import QShortcut,QKeySequence
        s=self.studio
        f=QLineEdit(self)
        self.editor=f
        pt=self.pixel(self.active_axes().transData.transform([x,y]))
        f.setGeometry(max(0,min(pt.x(),self.width()-220)),max(0,min(pt.y()-25,self.height()-34)),220,34)
        f.setPlaceholderText("輸入文字，Enter 完成")
        if index is not None:
            f.setText(s.objects[index]["text"])
            f.selectAll()
        def finish(cancel=False):
            if self.editor!=f:
                return
            self.editor=None
            text=f.text()
            f.hide()
            f.deleteLater()
            if text.strip() and not cancel:
                if index is None:
                    s.note.setText(text)
                    s.add_object()
                    s.note.clear()
                else:
                    self.remember()
                    s.objects[index]["text"]=text
                    s.refresh_objects()
                    s.preview()
                self.select_set({index if index is not None else len(s.objects)-1})
            self.setFocus()
        f.editingFinished.connect(finish)
        esc=QShortcut(QKeySequence("Escape"),f)
        esc.activated.connect(lambda:finish(True))
        f.show()
        f.setFocus()

    def note_box(self,i):
        from matplotlib.transforms import Bbox
        ax=self.active_axes()
        boxes=[item.get_window_extent(self.fig.canvas.get_renderer()) for item in ax.notes[i]]
        if not boxes:
            return QRect()
        b=Bbox.union(boxes)
        return QRect(self.pixel(b.p0),self.pixel(b.p1)).normalized().adjusted(-4,-4,4,4)

    def grouped(self,ids):
        objects=self.studio.objects
        groups={objects[i].get("group") for i in ids if i<len(objects)}
        groups.discard(None)
        return ids.union(i for i,o in enumerate(objects) if o.get("group") in groups and not o.get("locked"))

    def select_set(self,ids):
        s=self.studio
        if ids:
            s.tabs.setCurrentIndex(3)
            s.select_note(min(ids))
            if len(ids)>1:
                s.hint.setText(f"已選 {len(ids)} 個標註 · 可拖移、對齊、複製或刪除")
        else:
            s.objectlist.setCurrentRow(-1)
        self.selected=set(ids)
        s.single_fields(len(ids)<=1)
        if not ids:
            s.note.clear()
            for field in s.coords:
                field.setText("0")
                field.setProperty("original",None)
        self.setFocus()
        self.update()

    @staticmethod
    def shift(o,dx,dy):
        if o["kind"]=="強度差":
            o["guide"]+=dx
            o["label_y"]+=dy
            return
        if o["kind"]=="峰距":
            o["b"]+=dy
            return
        o["x"]+=dx
        o["y"]+=dy
        o["a"]+=dx
        o["b"]+=dy

    @staticmethod
    def position_artists(items,o):
        x,y,a,b=o["x"],o["y"],o["a"],o["b"]
        text=items[-1]
        if o["kind"]=="強度差":
            g=o["guide"]
            items[0].set_data([x,g],[y,y])
            items[1].set_data([a,g],[b,b])
            items[-2].xy=(g,y)
            items[-2].set_position((g,b))
            items[2].set_data([g,g],[(y+b)/2,o["label_y"]])
            text.set_position((g,o["label_y"]))
            text.set_text(o["text"] or o["caption"])
        elif o["kind"]=="峰距":
            items[0].set_data([x,x],[y,b])
            items[1].set_data([a,a],[o.get("end_y",o["y"]),b])
            items[-2].xy=(x,b)
            items[-2].set_position((a,b))
            text.set_position(((x+a)/2,b))
        elif o["kind"]=="標示區間":
            items[0].set_x(x)
            text.set_position(((x+a)/2,y))
        elif o["kind"]=="參考線":
            items[0].set_xdata([x,x])
            text.set_position((x,y))
        else:
            text.xy=(x,y)
            text.set_position((a,b) if o["kind"]=="箭頭" else (x,y))

    def batch(self,cmd,dx=0,dy=0):
        from uuid import uuid4
        s=self.studio
        ids=sorted(i for i in self.selected if i<len(s.objects) and not s.objects[i].get("locked"))
        if not self.valid or not ids and cmd!="paste":
            return
        if cmd=="copy":
            self.clipboard=[deepcopy(s.objects[i]) for i in ids]
            return
        if cmd=="paste" and not self.clipboard:
            return
        self.remember()
        scale=1/self.active_axes().transData.get_matrix().diagonal()[:2]*self.fig.bbox.size/[self.pixmap().width(),self.pixmap().height()]
        if cmd=="delete":
            for i in reversed(ids):
                s.objects.pop(i)
            ids=[]
        elif cmd=="paste":
            ids=[]
            for obj in deepcopy(self.clipboard):
                self.shift(obj,10*scale[0],-10*scale[1])
                obj.pop("group",None)
                obj["id"]=uuid4().hex
                ids.append(len(s.objects))
                s.objects.append(obj)
        else:
            group=uuid4().hex
            rects={i:self.note_box(i) for i in ids}
            xs=sorted(ids,key=lambda i:rects[i].center().x())
            points=np.linspace(rects[xs[0]].center().x(),rects[xs[-1]].center().x(),len(ids))
            for i in ids:
                obj=s.objects[i]
                if cmd=="group":
                    obj["group"]=group
                elif cmd=="ungroup":
                    obj.pop("group",None)
                elif cmd=="move":
                    self.shift(obj,dx*scale[0],dy*scale[1])
                elif cmd=="left":
                    self.shift(obj,(min(r.left() for r in rects.values())-rects[i].left())*scale[0],0)
                elif cmd=="top":
                    self.shift(obj,0,(rects[i].top()-min(r.top() for r in rects.values()))*scale[1])
                elif cmd=="space":
                    self.shift(obj,(points[xs.index(i)]-rects[i].center().x())*scale[0],0)
        s.refresh_objects()
        s.preview()
        self.select_set(ids)
