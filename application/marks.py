"""Shared peak data. Row numbers are resolved only within a chart, never across charts."""
from dataclasses import dataclass, replace, asdict
from hashlib import sha256
import numpy as np

@dataclass(frozen=True)
class Mark:
    row:int
    index:int
    style:str="x"
    digits:int=1
    size:int=13
    color:str=""
    note:str=""
    line:bool=True
    dx:float|None=None
    dy:float|None=None
    auto:bool=False
    stage:str=""
    version:str=""

    def key(self):
        return (self.row,self.index,self.stage) if self.stage else (self.row,self.index)




def anchor(uid, mark):
    return f"{uid}{'/'+mark.stage if mark.stage else ''}:{mark.index}"


def describe(m,raw,x,y,ink):
    sx=f"{raw:.{m.digits}f}"
    sy=f"{y:.{m.digits}f}"
    value={"x":sx,"xy":f"{sx}, {sy}","y":sy,"note":""}[m.style]
    return dict(asdict(m),x=float(x),y=float(y),source_x=float(raw),ink=m.color or ink,
                text="  ".join(v for v in (m.note,value) if v) or sx)


def curve(shot,t):
    info=t.details or {}
    row=info["root"]-1 if info.get("stage") else t.number-1
    return row,info.get("stage",""),shot.context["ids"][t.number-1]


def locate(page,shot,t,j):
    row,stage,uid=curve(shot,t)
    raw=page.entries[row].spectrum.x_raw
    value=(t.raw_x if t.raw_x is not None else t.x)[j]
    i=int(np.searchsorted(raw,value))
    if i>=len(raw) or raw[i]!=value:
        raise ValueError("無法對應原始測點，請檢查來源")
    version=sha256(t.shown.tobytes()).hexdigest() if stage else ""
    return f"{uid}:{i}",Mark(row,i,stage=stage,version=version)


def collect(page):
    ids=page.view["ids"]
    marks=[Mark(**m) for m in page.view.get("marks",[])]
    return {anchor(ids[m.row],m):m for m in marks}


def project(page,marks,shot,hidden=False):
    traces=[]
    for t in shot.traces:
        row,stage,uid=curve(shot,t)
        raw=page.entries[row].spectrum.x_raw
        tx=t.raw_x if t.raw_x is not None else t.x
        version=sha256(t.shown.tobytes()).hexdigest() if stage else ""
        labels=[]
        for m in marks.values():
            if hidden or row!=m.row or stage!=m.stage or (m.version and m.version!=version):
                continue
            value=raw[m.index]
            j=int(np.searchsorted(tx,value))
            if j<len(tx) and tx[j]==value:
                labels.append(describe(m,value,t.x[j],t.shown[j],t.color))
        traces.append(replace(t,details=dict(t.details or {},annotations=labels)))
    return replace(shot,traces=tuple(traces))


def migrate(page,shot,style):
    """Only merge P2 points that can be matched exactly. Quarantine unresolved records."""
    from .panels import sources,valid_source
    table=collect(page)
    traces=sources(shot)
    versions={}
    for item in style.pop("local_marks",[]):
        t=traces.get(item["series"])
        if t is None or not valid_source(item,traces,versions):
            style.setdefault("unresolved_marks",[]).append(item)
            continue
        j=int(np.searchsorted(t.x,item["x"]))
        if j>=len(t.x) or t.x[j]!=item["x"] or t.shown[j]!=item["y"]:
            style.setdefault("unresolved_marks",[]).append(item)
            continue
        key,m=locate(page,shot,t,j)
        table.setdefault(key,m)
        labels=style.setdefault("labels",{})
        if item["id"] in labels:
            labels.setdefault(key,{}).update(labels.pop(item["id"]))
    for key,pref in style.get("labels",{}).items():
        if key in table and pref.get("text"):
            m=table[key]
            if not m.note and len(pref["text"])<=80:
                table[key]=replace(m,note=pref.pop("text"),style="note")
    page.view["marks"]=[asdict(m) for m in table.values()]
