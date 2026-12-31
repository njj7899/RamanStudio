"""Project tree. Group headers and result curves never enter the calculation rows."""
from pathlib import Path
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
import csv
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt,QRect,QSignalBlocker,QTimer
from PySide6.QtGui import QColor,QBrush,QPixmap,QIcon,QPainter,QPen
from PySide6.QtWidgets import (QTreeWidget,QTreeWidgetItem,QMenu,QInputDialog,QFileDialog,
    QAbstractItemView,QColorDialog,QLineEdit,QHBoxLayout,QLabel)
from application.stages import stages,extra_curves,augment,TITLES,COLORS
from application.trial_export import Snapshot
from .window import button


class Catalog(QTreeWidget):
    def __init__(self,w):
        super().__init__()
        self.w=w
        self.setHeaderHidden(True)
        self.setIndentation(14)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setExpandsOnDoubleClick(False)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setDragEnabled(False)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
        self.itemChanged.connect(self.toggle)
        self.itemSelectionChanged.connect(self.choose)
        self.itemExpanded.connect(lambda n:self.expand(n,True))
        self.itemCollapsed.connect(lambda n:self.expand(n,False))
        self.itemClicked.connect(self.click_node)
        self.signature=None
        self.lines=[]
        self.nodes={}
        self.reset_data()
        layout=w.samples.parentWidget().layout()
        bar=QHBoxLayout()
        layout.insertLayout(layout.indexOf(w.samples),bar)
        self.tab=button(bar,"處理樹",self.show_tree)
        self.tab.setCheckable(True)
        self.flat=button(bar,"樣品清單",lambda:self.show_tree(False))
        self.flat.hide()
        self.tab.hide()
        self.summary=QLabel("反白編輯 · 勾選顯示")
        bar.insertWidget(0,self.summary,1)
        self.band=None
        self.anchor=None
        self.itemDoubleClicked.connect(lambda n,c:self.w.guard(lambda:self.edit_node(n)))
        from .preferences import source
        self.source=lambda i:source(w,i)
        self.latest=button(bar,"只看最新",lambda:w.guard(self.only_latest))
        self.search=QLineEdit()
        self.search.setPlaceholderText("搜尋資料夾、樣品或處理結果")
        self.search.textChanged.connect(self.filter_rows)
        layout.insertWidget(layout.indexOf(w.samples),self.search)
        layout.insertWidget(layout.indexOf(w.samples),self,1)
        self.count_plot=pg.PlotWidget(background="white")
        self.count_plot.setXLink(w.plot)
        self.count_plot.setLabel("left","Counts")
        self.count_plot.setLabel("bottom","Raman shift (cm⁻¹)")
        self.count_plot.setMenuEnabled(False)
        self.count_plot.getAxis("left").setTextPen("#254462")
        self.count_plot.getAxis("bottom").setTextPen("#254462")
        self.count_plot.showGrid(x=True,y=True,alpha=.12)
        self.count_plot.setMaximumHeight(245)
        self.count_plot.hide()
        w.chart_layout.insertWidget(w.chart_layout.indexOf(w.stack)+1,self.count_plot,1)
        self.timer=QTimer(self,singleShot=True,interval=0)
        self.timer.timeout.connect(self.rebuild)
        self.show_tree()
        self.setToolTip("點樣品展開，勾選顯示。雙擊編輯，右鍵比較、另存或整理。")

    def dragEnterEvent(self,e):
        if e.mimeData().hasUrls():
            self.w.dragEnterEvent(e)
        elif e.source()==self:
            e.acceptProposedAction()

    def dragMoveEvent(self,e):
        if e.mimeData().hasUrls() or e.source()==self:
            e.acceptProposedAction()

    def dropEvent(self,e):
        if e.mimeData().hasUrls():
            self.w.dropEvent(e)
            return
        if e.source()!=self or self.w.job or self.w.pending:
            e.ignore()
            return
        target=self.itemAt(e.position().toPoint())
        if target is None or target.index is not None:
            self.w.status.setText("請拖到資料夾名稱，不可更換資料的原始來源")
            e.ignore()
            return
        ids={i for item in self.selectedItems() for i in item.rows}
        self.move_group(ids,target.path,target.root)
        e.setDropAction(Qt.CopyAction)
        e.accept()

    def keyPressEvent(self,e):
        if e.key()==Qt.Key_Escape:
            self.band=self.anchor=None
            self.clearSelection()
            self.viewport().update()
            return
        if e.key()==Qt.Key_Delete:
            items=self.selectedItems()
            if any(n.stage or n.index is None for n in items):
                self.w.status.setText("移除樣品請選取樣品名稱。隱藏曲線請取消勾選。")
            elif items:
                self.w.guard(lambda:self.remove([n.index for n in items]))
            return
        super().keyPressEvent(e)

    def move_group(self,ids,path,root=""):
        self.checkpoint()
        for i in ids:
            while i in self.w.parents:
                i=self.w.parents[i]
            self.config.setdefault(self.w.samples.item(i).uid,{}).update(folder=list(path),root=root)
        self.signature=None
        self.timer.start()
        self.w.changed()

    def reset_data(self):
        self.keep_y=False
        if hasattr(self,'search'):
            self.search.clear()

        self.config={}
        self.closed=set()
        self.roots=[]
        self.signature=None
        self.compare=None
        self.nodes={}
        self.clear()
        self.clear_lines()

    def show_tree(self,on=True):
        on=True
        self.setVisible(on)
        self.search.setVisible(on)
        self.tab.setChecked(on)
        self.flat.setChecked(not on)
        self.w.samples.hide()
        if on:
            self.rebuild()

    def data_view(self):
        return dict(catalog=deepcopy(self.config),closed_groups=sorted(self.closed),
                    catalog_open=self.tab.isChecked())

    def restore_view(self,v):
        self.config=deepcopy(v.get("catalog",{}))
        for row in self.config.values():
            if row.get("fits"):
                row["selected"]=[k for k in row.get("selected",[]) if k not in row["fits"]]
        self.closed=set(v.get("closed_groups",[]))
        self.signature=None
        self.show_tree(v.get("catalog_open",self.tab.isChecked()))

    def expand(self,node,on):
        if node.index is not None and not node.stage:
            self.config.setdefault(node.code,{})["expanded"]=on
        if on:
            self.closed.discard(node.code)
        else:
            self.closed.add(node.code)
        self.w.changed()

    def click_node(self,node,column):
        if node.stage and not self.band and not self.just_checked:
            from PySide6.QtWidgets import QApplication
            pos=getattr(self,"press_pos",None)
            if pos is None:
                return
            r=self.visualItemRect(node)
            if self.itemAt(pos)==node and 21<=pos.x()-r.left()<=34 and not QApplication.keyboardModifiers():
                self.w.guard(self.recolor)
                return
        if not self.band and node.childCount() and not self.just_checked and len(self.selectedItems())<=1:
            node.setExpanded(not node.isExpanded())

    just_checked=False

    def choose(self):
        if self.w.restoring or self.w.job or self.w.pending or not self.nodes:
            return
        ids=sorted({i for node in self.selectedItems() for i in node.rows if not node.isHidden()})
        ids=[i for i in ids if not self.nodes[self.w.samples.item(i).uid].isHidden()]
        self.summary.setText(f"反白 {len(self.selectedItems())} 列 · 勾選顯示" if ids else "反白編輯 · 勾選顯示")
        if ids and ids[-1]<len(self.w.records):
            w=self.w
            with QSignalBlocker(w.samples):
                w.samples.setCurrentItem(w.samples.item(ids[0]))
                w.highlight(ids)
            w.selection_count()
            w.focus_row(ids[0])
            w.changed()

    def entries(self):
        from application.project import Entry
        w=self.w
        return [Entry(s,r,w.colors[i],True,w.parents.get(i)) for i,((s,_),r) in enumerate(zip(w.records,w.results))]

    def group_path(self,i):
        w=self.w
        while i in w.parents:
            i=w.parents[i]
        uid=w.samples.item(i).uid
        return self.config.get(uid,{}).get("folder",[])

    def add_folder(self,path,item):
        path=Path(path).resolve()
        for folder in self.roots:
            if path.is_relative_to(folder):
                self.config[item.uid]={"folder":[folder.name,*path.parent.relative_to(folder).parts],
                                      "root":str(folder)}
                break

    def rebuild(self):
        w=self.w
        if w.job or w.restoring or len(w.samples.rows)!=len(w.results):
            return
        ids=[it.uid for it in w.samples.rows]
        relative=w.current.normalized or w.display.method!="none"
        signature=(tuple((u,id(r),it.checkState(),it.text().split("  ·")[0],w.colors[i])
                         for i,(u,r,it) in enumerate(zip(ids,w.results,w.samples.rows))),relative)
        if self.signature==signature:
            return
        self.signature=signature
        old=[n.code for n in self.selectedItems()]
        offset=self.verticalScrollBar().value()
        with QSignalBlocker(self):
            self.clear()
            self.nodes={}
            groups={}
            samples={}
            def node(parent,title,code,i=None,key=None,color=None):
                n=QTreeWidgetItem(parent,[title])
                n.rows=[] if i is None else [i]
                n.code,n.index,n.stage=code,i,key
                self.nodes[code]=n
                n.setToolTip(0,title)
                if color:
                    n.setForeground(0,QBrush(QColor(color)))
                return n
            for i,(entry,uid) in enumerate(zip(self.entries(),ids)):
                config=self.config.get(uid,{})
                parent=self
                top=i
                while top in w.parents:
                    top=w.parents[top]
                origin=self.config.get(ids[top],{}).get("root","")
                prefix=origin
                path=[]
                for part in self.group_path(i):
                    path.append(part)
                    prefix+="/"+part
                    if prefix not in groups:
                        groups[prefix]=node(parent,part,"group:"+prefix,color="#145b95")
                    parent=groups[prefix]
                    parent.path,parent.root=list(path),origin
                    parent.rows.append(i)
                parent=samples.get(w.parents.get(i),parent)
                title=entry.spectrum.metadata.display_name
                root=samples[i]=node(parent,title,uid,i)
                if entry.spectrum.metadata.warning_messages:
                    root.setText(0,title+"  ⚠")
                root.setToolTip(0,str(entry.spectrum.metadata.source_path)+"\n"+"\n".join(entry.spectrum.metadata.warning_messages))
                rows=list(stages(entry.spectrum,entry.result))
                if relative:
                    rows.append("relative")
                last=rows[-1]
                if last in config.get("selected",[]):
                    config["selected"].remove(last)
                # Legacy fit payload stays archived, never exposed as a curve.
                selected=config.get("selected",[])
                for key in rows:
                    fit=config.get("fits",{}).get(key)
                    style=config.get("styles",{}).get(key,{})
                    name=fit["title"] if fit else TITLES[key]
                    if key=="baseline":
                        name+=" · "+("AsLS" if entry.result.recipe.method=="asls" else "airPLS")
                    current=key==last
                    active=w.samples.item(i).checkState()==Qt.Checked if current else key in selected
                    text=(style.get("name") or name)+("  · 最新" if current else "")
                    color=w.colors[i] if current else style.get("color",COLORS.get(key,"#00766c"))
                    child=node(root,text,uid+"/"+key,i,key,color)
                    child.latest=current
                    sw=QPixmap(12,12)
                    sw.fill(QColor(color))
                    child.setIcon(0,QIcon(sw))
                    if fit and fit["source"]!=entry.fingerprint():
                        child.setText(0,text+"（舊版本）")
                        child.setDisabled(True)
                        active=False
                    child.setCheckState(0,Qt.Checked if active else Qt.Unchecked)
                    child.setToolTip(0,f"{title} · {text}\n{entry.result.recipe}")
                root.setCheckState(0,Qt.PartiallyChecked if selected and w.samples.item(i).checkState()==Qt.Unchecked else w.samples.item(i).checkState())
            for g in groups.values():
                total=sum(samples[i].checkState(0)!=Qt.Unchecked for i in g.rows)
                g.setText(0,f"{g.text(0)}   {total}/{len(g.rows)}")
                g.setCheckState(0,Qt.Checked if total==len(g.rows) else Qt.PartiallyChecked if total else Qt.Unchecked)
            for code,n in self.nodes.items():
                if n.childCount():
                    n.setExpanded(code not in self.closed and (n.index is None or code in self.config and self.config[code].get("expanded",False)))
                if code in old:
                    n.setSelected(True)
            self.filter_rows()
            self.verticalScrollBar().setValue(offset)

    def filter_rows(self,*_):
        text=self.search.text().strip().lower()
        with QSignalBlocker(self):
            for n in reversed(list(self.nodes.values())):
                match=text in n.text(0).lower() or text in n.toolTip(0).lower()
                parent=n.parent()
                while parent and not match:
                    match=text in parent.text(0).lower()
                    parent=parent.parent()
                child=any(not n.child(i).isHidden() for i in range(n.childCount()))
                n.setHidden(bool(text) and not match and not child)
                if text and child:
                    n.setExpanded(True)
        if self.sender() is self.search and self.nodes and not self.w.restoring:
            with QSignalBlocker(self):
                for n in self.nodes.values():
                    if n.isHidden():
                        n.setSelected(False)
            if not self.selectedItems():
                self.w.samples.clearSelection()
            self.choose()

    def refresh_plot(self):
        w=self.w
        self.signature=None
        if w.raw.isChecked() or w.inspect.isChecked():
            w.exit_compare()
        bounds=w.view.viewRange()
        w.refresh()
        w.render()
        if getattr(self,"keep_y",False):
            w.view.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
            a,b=bounds[0]
            lo,hi=bounds[1]
            curves=[w.records[i][1] for i in w.visible_ids()]
            curves.extend(c for plot,c in self.lines if plot is w.plot)
            for c in curves:
                values=c.yData[(c.xData>=a)&(c.xData<=b)]
                if len(values) and (values.min()<lo or values.max()>hi):
                    w.status.setText("Y 已固定，部分資料超出視野。雙擊座標軸可自動調整 Y。")
                    break
            else:w.status.setText("切換曲線時固定 Y 範圍")
        w.changed()
        self.timer.start()

    def toggle(self,n,column):
        self.just_checked=True
        QTimer.singleShot(0,lambda:setattr(self,"just_checked",False))
        w=self.w
        if w.job or w.pending or w.restoring:
            self.signature=None
            self.timer.start()
            return
        self.checkpoint()
        on=n.checkState(0)==Qt.Checked
        self.compare=None
        with QSignalBlocker(w.samples):
            for i in n.rows:
                it=w.samples.item(i)
                if n.index is None and self.nodes[it.uid].isHidden():
                    continue
                row=self.config.setdefault(it.uid,{})
                if n.stage and not n.latest:
                    selected=set(row.get("selected",[]))
                    (selected.add if on else selected.discard)(n.stage)
                    row["selected"]=sorted(selected)
                else:
                    it.setCheckState(Qt.Checked if on else Qt.Unchecked)
                    if n.index is None:
                        row["selected"]=[]
        self.refresh_plot()

    def only_latest(self):
        self.compare=None
        for row in self.config.values():
            row["selected"]=[]
        self.w.select(True)
        self.refresh_plot()

    def clear_lines(self):
        for plot,line in self.lines:
            plot.removeItem(line)
        self.lines.clear()
        if hasattr(self,"count_plot"):
            self.count_plot.hide()

    def draw(self,fit):
        w=self.w
        self.timer.start()
        self.clear_lines()
        if not w.records or w.job or w.restoring or w.inspect.isChecked() or w.raw.isChecked():
            return
        ids=[it.uid for it in w.samples.rows]
        if w.records:
            w.target_text.setText(f"勾選 {len(w.visible_ids())} 條 · 處理 {len(w.targets())} 筆")
        if not any(self.config.get(k,{}).get("selected") for k in ids):
            return
        curves=list(extra_curves(self.entries(),dict(ids=ids,catalog=self.config,normalized=w.current.normalized,extra=w.extra_view())))
        if not curves:
            return
        active=w.visible_ids()
        separate=bool(active and (w.current.normalized or w.display.method!="none" or w.display.offset))
        plot=self.count_plot if separate else w.plot
        if separate:
            self.count_plot.show()
        w.stack.setCurrentIndex(1)
        for i,key,name,color,x,y in curves:
            width=self.config.get(ids[i],{}).get("styles",{}).get(key,{}).get("width",1.7)
            pen=pg.mkPen(color,width=width,style=Qt.DashLine if key=="baseline" else Qt.SolidLine)
            line=plot.plot(x+w.display.shift(i),y,pen=pen)
            line.source_stage=(i,key)
            line.first=int(w.records[i][0].x_raw.searchsorted(x[0]))
            line.ink=color
            line.setCurveClickable(True,width=7)
            line.sigClicked.connect(lambda *args,i=i,key=key:self.locate(i,key))
            self.lines.append((plot,line))
        w.editor.update()
        if not active:
            w.axes.setEnabled(True)
            w.plot.setLabel("left","Intensity (counts)")
            w.send.setEnabled(True)
            w.copy_plot.setEnabled(True)
        if not separate and fit:
            arrays=[(line.xData,line.yData) for _,line in self.lines]+[(w.records[i][1].xData,w.records[i][1].yData) for i in active]
            a,b=w.view.viewRange()[0]
            visible=[y[(x>=a)&(x<=b)] for x,y in arrays]
            valid=[y for y in visible if len(y)]
            if valid:
                w.view.setYRange(min(y.min() for y in valid),max(y.max() for y in valid),padding=.08)
        w.target_text.setText(f"勾選 {len(curves)+len(active)} 條 · 處理 {len(w.targets())} 筆")
        w.count.setText(f"{len(curves)+len(active)} 條")
        if separate:
            w.status.setText("下圖為獨立 counts 對照，不參與歸一化。右鍵處理樹可單獨製圖。")

    def compare_baseline(self,i):
        w=self.w
        if self.compare is not None:
            saved,self.compare=self.compare,None
            with QSignalBlocker(w.samples):
                for it in w.samples.rows:
                    if it.uid in saved:
                        check,items=saved[it.uid]
                        it.setCheckState(check)
                        self.config.setdefault(it.uid,{})["selected"]=items
        else:
            self.compare={it.uid:(it.checkState(),self.config.get(it.uid,{}).get("selected",[])) for it in w.samples.rows}
            keys=list(stages(w.records[i][0],w.results[i]))
            k=keys.index("baseline")
            selected=[keys[k-1],"baseline"]
            relative=w.current.normalized or w.display.method!="none"
            if relative or keys[-1]!="correct":
                selected.append("correct")
            with QSignalBlocker(w.samples):
                for j,it in enumerate(w.samples.rows):
                    it.setCheckState(Qt.Checked if i==j and not relative and keys[-1]=="correct" else Qt.Unchecked)
                    self.config.setdefault(it.uid,{})["selected"]=selected if i==j else []
        self.refresh_plot()

    def group(self,ids):
        w=self.w
        text,ok=QInputDialog.getText(w,"整理群組","群組名稱，可用 / 分層。留白移出群組，同來源方案一起移動")
        if ok:
            self.move_group(ids,[part.strip() for part in text.split("/") if part.strip()])

    def menu(self,pos):
        n=self.itemAt(pos)
        if n is None:
            return
        w=self.w
        menu=QMenu(self)
        menu.setStyleSheet(w.menu.styleSheet())
        ids=sorted({i for item in self.selectedItems() for i in item.rows}) if n.isSelected() else n.rows
        ids=[i for i in ids if not self.nodes[w.samples.item(i).uid].isHidden()]
        if not ids:
            return
        def add(title,fn):
            menu.addAction(title,lambda:w.guard(fn))
        add("切回拖曳多選" if self.dragEnabled() else "啟用拖曳整理到資料夾",self.drag_mode)
        if w.journal.past:
            add("復原上一步",lambda:self.w.journal.step(False))
        if w.journal.next:
            add("重做下一步",lambda:self.w.journal.step(True))
        if n.index is not None:
            i=n.index
            add("來源紀錄與完整原檔…",lambda:self.source(i))
            add("編輯名稱與樣式…",lambda:self.edit_node(n))
            if not n.stage or n.latest:
                add("套用處理設定到其他樣品…",lambda:w.copy_settings(i))
            if len(self.selectedItems())>1:
                add("選取曲線統一配色…",self.recolor)
                add("以反白曲線建立圖表",self.curve_chart)
            if w.results[i].baseline is not None or self.compare is not None:
                add("返回比較前的顯示" if self.compare else "比較基線",lambda:self.compare_baseline(i))
            if n.stage:
                add("以這條曲線建立分支圖",lambda:self.stage_chart(i,n.stage,n.latest))
                add("單獨顯示這條曲線",lambda:self.solo(i,n.stage,n.latest))
                add("匯出這條曲線的 CSV…",lambda:self.export(i,n.stage,n.latest))

                if n.stage in ("raw","cut","smooth","baseline","correct","clip"):
                    add("複製扣背景設定建立方案" if n.stage=="baseline" else "從這一步建立處理方案",lambda:self.fork(i,n.stage))
            add("複製目前處理方案",lambda:w.branch(i))
        if ids:
            add(f"以 {len(ids)} 筆樣品的最新結果建圖",lambda:self.chart(ids))
            add("設為處理批次",lambda:w.mark_batch(ids))
            add("移至群組…",lambda:self.group(ids))
            if not n.stage:
                add(f"從本圖移除 {len(ids)} 筆樣品…",lambda:self.remove(ids))
        if self.w.removed_rows:
            add("復原上一步（Ctrl+Z）",lambda:self.w.journal.step())
        menu.exec(self.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def drag_mode(self):
        self.setDragEnabled(not self.dragEnabled())
        self.w.status.setText("拖曳整理中 · 將樣品拖入資料夾，右鍵可切回多選" if self.dragEnabled() else "拖曳多選已啟用")

    def stage_chart(self,i,key,latest):
        w=self.w
        parent=w.active
        uid=w.samples.item(i).uid
        w.duplicate_chart()
        w.region_parent=parent
        w.paper={}
        w.names[w.active]=w.records[i][0].metadata.display_name[:24]+" · "+TITLES.get(key,"擬合")
        w.rebuild_tabs()
        self.solo(i,key,latest)
        w.fit()
        w.changed()

    def chart(self,ids):
        self.w.samples.expandAll()
        self.w.highlight(ids)
        self.w.selection_chart()

    def remove(self,ids):
        self.w.samples.expandAll()
        self.w.highlight(ids)
        self.w.remove_selected()

    def fork(self,i,key):
        w=self.w
        w.branch(i)
        changes={}
        if key in ("raw","cut","smooth"):
            changes.update(enabled=False,clip=False)
        if key in ("raw","cut"):
            changes.update(smoothing="none")
        if key=="raw":
            changes.update(x_min=None,x_max=None)
        if key=="correct":
            changes.update(clip=False)
        if changes:
            w.change(**changes)
        self.signature=None
        self.closed.discard(w.samples.item(i).uid)
        self.config.setdefault(w.samples.item(i).uid,{})["expanded"]=True
        self.timer.start()

    def style(self,i,key):
        from PySide6.QtWidgets import QDoubleSpinBox
        w=self.w
        uid=w.samples.item(i).uid
        row=self.config.get(uid,{})
        old=row.get("styles",{}).get(key,{})
        default=row.get("fits",{}).get(key,{}).get("title",TITLES.get(key,""))
        d,layout=w.form("編輯曲線 · "+default)
        layout.addWidget(QLabel("圖例名稱（留空沿用處理階段）"))
        text=QLineEdit(old.get("name",""))
        text.setPlaceholderText(default)
        layout.addWidget(text)
        color=QColor(old.get("color",COLORS.get(key,"#00766c")))
        def choose():
            nonlocal color
            value=QColorDialog.getColor(color,d)
            if value.isValid():
                color=value
                pick.setStyleSheet("border-left:24px solid "+color.name())
        pick=button(layout,"曲線顏色…",choose)
        pick.setStyleSheet("border-left:24px solid "+color.name())
        width=QDoubleSpinBox()
        width.setRange(.5,5)
        width.setSingleStep(.5)
        width.setPrefix("線寬   ")
        width.setValue(old.get("width",1.7))
        layout.addWidget(width)
        w.confirm(d,layout,"套用")
        if d.exec():
            self.checkpoint()
            opt=dict(name=text.text().strip(),color=color.name(),width=width.value())
            self.config.setdefault(uid,{}).setdefault("styles",{})[key]=opt
            line=w.paper.get("lines",{}).get(uid+"/"+key)
            if line is not None:
                line.update(color=color.name(),width=width.value())
                line.pop("name",None)
            self.refresh_plot()

    def solo(self,i,key,latest):
        w=self.w
        self.compare=None
        with QSignalBlocker(w.samples):
            for j,it in enumerate(w.samples.rows):
                it.setCheckState(Qt.Checked if latest and i==j else Qt.Unchecked)
                self.config.setdefault(it.uid,{})["selected"]=[key] if not latest and i==j else []
        self.refresh_plot()

    def export(self,i,key,latest):
        w=self.w
        e=self.entries()[i]
        if key=="relative":
            if w.raw.isChecked() or w.inspect.isChecked():
                raise ValueError("請返回處理圖再匯出歸一化結果")
            if i not in w.visible_ids():
                raise ValueError("請先勾選該歸一化結果以確定共用基準")
            x=e.result.xy(e.spectrum)[0]
            y=w.records[i][1].yData
            if i in w.prepared:
                y=y-w.prepared[i][3]
        elif key in stages(e.spectrum,e.result):
            x,y=stages(e.spectrum,e.result)[key]
        else:
            f=self.config[w.samples.item(i).uid]["fits"][key]
            if f["source"]!=e.fingerprint():
                raise ValueError("此擬合屬於舊版本")
            x,y=f["x"],f["y"]
        path,_=QFileDialog.getSaveFileName(w,"另存單條曲線",key+".csv","CSV (*.csv)")
        if path:
            if Path(path).exists():
                raise ValueError("檔案已存在，請使用新檔名以保留原始資料。")
            with Path(path).open("x",encoding="utf-8-sig",newline="") as stream:
                writer=csv.writer(stream)
                writer.writerow(["X_cm-1",key+("_intensity" if key=="relative" else "_counts")])
                writer.writerows(zip(x,y))
            w.status.setText("已匯出 "+path)

    def paintEvent(self,event):
        super().paintEvent(event)
        if self.band is not None:
            p=QPainter(self.viewport())
            p.fillRect(self.band,QColor(25,125,232,44))
            p.setPen(QPen(QColor("#1172df"),1))
            p.drawRect(self.band)
            p.end()

    def mousePressEvent(self,e):
        self.anchor=None
        self.press_pos=e.position().toPoint()
        self.band=None
        if e.button()==Qt.LeftButton and not self.dragEnabled():
            self.anchor=e.position().toPoint()
            self.initial={n.code for n in self.selectedItems()} if e.modifiers()&Qt.ControlModifier else set()
            self.scroll0=self.verticalScrollBar().value()
        super().mousePressEvent(e)

    def mouseMoveEvent(self,e):
        if self.anchor is not None and (e.position().toPoint()-self.anchor).manhattanLength()>5:
            from PySide6.QtCore import QPoint
            dy=self.verticalScrollBar().value()-self.scroll0
            if self.verticalScrollMode()==QAbstractItemView.ScrollPerItem:
                dy*=max(1,self.sizeHintForRow(0))
            self.band=QRect(self.anchor-QPoint(0,dy),e.position().toPoint()).normalized()
            self.viewport().update()
        super().mouseMoveEvent(e)
        if self.band is not None:
            self.band_select()

    def band_select(self):
        with QSignalBlocker(self):
            for n in self.nodes.values():
                r=self.visualItemRect(n)
                n.setSelected(not n.isDisabled() and not n.isHidden() and
                    (n.code in self.initial or not r.isEmpty() and r.intersects(self.band)))
        self.summary.setText(f"選取 {len(self.selectedItems())} 列")

    def mouseReleaseEvent(self,e):
        super().mouseReleaseEvent(e)
        if self.band is not None:
            self.band_select()
            self.choose()
        self.press_pos=self.band=self.anchor=None
        self.viewport().update()

    def edit_node(self,n):
        if n.index is None or n.isDisabled() or self.w.job or self.w.pending:
            return
        if n.stage and not n.latest:
            self.style(n.index,n.stage)
        else:
            self.w.samples.setCurrentRow(n.index)
            self.checkpoint()
            self.w.edit()
        self.signature=None
        self.timer.start()

    def locate(self,i,key=None):
        if i>=len(self.w.samples.rows):
            return
        self.rebuild()
        uid=self.w.samples.item(i).uid
        n=self.nodes.get(uid+("/"+key if key else ""))
        if n is not None:
            if n.isHidden():
                self.search.clear()
            self.setCurrentItem(n)
            self.scrollToItem(n)

    def recolor(self):
        nodes=[n for n in self.selectedItems() if n.index is not None and not n.isDisabled()]
        color=QColorDialog.getColor(parent=self)
        if not color.isValid():
            return
        w=self.w
        self.checkpoint()
        for n in nodes:
            i=n.index
            uid=w.samples.item(i).uid
            if n.stage and not n.latest:
                self.config.setdefault(uid,{}).setdefault("styles",{}).setdefault(n.stage,{})["color"]=color.name()
                uid+="/"+n.stage
            else:
                w.decorate(i,w.records[i][0].metadata.display_name,color)
            if uid in w.paper.get("lines",{}):
                w.paper["lines"][uid]["color"]=color.name()
        self.refresh_plot()

    def curve_chart(self):
        w=self.w
        rows=[(n.index,n.stage if n.stage and not n.latest else None)
              for n in self.selectedItems() if n.index is not None and not n.isDisabled()]
        if not rows:
            return
        parent=w.active
        w.duplicate_chart()
        w.region_parent=parent
        w.paper={}
        with QSignalBlocker(w.samples):
            for i,it in enumerate(w.samples.rows):
                it.setCheckState(Qt.Checked if (i,None) in rows else Qt.Unchecked)
                self.config.setdefault(it.uid,{})["selected"]=[k for j,k in rows if j==i and k]
        self.refresh_plot()
        w.fit()

    def checkpoint(self):
        self.w.journal.flush()

    def step(self,forward):
        self.w.journal.step(forward)
