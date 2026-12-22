"""Separate full measurement and viewport figures. Never rescale the live view."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QMenu, QMessageBox

from core.models import Spectrum
from .window import Viewer, COLORS, button, row, label
from .trial_image import plot_image
from .sample_tree import SampleTree, SampleItem, remaining_parents


class Comparison:
    sample_list_type=SampleTree
    sample_item_type=SampleItem

    def setup_comparison(self):
        self.keep_original=True
        self.samples.itemCollapsed.connect(self.changed)
        self.samples.itemExpanded.connect(self.changed)
        self.samples.setToolTip("點左側箭頭展開或收合分支。勾選控制繪圖，右鍵可建立分支或移除單筆。")
        button(self.sample_heading,"收合",self.samples.collapseAll).setToolTip("收合所有分支，不改變勾選")
        button(self.sample_heading,"展開",self.samples.expandAll).setToolTip("展開所有分支")
        controls=row(self.samples.parentWidget().layout())
        button(controls,"建立分支",lambda:self.guard(self.branch)).setToolTip("Ctrl+D  複製目前曲線及處理設定，分開調整")
        button(controls,"原圖對照",lambda:self.guard(self.compare))
        self.add_command("建立處理分支",self.branch,"Ctrl+D")
        self.samples.setContextMenuPolicy(Qt.CustomContextMenu)
        self.samples.customContextMenuRequested.connect(self.sample_menu)
        self.tool("逐條輸出含完整原圖與對照圖…",lambda:self.batch_dialog(include_original=True))
        self.raw.setToolTip("檢視保留區間的原始值。若要看完整來源，請用原圖對照。")

    def sample_menu(self,pos):
        item=self.samples.itemAt(pos)
        if item is None:
            return
        index=self.samples.row(item)
        if index>=len(self.records):
            return
        if hasattr(self,"chosen") and item.isSelected() and len(self.chosen())>1:
            self.selection_menu(self.samples.viewport().mapToGlobal(pos))
            return
        self.samples.setCurrentItem(item)
        menu=QMenu(self.samples)
        menu.setStyleSheet(self.menu.styleSheet())
        create=menu.addAction("建立分支\tCtrl+D")
        if hasattr(self,"selection_chart"):
            menu.addAction("用此筆建立分支圖",lambda:self.guard(self.selection_chart))
        menu.setDefaultAction(create)
        rename=menu.addAction("名稱與顏色…")
        copy_action=menu.addAction("套用到其他樣品…") if hasattr(self,"copy_settings") else None
        menu.addSeparator()
        visible=item.checkState()==Qt.Checked
        toggle=menu.addAction("隱藏曲線" if visible else "顯示曲線")
        menu.addSeparator()
        remove=menu.addAction("移除此分支…" if index in self.parents else "移除此筆資料…")
        try:
            action=menu.exec(self.samples.viewport().mapToGlobal(pos))
            if action is None or self.samples.item(index) is not item:
                return
            if action==create:
                self.guard(lambda:self.branch(index))
            elif action==copy_action:
                self.guard(lambda:self.copy_settings(index))
            elif action==rename:
                self.samples.setCurrentItem(item)
                self.guard(self.edit)
            elif action==toggle:
                self.guard(lambda:item.setCheckState(Qt.Unchecked if visible else Qt.Checked))
            elif action==remove:
                self.guard(lambda:self.remove_sample(index))
        finally:
            menu.deleteLater()

    def branch(self,source=None):
        i=self.focus() if source is None else source
        if i<0:
            raise ValueError("請點選已勾選的來源樣品")
        self.exit_compare()
        s=self.records[i][0]
        j=len(self.records)
        md=deepcopy(s.metadata)
        root=i
        while root in self.parents:
            root=self.parents[root]
        name=self.records[root][0].metadata.display_name
        used_names={spec.metadata.display_name for spec,_ in self.records}
        seq=1
        while f"分支 {seq} · {name}" in used_names:
            seq+=1
        md.display_name=f"分支 {seq} · {name}"
        result=self.results[i]
        def extend(state):
            state=state.extend(j)
            return replace(state,recipes=state.recipes+(result.recipe,))
        with QSignalBlocker(self.samples):
            self.parents[j]=i
            Viewer.add_sample(self,Path(md.source_path),Spectrum(md,s.x_raw,s.y_raw,source_bytes=s.source_bytes,import_options=dict(s.import_options)))
            self.sources.append(self.sources[i])
            self.colors.append(COLORS[j%len(COLORS)])
            self.results.append(result)
            self.current=self.draft=extend(self.current)
            self.history=[extend(state) for state in self.history]
            self.future.clear()
            self.display=replace(self.display,shifts=tuple(self.display.shift(k) for k in range(j))+(self.display.shift(i),))
        used={self.colors[k].lower() for k in range(j)}
        color=next((c for c in COLORS if c.lower() not in used),None)
        if color is None:
            color=next((c for k in range(360)
                        if (c:=QColor.fromHsv((j*137+k*137)%360,205,171).name()) not in used),
                       COLORS[j%len(COLORS)])
        self.decorate(j,md.display_name,QColor(color))
        self.samples.setCurrentRow(j)
        self.scope.setCurrentIndex(1)
        self.refresh()
        self.changed()
        self.status.setText(f"已從樣品 {i+1} 建立分支 {j+1}，處理範圍已切換為僅目前樣品。")

    def capture(self):
        project=super().capture()
        project.view["collapsed"]=self.samples.collapsed()
        return project

    def restore(self,project):
        super().restore(project)
        with QSignalBlocker(self.samples):
            for i in project.view.get("collapsed",[]):
                if type(i) is int and self.samples.item(i) is not None:
                    self.samples.item(i).setExpanded(False)
        self.samples.focus_visible_ancestor()

    def remove_sample(self,index,confirmed=False):
        s,curve=self.records[index]
        children=[i for i,p in self.parents.items() if p==index]
        note="只移除這一列，不會刪除來源檔案。此操作無法用 Ctrl+Z 復原。"
        if children:
            if index in self.parents:
                note+="\n子分支會保留，並移到上一層。"
            else:
                note+=f"\n所有分支與原始值都會保留。第 {min(children)+1} 列將成為這組的主列。"
        if len(self.records)==1:
            note+="\n這是最後一筆，移除後會關閉目前專案。"
        if not confirmed and QMessageBox.question(self,"移除單筆資料",f"移除第 {index+1} 列「{s.metadata.display_name}」？\n\n{note}",
                                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
            return
        if len(self.records)==1:
            if self.protect():
                self.reset_session()
            return
        self.exit_compare()
        self.invalidate()
        self.plot.removeItem(curve)
        self.parents=remaining_parents(self.parents,index)
        self.display=replace(self.display,shifts=tuple(self.display.shift(k) for k in range(len(self.records)) if k!=index))
        def without(state):
            return replace(state,recipes=state.recipes[:index]+state.recipes[index+1:])
        self.current=self.draft=without(self.current)
        self.history=[without(state) for state in self.history]
        self.future.clear()
        for rows in (self.records,self.results,self.sources,self.colors):
            rows.pop(index)
        self.paths={Path(spec.metadata.source_path) for spec,_ in self.records}
        with QSignalBlocker(self.samples):
            self.samples.rebuild_after_removal(index,self.parents)
            target=min(index,len(self.records)-1)
            if children:
                target=min(children)-1
            self.samples.setCurrentRow(target)
        self.prepared={}
        self.refresh()
        self.changed()
        self.status.setText("已移除一列，來源檔案未變更。")

    def originals(self,shot):
        traces={}
        for t in shot.traces:
            n=t.details["root"]
            if n in traces:
                continue
            s=self.records[n-1][0]
            traces[n]=replace(t,number=n,name=s.metadata.display_name,color=self.colors[n-1],
                              x=s.x_raw,raw=s.y_raw,shown=s.y_raw,details=None,raw_x=None)
        return replace(shot,mode="full",unit="counts",traces=tuple(traces.values()))

    def comparison_images(self,shot,image):
        full=self.originals(shot)
        plot=pg.PlotWidget(background="w")
        try:
            plot.setAttribute(Qt.WA_DontShowOnScreen)
            plot.resize(900,470)
            plot.setLabel("bottom","Raman shift (cm⁻¹)",color="#304860")
            plot.setLabel("left","Intensity (counts)",color="#304860")
            for side in ("bottom","left"):
                axis=plot.getAxis(side)
                axis.setPen("#42576a")
                axis.setTextPen("#304860")
            plot.showGrid(x=True,y=True,alpha=.15)
            roots=[]
            for t in full.traces:
                plot.plot(t.x,t.raw,pen=pg.mkPen(t.color))
                roots.append(dict(id=t.number,name=t.name,points=len(t.x),x=[float(t.x[0]),float(t.x[-1])]))
            plot.show()
            plot.autoRange(padding=.04)
            original=plot_image(plot,full)
        finally:
            plot.close()
            plot.deleteLater()
        pair=QImage(image.width(),original.height()+image.height()+8,QImage.Format_RGB32)
        if pair.isNull():
            raise MemoryError("對照圖過大")
        pair.fill(Qt.lightGray)
        painter=QPainter(pair)
        try:
            painter.drawImage(0,0,original)
            painter.drawImage(0,original.height()+8,image)
        finally:
            painter.end()
        return original,pair,roots

    def compare(self):
        shot=self.snapshot()
        _,image,_=self.comparison_images(shot,plot_image(self.plot,shot))
        d,box=self.form("完整原圖與目前視野")
        d.resize(1010,800)
        label(box,"上圖保留完整來源，每份只畫一次。下圖沿用目前視野，兩圖座標軸各自獨立。","soft")
        area=QScrollArea()
        pane=QLabel()
        area.setWidget(pane)
        area.setAlignment(Qt.AlignCenter)
        box.addWidget(area,1)
        controls=row(box)
        def resize(width):
            pane.setPixmap(QPixmap.fromImage(image.scaledToWidth(width,Qt.SmoothTransformation)))
            pane.adjustSize()
        button(controls,"全圖",lambda:resize(min(area.viewport().width()-4,int((area.viewport().height()-4)*image.width()/image.height()))))
        button(controls,"原尺寸",lambda:resize(image.width()))
        button(controls,"複製對照圖",lambda:QApplication.clipboard().setImage(image))
        button(controls,"關閉",d.accept)
        resize(960)
        d.exec()
