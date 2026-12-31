"""Build print figures from immutable snapshots, never from screenshots."""
from dataclasses import replace
from io import BytesIO
import math
import numpy as np
from application.display import Display
from application.trial_export import Snapshot,Trace


def saved_shot(page):
    v=page.view
    opt=Display(**v["extra"])
    ids=[i for i,e in enumerate(page.entries) if e.checked]
    raw=v["mode"]!="preview"
    if v["mode"]=="baseline":
        ids=[v["focus"]]
    if not ids and not any(r.get("selected") for r in v.get("catalog",{}).values()):
        raise ValueError("比較圖沒有顯示中的曲線")
    if v["normalized"]:
        opt=replace(opt,method="maximum")
    data={} if raw or not ids else opt.prepare([(e.spectrum,None) for e in page.entries],
                                      [e.result for e in page.entries],ids)
    traces=[]
    for i in ids:
        e=page.entries[i]
        s=e.spectrum
        x,y=e.result.xy(s)
        xx,yy,_,_=data.get(i,(x,y,1,0))
        marks=[]
        for m in v.get("marks",[]):
            if m.get("stage") or v.get("marks_hidden") or m["row"]!=i:
                continue
            j=m["index"]-(e.result.recipe.retained(s.x_raw).start or 0)
            if not 0<=j<len(xx):
                continue
            sx,sy=(format(val,f'.{m["digits"]}f') for val in (x[j],yy[j]))
            val={"x":sx,"y":sy,"xy":sx+", "+sy,"note":""}[m["style"]]
            marks.append(dict(m,x=xx[j],y=yy[j],text="  ".join(filter(None,[m["note"],val])) or sx,
                              ink=m["color"] or e.color))
        from pathlib import Path
        traces.append(Trace(i+1,s.metadata.display_name,Path(s.metadata.source_path).name,e.color,xx,y,e.result,yy,
                            raw_x=x,details=dict(annotations=marks,offset=0 if raw else opt.offset*ids.index(i))))
    from application.stages import augment
    return augment(Snapshot(tuple(traces),v["mode"],"counts" if not ids or raw or opt.method=="none" else "relative",
        v["bounds"],dict(chart=v["name"],chart_id=v["chart"],ids=v["ids"],paper=v.get("paper",{}),
            display=v["extra"],widths=[v["widths"].get(v["ids"][i],opt.width) for i in ids])),page.entries,v)


def axes_label(shot):
    unit="Relative intensity" if shot.unit=="relative" else "Intensity (counts)"
    return unit+(" + offset" if any((t.details or {}).get("offset") for t in shot.traces) else "")


def ticks(axis,step,limits):
    from matplotlib.ticker import MultipleLocator,AutoMinorLocator
    if step:
        if (limits[1]-limits[0])/step>200:
            raise ValueError("主刻度過密，請加大間距")
        axis.set_major_locator(MultipleLocator(step))
    axis.set_minor_locator(AutoMinorLocator(2))


def draw_panel(ax,shot,style,small=False):
    from matplotlib.lines import Line2D
    (x1,x2),(y1,y2)=shot.bounds
    font=style.get("size",10)*(0.74 if small else 1)
    ax.set_xlim(x1,x2)
    ax.set_ylim(y1,y2)
    ax.tick_params(labelsize=font*.86,direction=style.get("direction","in"),which="both",
                   top=style.get("frame",True),right=style.get("frame",True),
                   labelleft=style.get("ylabels",True))
    for key in ("top","right"):
        ax.spines[key].set_visible(style.get("frame",True))
    if not small:
        ax.set_xlabel(style.get("xlabel") or "Raman shift (cm⁻¹)",fontsize=font)
        ax.set_ylabel(style.get("ylabel") or axes_label(shot),fontsize=font)
        ax.set_title(style.get("title",""),fontsize=font*1.1)
        ticks(ax.xaxis,style.get("xtick"),(x1,x2))
        ticks(ax.yaxis,style.get("ytick"),(y1,y2))
    if style.get("grid",shot.context["display"].get("grid",True)):
        ax.grid(True,color="#d5dfe8",linewidth=.4,alpha=.75)
    ax.set_axisbelow(True)
    ax.shot=shot
    ax.children_views=[]
    from application.panels import sources, valid_source
    traces,versions=sources(shot),{}
    ax.paper=style
    ax.peaks={}
    ax.notes=[]
    ax.inset_view=None
    ax.source_box=None
    ax.stale=0
    lines=[]
    ids=shot.context["ids"]
    for j,t in enumerate(shot.traces):
        uid=ids[t.number-1]
        s=style.get("lines",{}).get(uid,{})
        name=s.get("name") or t.name
        if not s.get("name") and any(
                other.details and other.details.get("root")==t.number and
                other.details.get("stage")=="baseline" for other in shot.traces):
            name+=" · 扣背景後"
        line,=ax.plot(t.x,t.shown,color=s.get("color",t.color),lw=s.get("width",shot.context["widths"][j]),
            label=name,ls=s.get("line","-"),marker=s.get("marker",""),markersize=s.get("ms",2.5),
            alpha=s.get("alpha",1),zorder=s.get("layer",2))
        line.set_gid(uid)
        lines.append(line)
        if shot.mode=="baseline" and t.preview.baseline is not None:
            ax.plot(t.x,t.preview.baseline,color="#be481b",ls="--",lw=1)
            lines.append(Line2D([],[],color="#be481b",ls="--",label="基線"))
        if style.get("marks",True):
            for n,m in enumerate((t.details or {}).get("annotations",[])):
                key=f"{uid}:{m.get('index',n)}"
                pref=style.get("labels",{}).get(key,{})
                if pref.get("hidden"):
                    continue
                x,y=m["x"],m["y"]
                if not (x1<=x<=x2 and y1<=y<=y2):
                    continue
                dx=(m["dx"] or 0)*.55
                dy=-m["dy"]*.55 if m["dy"] is not None else (13 if y<y1+.85*(y2-y1) else -13)
                ax.plot(x,y,"o",color=m["ink"],ms=3,zorder=12)
                tag=ax.annotate(pref.get("text") or m["text"],(x,y),xytext=(dx,dy),textcoords="offset points",
                            color=m["ink"],ha="center",va="center",fontsize=pref.get("size",m["size"]*.7),
                            arrowprops=dict(arrowstyle="-",color=m["ink"],lw=.7) if m["line"] else None,zorder=13)
                tag.set_in_layout(False)
                ax.peaks[key]=(tag,pref.get("offset",None if pref.get("auto") or m["dx"] is None else [dx,dy]),ax.lines[-1])
    ax.stale+=len(style.get("unresolved_marks",[]))
    if not small and style.get("legend",True):
        loc=style.get("loc","best")
        if loc=="best" and style.get("inset"):
            l,b,w,h=style["inset_pos"]
            loc=("upper " if b+h/2<.5 else "lower ")+("right" if l+w/2<.5 else "left")
            if b>.28 and l>.46:
                loc=[.27,.98]
        opts=dict(loc=loc) if isinstance(loc,str) else dict(loc="upper left",bbox_to_anchor=loc,borderaxespad=0)
        ax.legend(handles=lines,frameon=style.get("border",False),fontsize=style.get("legend_size") or font*.88,
                  ncols=style.get("columns",1),**opts).set_zorder(30)
    for order,obj in enumerate(style.get("objects",[])):
        if not valid_source(obj,traces,versions):
            ax.stale+=1
            ax.notes.append([])
            continue
        previous=set(ax.get_children())
        x,y=obj["x"],obj["y"]
        a,b=obj["a"],obj["b"]
        text=obj["text"]
        color=obj["color"]
        kind=obj["kind"]
        if kind=="參考線":
            ax.axvline(x,ls="--",lw=obj.get("stroke",.9),color=color)
            ax.text(x,y,text,color=color,fontsize=obj.get("size",font),clip_on=True)
        elif kind=="標示區間":
            ax.axvspan(x,a,alpha=.12,color=color)
            ax.text((x+a)/2,y,text,ha="center",color=color,fontsize=obj.get("size",font),clip_on=True)
        elif kind=="強度差":
            g=obj["guide"]
            for u,v in ((x,y),(a,b)):
                ax.plot([u,g],[v,v],ls=":",marker="o",markevery=[0],ms=3,lw=.8,color=color)
            level=obj["label_y"]
            ax.plot([g,g],[(y+b)/2,level],color=color,ls=":",lw=.7)
            ax.annotate("",xy=(g,y),xytext=(g,b),arrowprops=dict(arrowstyle="<->",color=color,lw=obj.get("stroke",1)))
            ax.text(g,level,text or obj["caption"],ha="right" if (g-ax.get_xlim()[0])/np.ptp(ax.get_xlim())>.66 else "left",
                    va="bottom",color=color,fontsize=obj.get("size",font),clip_on=True)
        elif kind=="峰距":
            ax.plot([x,x],[y,b],ls=":",lw=.7,color=color,alpha=.55,zorder=1)
            ax.plot([a,a],[obj.get("end_y",b),b],ls=":",lw=.7,color=color,alpha=.55,zorder=1)
            ax.annotate("",xy=(x,b),xytext=(a,b),arrowprops=dict(arrowstyle="<->",color=color))
            ax.text((x+a)/2,b,text or f"ΔX = {abs(a-x):.4g} cm⁻¹",ha="center",va="bottom",
                    color=color,fontsize=obj.get("size",font),clip_on=True)
        else:
            ax.annotate(text,(x,y),xytext=(a,b) if kind=="箭頭" else (x,y),fontsize=obj.get("size",font),
                        rotation=obj.get("angle",0) if kind=="文字" else 0,color=color,arrowprops=dict(arrowstyle="->",color=color,lw=obj.get("stroke",1)) if kind=="箭頭" else None)
        items=[item for item in ax.get_children() if item not in previous]
        for item in items:
            item.set_in_layout(False)
            if kind!="標示區間" or hasattr(item,"get_text"):
                item.set_zorder(14+order/(1+order))
        ax.notes.append(items)
    if small:
        return
    specs=list(style.get("extras",[]))
    if style.get("inset"):
        specs.append(dict(id=style.get("child_id","detail"),bounds=style["inset"],pos=style["inset_pos"]))
    for i,spec in enumerate(specs):
        lo,hi,low,high=spec["bounds"]
        sub=ax.inset_axes(spec["pos"],zorder=20+i*.01)
        sub.panel_id=ax.panel_id+"/"+spec["id"]
        sub.owner=ax
        sub.spec=spec
        opts=dict(style,objects=[],labels={},inset=None,legend=False,extras=[])
        opts.update(style.get("overrides",{}).get(sub.panel_id,{}))
        draw_panel(sub,replace(shot,bounds=((lo,hi),(low,high))),opts,True)
        ax.inset_view=sub
        ax.source_box=ax.indicate_inset_zoom(sub,edgecolor="#50647a",alpha=.7)
        sub.connector=ax.source_box
        ax.children_views.append(sub)


def arrange(ax,fig):
    """Place annotation text in physical points after the axes have settled."""
    from matplotlib.text import Text
    from matplotlib.transforms import Bbox
    renderer=fig.canvas.get_renderer()
    unit=fig.dpi/72
    used=[]
    legend=ax.get_legend()
    if legend:
        used.append(legend.get_window_extent(renderer))
    for child in ax.children_views:
        used.append(child.get_tightbbox(renderer))
    for note in ax.notes:
        used.extend(Text.get_window_extent(t,renderer) for t in note if isinstance(t,Text) and t.get_text())
    for i,box in enumerate(used):
        if any(box.overlaps(other) for other in used[:i]):
            fig.conflicts.append("圖例、插圖或標註")
    curves=[line.get_path().transformed(line.get_transform()) for line in ax.lines if line.get_gid()]
    title=ax.title
    if title.get_text():
        used.append(title.get_window_extent(renderer))
    name=f"第 {fig.axes.index(ax)+1} 格" if ax in fig.axes else "插圖"
    if legend:
        box=legend.get_window_extent(renderer)
        if any(path.intersects_bbox(box,filled=False) for path in curves):
            fig.conflicts.append(name+"圖例壓線")
        if not ax.bbox.contains(*box.min) or not ax.bbox.contains(*box.max):
            fig.conflicts.append(name+"圖例超出圖框")
        if title.get_text() and box.overlaps(used[-1]):
            fig.conflicts.append(name+"圖例與標題重疊")
    for box in used+[ax.get_tightbbox(renderer)]:
        if box is not None and (not fig.bbox.contains(*box.min) or not fig.bbox.contains(*box.max)):
            fig.conflicts.append(name+"超出紙面")
            break
    if ax.source_box:
        curves.extend(link.get_path().transformed(link.get_transform())
                      for link in ax.source_box.connectors if link.get_visible())
        source=ax.source_box.rectangle.get_window_extent(renderer)
        used.extend([Bbox.from_extents(side-1,source.y0,side+1,source.y1) for side in (source.x0,source.x1)])
        used.extend([Bbox.from_extents(source.x0,side-1,source.x1,side+1) for side in (source.y0,source.y1)])
    points=[ax.transData.transform(t.xy) for t,_,_ in ax.peaks.values()]
    for key,(tag,fixed,_) in sorted(ax.peaks.items(),key=lambda kv:kv[1][1] is None):
        x,y=ax.transData.transform(tag.xy)
        box=Text.get_window_extent(tag,renderer)
        w,h=box.width+4*unit,box.height+3*unit
        def candidates():
            if fixed is not None:
                yield fixed
                return
            options=[(step*w/unit,side*(8+h*(level+.5)/unit))
                     for level in range(9) for side in (1,-1) for step in (0,-1,1,-2,2)]
            yield from sorted(options,key=lambda d:d[0]**2+d[1]**2)
        best=None
        for dx,dy in candidates():
            cx,cy=x+dx*unit,y+dy*unit
            area=Bbox.from_bounds(cx-w/2,cy-h/2,w,h)
            score=sum(area.overlaps(other) for other in used)+sum(area.contains(*p) for p in points)
            if any(path.intersects_bbox(area,filled=False) for path in curves):
                score+=1
            if not ax.bbox.contains(*area.p0) or not ax.bbox.contains(*area.p1):
                score+=100
            if best is None or score<best[0]:
                best=(score,area,(dx,dy))
            if not score:
                break
        score,area,offset=best
        if score:
            fig.conflicts.append(tag.get_text())
        used.append(area)
        tag.set_position(offset)


def figure(shots,style,dpi=120,interactive=False):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib import rc_context
    width,height=style["mm"]
    if not (50<=width<=420 and 40<=height<=420 and width*height*(dpi/25.4)**2<=40000000):
        raise ValueError("請縮小尺寸或降低 DPI，單張上限 4,000 萬像素")
    with rc_context({"font.family":[style["font"],"Microsoft JhengHei","DejaVu Sans"],
                     "text.parse_math":False,"axes.unicode_minus":False}):
        fig=Figure(figsize=(width/25.4,height/25.4),dpi=dpi,layout="constrained")
        FigureCanvasAgg(fig)
        rows,cols=map(int,style["layout"].split("×"))
        axes=fig.subplots(rows,cols,squeeze=False,sharex=style["sharex"],sharey=style["sharey"]).flat
        for j,ax in enumerate(axes):
            if j>=len(shots):
                ax.set_visible(False)
                continue
            shot=shots[j]
            opts=style if not j else dict(style,**{k:v for k,v in shot.context["paper"].items()
                if k in ("loc","legend","columns","border","inset_pos","xtick","ytick","grid","marks")})
            if j:
                if not style["sharex"]:
                    opts["xtick"]=shot.context["paper"].get("xtick",0)
                if not style["sharey"]:
                    opts["ytick"]=shot.context["paper"].get("ytick",0)
                opts["objects"]=shot.context["paper"].get("objects",[])
                other=shot.context["paper"]
                opts.update(inset=other.get("inset"),child_id=other.get("child_id","detail"),
                            extras=other.get("extras",[]),inset_pos=other.get("inset_pos",style["inset_pos"]),
                            overrides={**other.get("overrides",{}),**style.get("overrides",{})})
                opts["lines"]=shot.context["paper"].get("lines",{})
                opts["title"]=shot.context["paper"].get("title",shot.context["chart"])
                opts["ylabel"]=shot.context["paper"].get("ylabel","")
            if j:
                opts["legend_size"]=shot.context["paper"].get("legend_size")
                opts["labels"]=shot.context["paper"].get("labels",{})
                opts.update(style.get("overrides",{}).get(shot.context["chart_id"],{}))
                first=shots[0].bounds
                shot=replace(shot,bounds=(first[0] if style["sharex"] else shot.bounds[0],
                                          first[1] if style["sharey"] else shot.bounds[1]))
            if opts.get("panel_bounds"):
                shot=replace(shot,bounds=opts["panel_bounds"])
            ax.panel_id=shot.context.get("chart_id",str(j))
            draw_panel(ax,shot,opts)
            if len(shots)>1:
                ax.set_title(f"({chr(97+j)}) "+(opts.get("title") or shot.context["chart"]),fontsize=style["size"])
        if style["sharex"]:
            fig.axes[0].set_xlim(shots[0].bounds[0])
        if style["sharey"]:
            fig.axes[0].set_ylim(shots[0].bounds[1])
        fig.canvas.draw()
        fig.set_layout_engine("none")
        fig.conflicts=[]
        for ax in fig.axes:
            if ax.get_visible():
                if ax.stale or any(sub.stale for sub in ax.children_views):
                    fig.conflicts.append("已隱藏來源變更的標記或量測")
                arrange(ax,fig)
                for child in ax.children_views:
                    arrange(child,fig)
        if interactive:
            layers=[]
            for ax in fig.axes:
                if not ax.get_visible():
                    continue
                items=[t for t,_,_ in ax.peaks.values()]+[t for note in ax.notes for t in note]
                for child in ax.children_views:
                    items.extend([child,child.connector])
                if ax.get_legend():
                    items.append(ax.get_legend())
                layers.extend(sorted(items,key=lambda t:t.get_zorder()))
            for item in layers:
                item.set_animated(True)
            fig.canvas.draw()
            fig.backdrop=fig.canvas.copy_from_bbox(fig.bbox)
            fig.layers=layers
            for item in layers:
                item.set_animated(False)
                item.draw(fig.canvas.get_renderer())
        else:
            fig.canvas.draw()
        return fig


def render(fig,kind,style):
    from matplotlib import rc_context
    buf=BytesIO()
    with rc_context({"svg.fonttype":"path","pdf.fonttype":42}):
        fig.savefig(buf,format=kind,dpi=style["dpi"],transparent=style["transparent"])
    return buf.getvalue()

