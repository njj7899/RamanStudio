"""Local recipes. Only whitelisted parameters can cross projects."""
import json
from dataclasses import replace
from pathlib import Path
from PySide6.QtWidgets import (QComboBox,QCheckBox,QInputDialog,QLineEdit,
    QMessageBox,QFileDialog,QMenu,QHBoxLayout)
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
            rows.append("全圖歸一化 "+NORMALIZATIONS[v["method"]]+(" "+str(v["low"])+"–"+str(v["high"]) if "range" in v["method"] else ""))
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
        button(bar,"套用",lambda:w.guard(self.apply),"primary")
        button(bar,"存預設",lambda:w.guard(self.save)).setToolTip("儲存目前樣品的處理預設")
        button(line,"預設 ▾",self.menu).setToolTip("管理預設、複製及選擇性套用處理設定")
        self.box.currentIndexChanged.connect(self.describe)
        self.reload()

    def reload(self,name=None):
        self.box.clear()
        self.box.addItem("預設檔損壞，請備份後檢查" if self.error else "選擇處理預設")
        self.box.addItems(sorted(self.data))
        if name:self.box.setCurrentText(name)

    def describe(self):
        info=summary(self.data.get(self.box.currentText(),{}))
        self.box.setToolTip(info)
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
            c.setChecked(k!="normalization" or v["method"]!="none")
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
            if QMessageBox.question(w,"確認範圍",reason+"\n".join(rows[:8])+f"\n套用至 {len(ids)} 筆？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        w.modules.editing=False
        w.request(state)
        w.recipe_display=(w.generation,display,ids)

    def menu(self):
        w=self.w
        m=QMenu(w)
        def add(title,fn):
            m.addAction(title,lambda:w.guard(fn))
        add("選擇性套用到其他樣品…",w.copy_settings)
        add("套用舊專案範本…",lambda:w.copy_settings(-2))
        def copy():
            i=w.samples.currentRow()
            if i<0 or i>=len(w.results):raise ValueError("請選取樣品")
            self.clip={k:vars(w.results[i].recipe)[k] for k in FIELDS}
            w.status.setText("已複製切割、背景與平滑設定")
        add("複製樣品處理設定",copy)
        if hasattr(self,"clip"):add("貼至處理目標",lambda:self.apply(self.clip))
        m.addSeparator()
        def load():
            path,_=QFileDialog.getOpenFileName(w,"匯入預設","","JSON (*.json)")
            if path:
                f=Path(path)
                if f.stat().st_size>65536:raise ValueError("預設檔過大")
                self.write(f.stem,json.loads(f.read_text("utf8")))
        add("匯入預設…",load)
        if self.box.currentIndex()>0:
            key=self.selected()
            data=self.data[key]
            def rename(copy):
                name,ok=QInputDialog.getText(w,"複製" if copy else "改名","新名稱",text=key)
                if ok and name.strip() and name.strip()!=key:self.write(name.strip(),data,None if copy else key)
            def remove():
                if QMessageBox.question(w,"刪除預設","刪除 "+key+"？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:self.write(None,None,key)
            def export():
                path,_=QFileDialog.getSaveFileName(w,"匯出預設","recipe.json","JSON (*.json)")
                if path:Path(path).write_text(json.dumps(data,indent=2),"utf8")
            add("查看參數",lambda:QMessageBox.information(w,key,summary(data)))
            add("改名…",lambda:rename(False))
            add("複製預設…",lambda:rename(True))
            add("匯出預設…",export)
            add("刪除預設…",remove)
        from PySide6.QtGui import QCursor
        m.exec(QCursor.pos())
