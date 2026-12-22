"""Inspection curves are immutable views, never input to the processing batch."""
from dataclasses import replace
import numpy as np
from .trial_export import Trace, Snapshot

TITLES={"raw":"原始光譜","cut":"切割後","despike":"去尖峰","smooth":"平滑後",
        "baseline":"基線","correct":"扣背景後","clip":"負值歸零","relative":"歸一化後"}
COLORS={"raw":"#526580","cut":"#8b5f44","smooth":"#087f81","despike":"#58820a",
        "baseline":"#d14e14","correct":"#703fa1","clip":"#ae486f"}

def stages(source,preview):
    x,y=preview.xy(source)
    r=preview.recipe
    rows={"raw":(source.x_raw,source.y_raw)}
    if r.cropped:
        rows["cut"]=(x,y)
    if preview.despiked is not None:
        rows["despike"]=(x,preview.despiked)
    if preview.smoothed is not None:
        rows["smooth"]=(x,preview.smoothed)
    if preview.baseline is not None:
        rows["baseline"]=(x,preview.baseline)
        rows["correct"]=(x,preview.unclipped if preview.unclipped is not None else preview.intensity)
        if r.clip:
            rows["clip"]=(x,preview.intensity)
    return rows

def extra_curves(entries,view):
    config=view.get("catalog",{})
    for i,e in enumerate(entries):
        uid=view["ids"][i]
        row=config.get(uid,{})
        if not row.get("selected"):
            continue
        curves=stages(e.spectrum,e.result)
        current=not view.get("normalized",False) and view.get("extra",{}).get("method","none")=="none"
        for key in row["selected"]:
            if current and key==next(reversed(curves)):
                continue
            if key in curves:
                x,y=curves[key]
                name=TITLES[key]
                if key=="baseline":
                    name+=" · "+("AsLS" if e.result.recipe.method=="asls" else "airPLS")
            else:
                continue
            style=row.get("styles",{}).get(key,{})
            yield i,key,style.get("name") or name,style.get("color",COLORS.get(key,"#00766c")),x,y

def augment(shot,entries,view):
    if shot.mode!="preview" or shot.unit!="counts" or shot.traces and view.get("extra",{}).get("offset"):
        return shot
    ids=list(view["ids"])
    widths=list(shot.context["widths"])
    traces=list(shot.traces)
    for i,key,title,color,x,y in extra_curves(entries,view):
        e=entries[i]
        ids.append(ids[i]+"/"+key)
        widths.append(view.get("catalog",{}).get(ids[i],{}).get("styles",{}).get(key,{}).get("width",1.4))
        idx=np.searchsorted(e.spectrum.x_raw,x).clip(0,len(e.spectrum.x_raw)-1)
        raw=e.spectrum.y_raw[idx]
        data=replace(e.result,intensity=y,baseline=None,relative=None,divisor=None)
        custom=view.get("catalog",{}).get(ids[i],{}).get("styles",{}).get(key,{}).get("name")
        from pathlib import Path
        shifts=view.get("extra",{}).get("shifts",())
        shift=shifts[i] if i<len(shifts) else 0
        annotations=[]
        if not view.get("marks_hidden"):
            from hashlib import sha256
            for m in view.get("marks",[]):
                if m.get("stage")!=key or m["row"]!=i:
                    continue
                if m.get("version") and m["version"]!=sha256(y.tobytes()).hexdigest():
                    continue
                raw_value=e.spectrum.x_raw[m["index"]]
                j=x.searchsorted(raw_value)
                if j>=len(x) or x[j]!=raw_value:
                    continue
                sx,sy=(format(v,f'.{m["digits"]}f') for v in (raw_value,y[j]))
                value={"x":sx,"y":sy,"xy":sx+", "+sy,"note":""}[m["style"]]
                annotations.append(dict(m,x=float(x[j]+shift),y=float(y[j]),source_x=float(raw_value),
                    text="  ".join(filter(None,[m["note"],value])) or sx,ink=m["color"] or color))
        traces.append(Trace(len(ids),custom or e.spectrum.metadata.display_name+" · "+title,
            Path(e.spectrum.metadata.source_path).name,color,x+shift,raw,data,y,raw_x=x,
            details=dict(stage=key,root=i+1,divisor=1.,offset=0.,annotations=annotations)))
    return replace(shot,traces=tuple(traces),context=dict(shot.context,ids=ids,widths=widths))
