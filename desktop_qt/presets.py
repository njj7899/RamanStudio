"""Local recipes. Only whitelisted parameters can cross projects."""
import json
from dataclasses import replace
from pathlib import Path
from PySide6.QtWidgets import (QComboBox,QCheckBox,QLineEdit,
    QMessageBox,QFileDialog,QHBoxLayout)
from .transfer import FIELDS,plan
from .window import button,label
from application.preview import Recipe
from application.display import Display


def checked(data):
    if not isinstance(data,dict) or not data or not data.keys()<=set(FIELDS)|{"normalization"}:
        raise ValueError("預設內容無效")
    for key,v in data.items():
        if key=="normalization":
            if not isinstance(v,dict) or set(v)!={"method","low","high"} or not isinstance(v["method"],str) or any(type(v[k]) not in (int,float) for k in ("low","high")):
                raise ValueError("歸一化參數無效")
            Display(**v).validate()
        elif key in ("enabled","clip"):
            if type(v)!=bool: raise ValueError("開關值無效")
        elif key in ("method","smoothing"):
            if v not in (("asls","airpls") if key=="method" else ("simple","none","savgol","percentile_savgol")): raise ValueError("方法無效")
        elif key=="window":
            if type(v)!=int or v<1: raise ValueError("視窗點數無效")
        elif v is None and key in ("x_min","x_max"): continue
        elif type(v) not in (float,int) or not abs(v)<1e100: raise ValueError("參數無效")
    r=Recipe(**{k:v for k,v in data.items() if k in FIELDS})
    r.config().validate_or_raise()
    if r.x_min is not None and r.x_max is not None and r.x_min>=r.x_max:
        raise ValueError("切割範圍無效")
    return data


def summary(data):
    rows=[]
    for k,v in data.items():
        if k=="normalization":
            from .modules import NORMALIZATIONS
            rows.append("歸一化（本圖）"+NORMALIZATIONS[v["method"]]+(" "+str(v["low"])+"–"+str(v["high"]) if "range" in v["method"] else ""))
        elif k=="smoothing":
            from .spectra import SMOOTH
            rows.append(SMOOTH[v])
        elif k=="method":
            rows.append("基線 "+("airPLS" if v=="airpls" else "AsLS"))
        elif k=="lam":
            rows.append(f"λ {v:,}")
        elif k in ("x_min","x_max") and v is not None:
            rows.append(f"{FIELDS[k]} {v} cm⁻¹")
        else:
            rows.append(FIELDS[k]+" "+("不限" if v is None else ("開" if v else "關") if isinstance(v,bool) else str(v)))
    return " · ".join(rows)


class Presets:
    def __init__(self,w,line):
        self.w=w
        self.path=w.root/"recipes-v1.json"
        self.data={}
        self.error=False
        if self.path.exists():
            try:
                self.data={k:checked(v) for k,v in json.loads(self.path.read_text("utf8")).items()}
            except Exception:
                self.error=True
        bar=QHBoxLayout()
        w.modules.layout_box.insertLayout(2,bar)
        self.box=QComboBox()
        self.box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.box.setMinimumContentsLength(4)
        self.box.setMinimumWidth(68)
        bar.addWidget(self.box,1)
        self.apply_button=button(bar,"套用",lambda:w.guard(self.apply),"primary")
        self.store_button=button(bar,"存預設",lambda:w.guard(self.save))
        self.store_button.setToolTip("儲存目前樣品的處理預設")
        from .recipe_editor import manage
        button(line,"管理預設",lambda:w.guard(lambda:manage(self)))
        self.hint=label(w.modules.layout_box,"","soft")
        self.hint.setWordWrap(True)
        w.modules.layout_box.insertWidget(3,self.hint)
        self.box.currentIndexChanged.connect(self.describe)
        self.reload()

    def reload(self,name=None):
        self.box.clear()
        self.box.addItem("預設檔損壞，請備份後檢查" if self.error else "選擇處理預設")
        self.box.addItems(sorted(self.data))
        if name:self.box.setCurrentText(name)

    def load_file(self):
        path,_=QFileDialog.getOpenFileName(self.w,"匯入預設","","JSON (*.json)")
        if path:
            f=Path(path)
            if f.stat().st_size>65536:raise ValueError("預設檔過大")
            self.write(f.stem,json.loads(f.read_text("utf8")))

    def sync(self):
        w=self.w
        ready=not (w.job or w.pending or w.writing)
        self.store_button.setEnabled(ready and w.samples.currentRow()>=0)
        self.apply_button.setEnabled(ready and bool(w.targets()) and self.box.currentIndex()>0)
        data=self.data.get(self.box.currentText()) if self.box.currentIndex()>0 else None
        self.hint.setVisible(bool(data))
        if data:
            info=f"套用至 {len(w.targets())} 筆 · "+summary(data)
            if "normalization" in data:info+="（影響整張圖）"
            ids=list(w.targets())
            short=[]
            for i in ids:
                x=w.records[i][0].x_raw
                if (data.get("x_min") is not None and data["x_min"]<x[0]) or (data.get("x_max") is not None and data["x_max"]>x[-1]):
                    short.append(str(i+1))
            if short:info+="\n僅部分覆蓋 · 樣品 "+"、".join(short)
            self.hint.setText(info)
            self.hint.setToolTip("\n".join(f"{i+1} {w.records[i][0].metadata.display_name}" for i in ids))

    def describe(self):
        info=summary(self.data.get(self.box.currentText(),{}))
        self.box.setToolTip(info)
        self.sync()
        if info:self.w.status.setText(info)

    def selected(self):
        if self.box.currentIndex()<1: raise ValueError("請先選擇處理預設")
        return self.box.currentText()

    def write(self,name,data,old=None):
        if self.error:raise ValueError("預設檔無法讀取，已停止覆寫 "+str(self.path))
        new=dict(self.data)
        if old: del new[old]
        if name:
            if name in new and QMessageBox.question(self.w,"覆寫預設",f"取代「{name}」？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            new[name]=checked(data)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(new,ensure_ascii=False,allow_nan=False),"utf8")
        temp.replace(self.path)
        self.data=new
        self.reload(name)
        return True

    def save(self):
        w=self.w
        i=w.samples.currentRow()
        if i<0 or i>=len(w.results) or w.pending:raise ValueError("請先選取已處理完成的樣品")
        d,box=w.form("儲存處理預設")
        label(box,f"來源 {i+1} · {w.records[i][0].metadata.display_name}")
        name=QLineEdit()
        name.setPlaceholderText("預設名稱（跨專案使用）")
        name.setMaxLength(60)
        box.addWidget(name)
        r=vars(w.results[i].recipe)
        values={k:r[k] for k in FIELDS}
        values["normalization"]=dict(method="maximum" if w.current.normalized else w.display.method,low=w.display.low,high=w.display.high)
        checks={}
        for k,v in values.items():
            c=checks[k]=QCheckBox(summary({k:v}))
            include={"x_min":r["x_min"] is not None,"x_max":r["x_max"] is not None,
                     "p":r["enabled"] and r["method"]=="asls",
                     "smoothing":r["smoothing"]!="none","window":"savgol" in r["smoothing"],
                     "normalization":values["normalization"]["method"]!="none"}
            c.setChecked(include.get(k,r["enabled"]))
            box.addWidget(c)
        w.confirm(d,box,"儲存")
        if d.exec():
            if not name.text().strip():raise ValueError("請輸入名稱")
            self.write(name.text().strip(),{k:values[k] for k,c in checks.items() if c.isChecked()})

    def apply(self,data=None):
        w=self.w
        if w.job or w.pending or w.writing:raise ValueError("請等目前工作完成")
        values=checked(data or self.data[self.selected()])
        ids=list(w.targets())
        norm=values.get("normalization")
        display=replace(w.display,**norm) if norm else w.display
        state,rows,partial=plan(w,ids,{k:v for k,v in values.items() if k in FIELDS},display)
        if norm:state=replace(state,normalized=False)
        if partial or (norm and set(ids)!=set(w.visible_ids())):
            reason=("部分曲線僅涵蓋切割區間的一部分。\n" if partial else "")
            if norm:reason+="歸一化影響整張工作圖，其他處理僅影響目標樣品。\n"
            if QMessageBox.question(w,"確認範圍",reason+"\n".join(sorted(rows,key=lambda s:"部分覆蓋" not in s)[:8])+f"\n套用至 {len(ids)} 筆？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        w.modules.editing=False
        w.request(state)
        w.recipe_display=(w.generation,display,ids)
