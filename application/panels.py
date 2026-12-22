"""Pure panel identity, source checks and point picking for all render targets."""
from hashlib import sha256
from uuid import uuid4
import numpy as np


def version(trace):
    digest = sha256(trace.x.tobytes())
    digest.update(trace.shown.tobytes())
    return digest.hexdigest()


def sources(shot):
    ids = shot.context["ids"]
    return {ids[t.number-1]: t for t in shot.traces}


def nearest(shot, xy, transform):
    best = None
    for uid, trace in sources(shot).items():
        (left, right), (bottom, top) = shot.bounds
        valid = np.flatnonzero((trace.x >= left) & (trace.x <= right) &
                               (trace.shown >= bottom) & (trace.shown <= top))
        if not valid.size:
            continue
        points = np.column_stack((trace.x[valid], trace.shown[valid]))
        distances = np.linalg.norm(transform(points) - xy, axis=1)
        j = int(distances.argmin())
        if best is None or distances[j] < best[0]:
            best = (distances[j], uid, trace, int(valid[j]))
    return best


def marker(uid, trace, index):
    return dict(id=uuid4().hex, series=uid, source_version=version(trace),
                x=float(trace.x[index]), y=float(trace.shown[index]))


def valid_source(obj, traces, versions):
    if obj.get("kind")=="強度差":
        other=traces.get(obj.get("series2"))
        first=traces.get(obj.get("series"))
        if other is None or first is None or version(other)!=obj.get("version2"):
            return False
        if [float((t.details or {}).get("offset",0)) for t in (first,other)]!=obj.get("offsets"):
            return False
    uid = obj.get("series")
    if not uid:
        return True
    if uid not in traces:
        return False
    if uid not in versions:
        versions[uid] = version(traces[uid])
    return obj.get("source_version") in (None, versions[uid])


def copy_paper(paper, old, new):
    from copy import deepcopy
    result = deepcopy(paper)
    if "overrides" in result:
        result["overrides"] = {(new+k[len(old):] if k.startswith(old+"/") else k): v
                               for k, v in result["overrides"].items()}
    return result


def intensity(shot,first,second,x,a,mode,same=False):
    curves=sources(shot)
    if first not in curves or second not in curves:
        raise ValueError("請選擇兩個量測來源")
    left,right=curves[first],curves[second]
    if same:
        a=x
    vals=[]
    offsets=[]
    interp=[]
    for t,v in ((left,x),(right,a)):
        if not t.x[0]<=v<=t.x[-1]:
            raise ValueError("量測位置超出曲線範圍，請選擇共同涵蓋的區間")
        vals.append(float(np.interp(v,t.x,t.shown)))
        offsets.append(float((t.details or {}).get("offset",0)))
        interp.append(not bool(np.any(t.x==v)))
    y,b=vals
    v1,v2=y-offsets[0],b-offsets[1]
    delta=v2-v1
    value=[abs(delta),delta,-delta][mode]
    unit="counts" if shot.unit=="counts" else "相對強度"
    title=["|ΔY|","ΔY (2−1)","ΔY (1−2)"][mode]
    return dict(series=first,series2=second,source_version=version(left),version2=version(right),
                offsets=offsets,x=x,y=y,a=a,b=b,mode=mode,same=same,values=[v1,v2],
                interpolated=interp,delta=value,caption=f"{title} = {value:.6g} {unit}")
