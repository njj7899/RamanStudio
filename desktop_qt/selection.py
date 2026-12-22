"""Explicit row selection never changes visibility implicitly."""
from dataclasses import replace
from uuid import uuid4
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import QMenu,QInputDialog,QMessageBox,QAbstractItemView
from .window import row,button


class Selection:
    def setup_selection(self):
        tree=self.samples
        tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        tree.setToolTip("拖過列名選多筆，Ctrl 加選，Shift 連選。勾選只決定顯示。")
        line=row(tree.parentWidget().layout())
        self.make_plot=button(line,"分支圖",lambda:self.guard(self.selection_chart),"primary")
        self.organize=button(line,"整理 ▾",lambda:self.selection_menu(self.organize.mapToGlobal(self.organize.rect().bottomLeft())))
        tree.itemSelectionChanged.connect(self.selection_count)
        tree.itemCollapsed.connect(self.selection_count)
        tree.itemExpanded.connect(self.selection_count)
        tree.delete_rows=lambda:self.guard(self.remove_selected)
        self.selection_count()

    def chosen(self):
        result=[]
        for item in self.samples.selectedItems():
            parent=item.parent()
            while parent and parent.isExpanded():
                parent=parent.parent()
            if parent is None:
                result.append(self.samples.row(item))
        return sorted(result)

    def selection_count(self,*_):
        n=len(self.chosen())
        self.make_plot.setText(f"建分支圖 ({n})")
        self.make_plot.setEnabled(n>0)

    def selection_chart(self):
        ids=self.chosen()
        if not ids:
            raise ValueError("請先反白選取樣品")
        if len(self.order)>=64:
            raise ValueError("每個專案最多 64 張圖")
        from core.normalization import normalization_uses_shared_global_compression
        if ids!=self.visible_ids() and (self.display.offset or normalization_uses_shared_global_compression(self.display.method)):
            if QMessageBox.question(self,"確認分支圖的顯示基準",
                "選取與顯示的樣品不同。新圖會依所選樣品重新計算共用歸一化或堆疊位置，母圖保持原樣。繼續？",
                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
                return
        self.display.prepare(self.records,self.results,ids)
        current=self.capture()
        view=current.view
        remap={i:n for n,i in enumerate(ids)}
        rows=[]
        roots={}
        for i in ids:
            root=i
            while root in self.parents:
                root=self.parents[root]
            parent=remap.get(self.parents.get(i),roots.get(root))
            roots.setdefault(root,remap[i])
            rows.append(replace(current.entries[i],checked=True,parent=parent))
        key=uuid4().hex
        view["catalog"]={view["ids"][i]:dict(view.get("catalog",{}).get(view["ids"][i],{}),selected=[]) for i in ids}
        paper=view["paper"]
        paper.pop("last_bounds",None)
        paper.update(layout="1×1",panels=[],overrides={},objects=[],inset=None)
        extra=dict(view["extra"],shifts=[self.display.shift(i) for i in ids])
        view.update(chart=key,name=f"分支圖 {len(self.order)+1} · {len(ids)} 筆",region_parent=self.active,
                    ids=[view["ids"][i] for i in ids],extra=extra,mode="preview",focus=0,
                    collapsed=[],batch=[],scope=0,marks=[dict(m,row=remap[m["row"]]) for m in view["marks"] if m["row"] in remap])
        self.pages[key]=replace(current,entries=rows,sheets=())
        self.order.append(key)
        self.switch(key)
        self.status.setText("已建立獨立分支圖，保留所選曲線和峰標。可從工具返回來源圖。")

    def selection_menu(self,pos):
        ids=self.chosen()
        menu=QMenu(self)
        menu.setStyleSheet(self.menu.styleSheet())
        def option(text,fn):
            action=menu.addAction(text)
            action.triggered.connect(lambda:self.guard(fn))
        if ids:
            option(f"用 {len(ids)} 筆建立分支圖",self.selection_chart)
            option("各自建立資料分支",lambda:[self.branch(i) for i in ids])
            option("設為處理批次",lambda:self.mark_batch(ids))
            option("加入群組／修改標籤…",lambda:self.name_group(ids))
            option("選取同來源與分支",lambda:self.select_related(ids))
            menu.addSeparator()
            option("顯示所選",lambda:self.show_selected(ids,True))
            option("隱藏所選",lambda:self.show_selected(ids,False))
            option("清除所選資料的峰標",lambda:self.editor.commit({k:m for k,m in self.editor.marks.items() if k[0] not in ids}))
            menu.addSeparator()
            option("從本圖移除所選…",self.remove_selected)
        for group in sorted({self.group_names.get(it.uid,"") for it in self.samples.rows}-{""}):
            option("選取群組 · "+group,lambda g=group:self.highlight([i for i,it in enumerate(self.samples.rows) if self.group_names.get(it.uid)==g]))
        if getattr(self,"removed_rows",None):
            option("復原上一步（Ctrl+Z）",lambda:self.journal.step())
        if menu.isEmpty():
            self.status.setText("請先拖曳反白選取一或多列")
        else:
            menu.exec(pos)
        menu.deleteLater()

    def mark_batch(self,ids):
        self.batch_ids={self.samples.item(i).uid for i in ids}
        self.scope.setCurrentIndex(2)
        self.render(fit_y=False)
        self.changed()

    def name_group(self,ids):
        name,ok=QInputDialog.getText(self,"群組標籤","輸入名稱，留白解除群組")
        if ok:
            self.group_names.update({self.samples.item(i).uid:name.strip()[:48] for i in ids})
            self.render(fit_y=False)
            self.changed()

    def highlight(self,ids):
        self.samples.clearSelection()
        for i in ids:
            it=self.samples.item(i)
            p=it.parent()
            while p:
                p.setExpanded(True)
                p=p.parent()
            it.setSelected(True)

    def select_related(self,ids):
        def root(i):
            while i in self.parents:
                i=self.parents[i]
            return i
        roots={root(i) for i in ids}
        self.highlight([i for i in range(len(self.records)) if root(i) in roots])

    def show_selected(self,ids,on):
        with QSignalBlocker(self.samples):
            for i in ids:
                self.samples.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.refresh()
        self.changed()

    def remove_selected(self):
        ids=self.chosen()
        if not ids:
            return
        if len(ids)==len(self.records):
            raise ValueError("請至少保留一筆。整張圖請用移除圖，整個專案請用清空。")
        names="\n".join(self.records[i][0].metadata.display_name for i in ids[:6])
        children=sum(i not in ids and p in ids for i,p in self.parents.items())
        if QMessageBox.question(self,"從本圖移除",f"移除反白的 {len(ids)} 筆？\n{names}\n保留 {children} 個未選子分支、其他圖及磁碟原檔。\n可在資料樹按右鍵立即復原。",
                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
            return
        self.journal.flush()
        for i in reversed(ids):
            self.batch_ids.discard(self.samples.item(i).uid)
            self.remove_sample(i,confirmed=True)
        self.journal.flush()
        self.selection_count()
        self.status.setText("已從本圖移除。按 Ctrl+Z 可復原")

    def undo_remove(self):
        self.journal.step()
