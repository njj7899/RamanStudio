"""One live chart. Inactive charts are independent snapshots with shared raw data."""
from dataclasses import replace
from uuid import uuid4
from PySide6.QtCore import QSignalBlocker,Qt,QTimer
from PySide6.QtWidgets import QTabBar,QHBoxLayout,QInputDialog,QMessageBox
from .window import button


class Notebook:
    def setup_book(self):
        self.tabs=QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setMinimumWidth(60)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setStyleSheet("QTabBar::tab{padding:6px 12px;background:#ebeff5;color:#375675}"
            "QTabBar::tab:selected{background:white;color:#065ca1;border-bottom:3px solid #0877be}")
        bar=QHBoxLayout()
        self.chart_layout.insertLayout(0,bar)
        bar.addWidget(self.tabs,1)
        button(bar,"＋ 區段圖",lambda:self.guard(self.region_dialog),"primary")
        button(bar,"複製",lambda:self.guard(self.duplicate_chart))
        button(bar,"製圖",lambda:self.guard(lambda:self.publish(True)))
        button(bar,"改名",lambda:self.guard(self.rename_chart))
        button(bar,"移除圖",lambda:self.guard(self.drop_chart))
        self.new_book()
        self.tabs.currentChanged.connect(self.select_chart)
        self.tabs.tabBarDoubleClicked.connect(lambda i:self.guard(self.rename_chart) if i>=0 else None)
        self.tool("從目前畫面建立區段圖",lambda:self.fork_region(self.view.viewRange()))
        self.tool("返回來源圖",self.parent_chart)
        self.scope.setItemText(0,"本圖已勾選的樣品")
        self.scope.addItem("指定批次（另選）")
        self.scope.currentIndexChanged.connect(lambda:self.render(fit_y=False) if self.records and not self.restoring else None)
        self.tool("將專案範本套用至樣品…",lambda:self.copy_settings(-2))
        self.tool("查看處理條件與其他圖的差異…",self.chart_diff)
        self.batch_ids=set()
        self.templates={}
        self.group_names={}
        line=QHBoxLayout()
        self.modules.layout_box.insertLayout(1,line)
        button(line,"選批次",lambda:self.guard(self.choose_batch))
        button(line,"比較",lambda:self.guard(self.chart_diff)).setToolTip("查看本圖與其他圖的處理條件")
        from .presets import Presets
        self.recipes_ui=Presets(self,line)

    def graph_click(self,event):
        if (event.button()!=Qt.LeftButton or self.pending or self.job or self.writing
            or self.picker.active or self.editor.toggle.isChecked() or not self.records):
            return
        pos=event.scenePos()
        if not self.view.sceneBoundingRect().contains(pos):
            if event.double():
                QTimer.singleShot(0,lambda:self.guard(self.ranges))
            return
        i=self.editor.nearest(pos,curve_only=True)
        if i is not None:
            self.samples.setCurrentRow(i)
            if hasattr(self,"catalog"):
                self.catalog.locate(i)
            if event.double():
                QTimer.singleShot(0,lambda:self.guard(self.edit))
        elif event.double():
            self.fit()

    def new_book(self):
        self.removed_rows=None
        self.paper={}
        self.region_parent=None
        self.paper_templates={}
        self.widths={}
        self.pages={}
        self.order=[uuid4().hex]
        self.active=self.order[0]
        self.names={self.active:"工作圖"}
        self.undo_by_chart={}
        self.batch_ids=set()
        self.templates={}
        self.group_names={}
        self.rebuild_tabs()

    def rebuild_tabs(self):
        with QSignalBlocker(self.tabs):
            while self.tabs.count():
                self.tabs.removeTab(0)
            for key in self.order:
                self.tabs.addTab(self.names[key])
            self.tabs.setCurrentIndex(self.order.index(self.active))

    def reset_session(self):
        super().reset_session()
        if hasattr(self,"tabs"):
            self.new_book()

    def targets(self):
        if hasattr(self,"scope") and self.scope.currentIndex()==2:
            return [i for i,item in enumerate(self.samples.rows) if item.uid in self.batch_ids]
        return super().targets()

    def snapshot(self):
        shot=super().snapshot()
        return replace(shot,context=dict(shot.context,chart=self.names[self.active],region_parent=self.region_parent,
            chart_id=self.active,widths=[self.widths.get(self.samples.item(t.number-1).uid,
            self.display.width) for t in shot.traces]))

    def capture(self):
        obj=super().capture()
        from copy import deepcopy
        obj.view.update(chart=self.active,name=self.names[self.active],
            paper=deepcopy(self.paper),region_parent=self.region_parent,
            paper_templates=deepcopy(self.paper_templates),
            widths=dict(self.widths),ids=[item.uid for item in self.samples.rows],batch=sorted(self.batch_ids),
            order=list(self.order),templates=dict(self.templates),groups=dict(self.group_names))
        obj.sheets=tuple(self.pages[k] for k in self.order if k!=self.active)
        return obj

    def validate_view(self,obj):
        keys=[]
        for page in (obj,*obj.sheets):
            super().validate_view(page)
            v=page.view
            if "chart" not in v:
                if obj.sheets:
                    raise ValueError("缺少圖形識別碼")
                continue
            if not all(type(x) in (float,int) and .5<=x<=5 for x in v.get("widths",{}).values()):
                raise ValueError("線寬無效")
            if not all(isinstance(x,str) for x in v.get("groups",{}).values()):
                raise ValueError("群組格式無效")
            for template in v.get("templates",{}).values():
                from .transfer import FIELDS
                if not isinstance(template,dict) or not template.keys()<=FIELDS.keys():
                    raise ValueError("範本格式無效")
            keys.append(v["chart"])
            ids=v["ids"]
            if (len(ids)!=len(page.entries) or len(set(ids))!=len(ids)
                or not all(isinstance(x,str) and x for x in [*ids,v["chart"],v["name"],*v["batch"]])):
                raise ValueError("圖形或樣品識別碼無效")
        if (keys and sorted(set(keys))!=sorted(obj.view["order"])) or len(set(keys))!=len(keys):
            raise ValueError("圖形索引無效")

    def restore(self,obj):
        self.validate_view(obj)
        super().restore(obj)
        v=obj.view
        if "chart" in v:
            from copy import deepcopy
            self.paper=deepcopy(v.get("paper",{}))
            self.paper_templates=deepcopy(v.get("paper_templates",{}))
            self.region_parent=v.get("region_parent")
            self.active=v["chart"]
            self.order=list(v["order"])
            self.names={p.view["chart"]:p.view["name"] for p in (obj,*obj.sheets)}
            self.pages={p.view["chart"]:p for p in obj.sheets}
            self.batch_ids=set(v["batch"])
            self.templates=dict(v.get("templates",{}))
            self.group_names=dict(v.get("groups",{}))
            for item,uid in zip(self.samples.rows,v["ids"]):
                item.uid=uid
            self.selection_count()
            self.widths=dict(v.get("widths",{}))
            self.rebuild_tabs()
            self.render(fit_y=False)
            if v["bounds"]:
                self.view.setRange(xRange=v["bounds"][0],yRange=v["bounds"][1],padding=0)

    def select_chart(self,index):
        if index<0 or self.order[index]==self.active:
            return
        try:
            self.guard(lambda:self.switch(self.order[index]))
        finally:
            self.rebuild_tabs()

    def switch(self,key,drop=False):
        old=replace(self.capture(),sheets=())
        pages=dict(self.pages)
        target=pages.pop(key)
        order=list(self.order)
        stacks=dict(self.undo_by_chart)
        if drop:
            for page in [target,*pages.values()]:
                paper=page.view.get("paper",{})
                if self.active in paper.get("panels",[]):
                    paper.update(layout="1×1",panels=[],overrides={})
                if page.view.get("region_parent")==self.active:
                    page.view["region_parent"]=None
            order.remove(self.active)
            stacks.pop(self.active,None)
        else:
            pages[self.active]=old
            stacks[self.active]=(list(self.history),list(self.future))
        target=replace(target,view=dict(target.view,order=order,paper_templates=self.paper_templates,templates=dict(self.templates),
            groups=dict(self.group_names)),sheets=tuple(pages.values()))
        path,checksum,session=self.path,self.saved_hash,self.session
        notes=list(self.notes)
        self.switching=True
        try:
            self.restore(target)
        finally:
            self.switching=False
        self.path,self.saved_hash,self.session=path,checksum,session
        self.notes[:]=notes
        self.modules.last_session=None
        self.log_button.setText(f"讀取紀錄  {len(notes)}")
        self.log_button.setEnabled(bool(notes))
        self.undo_by_chart=stacks
        self.history,self.future=stacks.pop(key,([],[]))
        self.sync()
        self.changed()
        self.status.setText("目前圖  ·  "+self.names[key]+"　其他圖保留各自的資料版本")

    def parent_chart(self):
        if self.region_parent not in self.pages:
            raise ValueError("本圖沒有可返回的來源圖")
        self.switch(self.region_parent)

    def region_dialog(self):
        from .picking import Chart
        from PySide6.QtWidgets import QCheckBox
        d,box=self.form("建立可編輯區段圖")
        d.resize(900,575)
        c=Chart(self,box)
        c.export_range(QCheckBox(d))
        self.confirm(d,box,"建立區段圖")
        while d.exec():
            try:
                self.fork_region(c.frame.commit())
                break
            except ValueError as e:
                QMessageBox.warning(d,"請調整範圍",str(e))
        d.deleteLater()

    def fork_region(self,bounds):
        import numpy as np
        (lo,hi),_=bounds
        if not any(np.any((t.x>=lo)&(t.x<=hi)) for t in self.publication_snapshot().traces):
            raise ValueError("這個範圍沒有資料點")
        parent=self.active
        self.duplicate_chart()
        self.region_parent=parent
        self.names[self.active]=f"{lo:.6g}–{hi:.6g} cm⁻¹"
        self.rebuild_tabs()
        self.view.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
        self.status.setText("已建立區段圖，原圖與歸一化基準保留。工具選單可返回來源圖。")
        self.changed()

    def copy(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QImage
        from .studio import Studio
        from .publication import figure,render
        def copy_paper():
            studio=Studio(self)
            try:
                style,shots=studio.prepare()
                data=render(figure(shots,style,style["dpi"]),"png",style)
                image=QImage.fromData(data)
                if image.isNull():
                    raise ValueError("無法建立剪貼簿圖片")
                QApplication.clipboard().setImage(image)
                self.status.setText("已複製目前製圖設定的圖片")
            finally:
                studio.deleteLater()
        self.guard(copy_paper)

    def export_dialog(self):
        self.guard(lambda:self.publish(False))

    def open_output(self):
        self.guard(lambda:self.publish(True,output=True))

    def publish(self,editing,output=False):
        from .studio import Studio
        if getattr(self,"design",None) is not None:
            return
        self.journal.flush()
        studio=Studio(self,editing)
        if editing:
            if output:
                studio.tabs.setCurrentIndex(0)
            studio.attach()
            return
        try:
            studio.run()
        finally:
            studio.deleteLater()

    def duplicate_chart(self):
        if len(self.order)>=64:
            raise ValueError("每個專案最多 64 張圖")
        page=self.capture()
        key=uuid4().hex
        name="比較圖 "+str(len(self.order)+1)
        while name in self.names.values():
            name+=" 副本"
        from application.panels import copy_paper
        paper=copy_paper(page.view["paper"],self.active,key)
        self.pages[key]=replace(page,view=dict(page.view,chart=key,name=name,paper=paper),sheets=())
        self.order.append(key)
        self.switch(key)

    def rename_chart(self):
        name,ok=QInputDialog.getText(self,"圖形名稱","圖籤名稱",text=self.names[self.active])
        if ok and name.strip():
            self.names[self.active]=name.strip()[:48]
            self.rebuild_tabs()
            self.changed()

    def drop_chart(self):
        if len(self.order)<2:
            raise ValueError("請至少保留一張圖")
        if QMessageBox.question(self,"移除目前圖","本圖獨有的資料與標點也會移除。可按 Ctrl+Z 復原，繼續？",
                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)==QMessageBox.Yes:
            self.switch(next(k for k in self.order if k!=self.active),drop=True)

    def remove_sample(self,index,confirmed=False):
        if self.pages and len(self.records)==1:
            raise ValueError("這是本圖最後一筆資料，請改用「移除圖」。")
        uid=self.samples.item(index).uid
        children=[self.samples.item(i).uid for i,p in sorted(self.parents.items()) if p==index]
        count=len(self.records)
        super().remove_sample(index,confirmed)
        if len(self.records)==count or not self.records:
            return
        if hasattr(self,"catalog"):
            old=self.catalog.config.pop(uid,{})
            if children:
                self.catalog.config.setdefault(children[0],{}).update({k:old[k] for k in ("root","folder") if k in old})
            self.catalog.signature=None
            self.catalog.timer.start()
        self.widths.pop(uid,None)
        self.batch_ids.discard(uid)
        if not any(uid in p.view["ids"] for p in self.pages.values()):
            self.group_names.pop(uid,None)
        def keep(k):
            return str(k).split("/")[0]!=uid
        if "objects" in self.paper:
            self.paper["objects"]=[o for o in self.paper["objects"] if keep(o.get("series"))]
        if "lines" in self.paper:
            self.paper["lines"]={k:v for k,v in self.paper["lines"].items() if keep(k)}

    def chart_diff(self):
        from PySide6.QtWidgets import QPlainTextEdit
        from .transfer import FIELDS
        i=self.samples.currentRow()
        if i<0:
            raise ValueError("請先選取樣品")
        uid=self.samples.item(i).uid
        current=self.results[i].recipe
        d,box=self.form("處理條件與比較圖")
        d.resize(610,460)
        details=QPlainTextEdit()
        details.setReadOnly(True)
        lines=[self.records[i][0].metadata.display_name,self.names[self.active]+"　·　目前設定"]
        lines.extend(f"{label}　{getattr(current,key)}" for key,label in FIELDS.items())
        for key,page in self.pages.items():
            lines.append("")
            lines.append(self.names[key])
            if uid not in page.view["ids"]:
                lines.append("此圖沒有這筆樣品")
                continue
            other=page.entries[page.view["ids"].index(uid)].result.recipe
            changes=[f"{label}　{getattr(other,k)}" for k,label in FIELDS.items()
                     if getattr(current,k)!=getattr(other,k)]
            lines.extend(changes or ["相同處理條件"])
            if changes:
                def use(checked=False,recipe=other):
                    d.accept()
                    from .transfer import transfer
                    transfer(self,i,recipe)
                button(box,"沿用「"+self.names[key]+"」的指定條件…",use)
        details.setPlainText("\n".join(lines))
        box.insertWidget(0,details)
        button(box,"關閉",d.reject)
        d.exec()

    def choose_batch(self):
        from .transfer import select_batch
        select_batch(self)

    def copy_settings(self,source=None):
        from .transfer import transfer
        transfer(self,self.samples.currentRow() if source is None else source)

