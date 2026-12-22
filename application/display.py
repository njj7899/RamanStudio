"""Display-only transforms. The underlying fit/processing data are never shifted."""
from dataclasses import dataclass
import numpy as np
import pandas as pd
from core.normalization import (normalize_spectrum, normalization_uses_shared_global_compression,
                                SUPPORTED_NORMALIZATION_METHODS)
from core.origin_export import build_origin_export_frame


@dataclass(frozen=True)
class Display:
    method: str="none"
    low: float=0.
    high: float=1.
    offset: float=0.
    shifts: tuple=()
    width: float=1.
    grid: bool=True

    def validate(self):
        if self.method not in SUPPORTED_NORMALIZATION_METHODS or not (0.5<=self.width<=5):
            raise ValueError("顯示設定無效")
        if not all(np.isfinite(v) and abs(v)<1e100 for v in (self.low,self.high,self.offset,*self.shifts)):
            raise ValueError("座標或位移無效")
        if self.high<=self.low:
            raise ValueError("區間上限必須大於下限")

    def shift(self,i):
        return self.shifts[i] if i<len(self.shifts) else 0.

    def prepare(self,records,results,visible):
        self.validate()
        rows={}
        for j,i in enumerate(visible):
            x=results[i].xy(records[i][0])[0]+self.shift(i)
            y,divisor=normalize_spectrum(x,results[i].intensity,self.method,self.low,self.high)
            rows[i]=(x,y,divisor,j*self.offset)
        shared=1.
        if rows and normalization_uses_shared_global_compression(self.method):
            shared=max(float(y.max()) for _,y,_,_ in rows.values())
            if not np.isfinite(shared) or shared<=0:
                raise ValueError("全圖最大值須為正值")
        return {i:(x,y/shared+offset,float(d*shared),offset)
                for i,(x,y,d,offset) in rows.items()}


def origin(shot,crop):
    rows=[]
    for t in shot.traces:
        a,b=shot.bounds[0]
        mask=(t.x>=a)&(t.x<=b) if crop else slice(None)
        if not len(t.x[mask]):
            raise ValueError(f"{t.label()} 在指定範圍內無資料")
        rows.append(pd.DataFrame({"sequence":t.number,"spectrum_id":str(t.number),
            "data_name":t.label(),"curve":"display","raman_shift_displayed_cm^-1":t.x[mask],
            "displayed_intensity":t.shown[mask]}))
    return build_origin_export_frame(pd.concat(rows,ignore_index=True),"overlay")
