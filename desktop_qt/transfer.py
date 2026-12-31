"""Explicit destinations and a field mask. Never transfer measured values."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox,QComboBox,QLineEdit,QListWidget,QListWidgetItem,
    QDialogButtonBox,QGridLayout,QMessageBox)
from .window import label,row,button


FIELDS={"x_min":"切割下限","x_max":"切割上限","enabled":"扣背景","method":"基線方法",
        "lam":"λ","p":"p","clip":"負值截零","smoothing":"平滑方法","window":"視窗點數"}


def plan(w,targets,values,display=None):
    if not targets or (not values and display is None) or not set(values)<=FIELDS.keys():
        raise ValueError("請選擇要套用的項目與目標")
    state=w.current.edit(targets,**values)
    rows=[]
    partial=False
    for i in targets:
        r=state.recipes[i]
        x=w.records[i][0].x_raw
        try:
            r.config().validate_or_raise()
            kept=x[r.retained(x)]
            if "savgol" in r.smoothing and r.window>len(kept):
                raise ValueError(f"切割後只有 {len(kept)} 點，SG 視窗需要 {r.window} 點")
            o=display or getattr(w,"display",None)
            from core.normalization import normalization_uses_range
            if o and normalization_uses_range(o.method) and not (((kept+o.shift(i))>=o.low)&((kept+o.shift(i))<=o.high)).any():
                raise ValueError("切割後沒有歸一化區間的資料，請先調整區間")
            before=x[w.current.recipes[i].retained(x)]
            short=(r.x_min is not None and r.x_min<x[0]) or (r.x_max is not None and r.x_max>x[-1])
            partial|=short
            rows.append(f"{i+1}　{before[0]:.6g}–{before[-1]:.6g} ({len(before)}) → "
                        f"{kept[0]:.6g}–{kept[-1]:.6g} ({len(kept)} 點)"+("　部分覆蓋" if short else ""))
        except Exception as exc:
            raise ValueError(f"樣品 {i+1}　{exc}") from exc
    return state,rows,partial


def destinations(w,box,exclude=None):
    search=QLineEdit()
    search.setPlaceholderText("依樣品名稱、群組搜尋")
    box.addWidget(search)
    items=QListWidget()
    box.addWidget(items,1)
    pairs=[]
    for i,(s,_) in enumerate(w.records):
        if i==exclude:
            continue
        uid=w.samples.item(i).uid
        group=w.group_names.get(uid,"")
        if hasattr(w,"catalog"):
            group=" / ".join([*w.catalog.group_path(i),group]).strip(" /")
        text=f"{i+1}　{s.metadata.display_name}　{group}"
        if w.samples.item(i).checkState()!=Qt.Checked:
            text+="　〔未顯示〕"
        item=QListWidgetItem(text,items)
        item.setCheckState(Qt.Checked if uid in w.batch_ids else Qt.Unchecked)
        pairs.append((i,item))
    if exclude is not None and len(pairs)==1:
        pairs[0][1].setCheckState(Qt.Checked)
    def filter_items(text):
        for _,item in pairs:
            item.setHidden(text.casefold() not in item.text().casefold())
    search.textChanged.connect(filter_items)
    def mark(on):
        items.blockSignals(True)
        for _,item in pairs:
            if not on or not item.isHidden():
                item.setCheckState(Qt.Checked if on else Qt.Unchecked)
        items.blockSignals(False)
        if pairs:
            items.itemChanged.emit(pairs[0][1])
    bar=row(box)
    button(bar,"選取搜尋結果",lambda:mark(True))
    button(bar,"全部取消",lambda:mark(False))
    count=label(bar,"","soft")
    def selected():
        return [i for i,item in pairs if item.checkState()==Qt.Checked]
    def update_count():
        ids=selected()
        count.setText(f"已選 {len(ids)} 筆，含 {len(set(ids)-set(w.visible_ids()))} 筆未顯示")
    items.itemChanged.connect(update_count)
    update_count()
    return items,selected


def select_batch(w):
    d,box=w.form("指定批次")
    d.resize(570,490)
    label(box,"勾選處理目標，圖上的曲線維持原樣。")
    items,selected=destinations(w,box)
    name=QLineEdit()
    name.setPlaceholderText("選填群組名稱，之後可依名稱搜尋")
    box.addWidget(name)
    w.confirm(d,box,"使用這批樣品")
    if d.exec():
        w.batch_ids={w.samples.item(i).uid for i in selected()}
        if name.text().strip():
            w.group_names.update(dict.fromkeys(w.batch_ids,name.text().strip()[:48]))
        w.scope.setCurrentIndex(2)
        w.render(fit_y=False)
        w.changed()


def transfer(w,source,reference=None):
    template_only=source==-2
    if template_only and not w.templates:
        raise ValueError("請右鍵點樣品，在「套用處理設定到其他樣品」填入範本名稱。")
    if source<0 and not template_only:
        raise ValueError("先點選來源樣品")
    d,box=w.form("套用指定設定")
    d.resize(740,680)
    title="專案範本" if template_only else f"來源 {source+1}　{w.records[source][0].metadata.display_name}"
    label(box,title,"heading")
    preset=QComboBox()
    if not template_only:
        preset.addItem("其他圖的設定" if reference else "目前樣品的設定")
    preset.addItems(sorted(w.templates))
    box.addWidget(preset)
    grid=QGridLayout()
    box.addLayout(grid)
    checks={}
    for i,key in enumerate(FIELDS):
        checks[key]=QCheckBox()
        grid.addWidget(checks[key],i//3,i%3)
    values={}
    def load():
        custom=template_only or preset.currentIndex()>0
        data=w.templates[preset.currentText()] if custom else vars(reference or w.results[source].recipe)
        values.clear()
        values.update(data)
        for key,c in checks.items():
            c.setEnabled(key in values)
            val=values.get(key)
            value="不限" if val is None else ("開" if val else "關") if isinstance(val,bool) else str(val)
            value={"none":"無","simple":"移動平均","asls":"AsLS","airpls":"airPLS"}.get(value,value)
            c.setText(FIELDS[key]+"  "+(value if key in values else "—"))
            c.setChecked(key in values and (custom or key in ("x_min","x_max")))
    load()
    label(box,"目標樣品　·　未勾選的參數保持原設定　·　切割採原始 X（cm⁻¹）")
    items,selected=destinations(w,box,None if reference or template_only else source)
    summary=QListWidget()
    summary.setMaximumHeight(124)
    summary.setWordWrap(True)
    summary.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    box.addWidget(summary)
    label(box,"套用後依各筆原始資料重算。可先複製此圖保留舊版。","soft").setWordWrap(True)
    name=QLineEdit()
    name.setPlaceholderText("選填新範本名稱，隨專案保存本次勾選的參數")
    box.addWidget(name)
    w.confirm(d,box,"套用")
    ok=d.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
    def fields():
        return {k:values[k] for k,c in checks.items() if k in values and c.isChecked()}
    def update():
        summary.clear()
        ids=selected()
        if not ids and name.text().strip() and fields():
            ok.setText("僅儲存範本")
            ok.setEnabled(True)
            summary.addItem("不變更任何光譜")
            return
        ok.setText(f"套用至 {len(ids)} 筆")
        try:
            _,rows,_=plan(w,ids,fields())
            summary.addItems(rows)
            ok.setEnabled(True)
        except ValueError as exc:
            ok.setEnabled(False)
            summary.addItem(str(exc))
    name.textChanged.connect(update)
    items.itemChanged.connect(update)
    for c in checks.values():
        c.toggled.connect(update)
    preset.currentIndexChanged.connect(load)
    preset.currentIndexChanged.connect(update)
    update()
    if not d.exec():
        return
    state,_,partial=plan(w,selected(),fields()) if selected() else (None,[],False)
    if partial and QMessageBox.question(w,"部分覆蓋","部分樣品只能保留實際交集，仍要套用？",
            QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
        return
    key=name.text().strip()
    if key:
        if key in w.templates:
            raise ValueError("範本已存在，請使用新名稱")
        w.templates[key]=fields()
        w.changed()
    if state is not None:
        w.request(state)

