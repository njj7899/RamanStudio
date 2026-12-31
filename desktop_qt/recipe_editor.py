"""Edit a copy of the existing optional recipe fields, without a spectrum."""
from PySide6.QtWidgets import (QCheckBox,QFormLayout,QLineEdit,QWidget,QScrollArea,
    QMessageBox,QFileDialog,QListWidget)
from .spectra import SMOOTH,combo
from .modules import NORMALIZATIONS
from .transfer import FIELDS
from .window import label,row,button
from application.preview import Recipe
from application.display import Display
from pathlib import Path
import json


def editor(presets,key,copy=False):
    from .presets import checked
    w=presets.w
    values=presets.data.get(key,{})
    d,box=w.form("編輯處理預設" if key else "新增處理預設")
    d.resize(485,620)
    name=QLineEdit(key+(" 副本" if copy else ""))
    name.setPlaceholderText("預設名稱")
    box.addWidget(name)
    label(box,"勾選才會套用。未勾選的項目保留原設定。","soft")
    scroll=QScrollArea()
    scroll.setWidgetResizable(True)
    form=QFormLayout()
    body=QWidget()
    body.setLayout(form)
    scroll.setWidget(body)
    box.addWidget(scroll,1)
    defaults=vars(Recipe())
    enums={"method":{"airpls":"airPLS","asls":"AsLS"},"smoothing":SMOOTH,
           "enabled":{True:"扣背景",False:"關閉扣背景"},"clip":{True:"歸零",False:"保留"},
           "normalization":NORMALIZATIONS}
    controls={}
    normal=values.get("normalization",dict(method="none",low=Display().low,high=Display().high))
    for k,title in {**FIELDS,"normalization":"歸一化（整張圖）"}.items():
        v=normal["method"] if k=="normalization" else values.get(k,defaults[k])
        check=QCheckBox(title+(" cm⁻¹" if k.startswith("x_") else ""))
        check.setChecked(k in values)
        field=combo(enums[k],v) if k in enums else QLineEdit("" if v is None else str(v))
        field.setObjectName("recipe_"+k)
        if k.startswith("x_"):field.setPlaceholderText("留白表示不限制")
        field.setEnabled(check.isChecked())
        check.toggled.connect(field.setEnabled)
        controls[k]=(check,field)
        form.addRow(check,field)
    low,high=QLineEdit(str(normal["low"])),QLineEdit(str(normal["high"]))
    form.addRow("歸一化下限 cm⁻¹",low)
    form.addRow("歸一化上限 cm⁻¹",high)
    use,norm=controls["normalization"]
    def interval(*_):
        for f in (low,high):f.setEnabled(use.isChecked() and norm.currentData().startswith("range_"))
    norm.currentIndexChanged.connect(interval)
    use.toggled.connect(interval)
    interval()
    error=label(box,"","problem")
    error.setWordWrap(True)
    def submit(as_copy=False):
        try:
            new=name.text().strip()
            if not new or len(new)>60:raise ValueError("請輸入 1 至 60 字的名稱")
            if (copy or as_copy) and new==key:raise ValueError("另存時請取不同的名稱")
            result={}
            for k,(ck,field) in controls.items():
                if not ck.isChecked():continue
                if k=="normalization":
                    result[k]=dict(method=field.currentData(),
                        low=float(low.text()) if low.isEnabled() else normal["low"],
                        high=float(high.text()) if high.isEnabled() else normal["high"])
                elif k in enums:result[k]=field.currentData()
                else:
                    text=field.text().strip()
                    result[k]=None if not text and k.startswith("x_") else (int(text) if k=="window" else float(text))
            if not result:raise ValueError("至少勾選一項設定")
            if "window" in result and (not 3<=result["window"]<=9999 or result["window"]%2==0):
                raise ValueError("SG 視窗需為 3 至 9999 的奇數")
            if presets.write(new,checked(result),None if copy or as_copy else key):
                d.accept()
        except (ValueError,OSError) as exc:error.setText(str(exc))
    buttons=row(box)
    button(buttons,"取消",d.reject)
    if key and not copy:button(buttons,"另存新檔",lambda:submit(True))
    button(buttons,"儲存",lambda:submit(copy),"primary")
    return d.exec()


def manage(presets):
    from .presets import summary
    d,box=presets.w.form("管理處理預設")
    d.resize(460,430)
    items=QListWidget()
    box.addWidget(items)
    info=label(box,"","soft")
    info.setWordWrap(True)
    def key():
        return items.currentItem().text() if items.currentItem() else ""
    def reload():
        items.clear()
        items.addItems(sorted(presets.data))
        items.setCurrentRow(max(0,presets.box.currentIndex()-1))
        refresh()
    def change(copy=False,new=False):
        if editor(presets,"" if new else key(),copy):reload()
    def remove():
        k=key()
        if k and QMessageBox.question(d,"刪除預設",f"刪除「{k}」？已處理的樣品不會改變。",
                                     QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            presets.write(None,None,k)
            reload()
    def load():
        presets.load_file()
        reload()
    def export():
        path,_=QFileDialog.getSaveFileName(d,"匯出預設","recipe.json","JSON (*.json)")
        if path:Path(path).write_text(json.dumps(presets.data[key()],indent=2),"utf8")
    bar=row(box)
    button(bar,"新增",lambda:change(new=True))
    actions=[button(bar,"編輯",lambda:change(),"primary"),
             button(bar,"複製",lambda:change(True)),button(bar,"刪除",lambda:presets.w.guard(remove))]
    other=row(box)
    button(other,"匯入…",lambda:presets.w.guard(load))
    actions.append(button(other,"匯出…",lambda:presets.w.guard(export)))
    button(other,"關閉",d.accept)
    def refresh(*_):
        for a in actions:a.setEnabled(bool(key()))
        info.setText(summary(presets.data[key()]) if key() else "尚無預設，可新增或匯入 JSON。")
    items.currentRowChanged.connect(refresh)
    items.itemDoubleClicked.connect(lambda *_:change())
    reload()
    d.exec()
