"""The local library owns saved projects. External files are import/export copies."""
from datetime import datetime
from pathlib import Path
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog,QFileDialog,QListWidget,QListWidgetItem,QStyle

from application.project import save
from .window import button,label,row


class Library:
    def setup_library(self):
        self.library=self.root/"projects"
        self.menu.actions()[0].setText("我的專案…")
        self.menu.actions()[2].setText("另存為新專案…")
        self.menu.insertAction(self.menu.actions()[3],self.add_command("匯入外部專案…",self.import_copy))
        self.add_command("匯出專案副本…",self.export_project)
        self.project_button.setText("專案庫 ▾")
        self.save_button=button(self.toolbar,"儲存",lambda:self.guard(self.store))
        self.save_button.setIcon(self.style().standardIcon(QStyle.SP_DialogSaveButton))
        self.toolbar.insertWidget(self.toolbar.indexOf(self.send),self.save_button)
        self.save_button.setToolTip("儲存到本機專案庫  ·  Ctrl+S")
        self.send.setText("匯出…")
        self.files.setText("＋ 檔案")
        self.folder.setText("資料夾")
        self.copy_plot.setText("複製圖")
        self.add_command("新建空白專案",self.clear,"Ctrl+N")
        welcome=self.stack.widget(0).layout()
        open_button=button(welcome,"開啟我的專案",lambda:self.guard(self.open_file))
        welcome.insertWidget(welcome.count()-2,open_button,0,Qt.AlignHCenter)

    def snapshot(self):
        if hasattr(self,"picker"):
            self.picker.stop()
        return super().snapshot()

    def store(self,copy=False,formal=False):
        if not super().store(copy,formal):
            return False
        thumb=self.plot.grab().scaled(224,112,Qt.KeepAspectRatio,Qt.SmoothTransformation)
        thumb.save(str(self.path.with_suffix(".png")),"PNG")
        self.status.setText("已儲存至我的專案  ·  "+self.path.stem)
        return True

    def guard(self,callback):
        if hasattr(self,"picker"):
            self.picker.stop()
        return super().guard(callback)

    def choose_project_path(self):
        default=(self.path.stem+" 副本" if self.path else
                 self.records[0][0].metadata.display_name[:38]+" "+datetime.now().strftime("%m%d-%H%M%S"))
        default=re.sub(r'[<>:"/\\|?*\x00-\x1f]',"_",default)
        prompt="專案名稱"
        while True:
            name,ok=QInputDialog.getText(self,"儲存至我的專案",prompt,text=default)
            if not ok:
                return None
            name=name.strip()
            if (not name or name.endswith(".") or len(name)>80 or re.search(r'[<>:"/\\|?*\x00-\x1f]',name)
                    or Path(name+".raman").is_reserved()):
                raise ValueError("請輸入 1–80 字的有效專案名稱")
            path=self.library/(name+".raman")
            if not path.exists():
                return path
            prompt="此名稱已使用，請替新專案取別的名稱"
            default=name[:76]+" 副本"

    def open_path(self,path,old=False,copy=False):
        path=Path(path)
        external=path.parent.resolve()!=self.library.resolve() or path.is_symlink()
        return super().open_path(path,old=old,copy=copy or external)

    def import_copy(self):
        name,_=QFileDialog.getOpenFileName(self,"匯入專案副本","","Raman (*.raman)")
        if name:
            self.open_path(Path(name),copy=True)

    def export_project(self,project=None):
        project=project or self.capture()
        name,_=QFileDialog.getSaveFileName(self,"匯出可再編輯的完整專案",
            self.path.name if self.path else "光譜.raman","Raman (*.raman)")
        if not name:
            return
        dest=Path(name).with_suffix(".raman")
        if dest.exists():
            raise ValueError("請使用新檔名，保留既有專案")
        self.run("正在匯出專案副本…",lambda:save(dest,project))
        self.status.setText("已匯出專案副本  ·  "+dest.name)
        return True

    def open_file(self,old=False):
        if old:
            return super().open_file(True)
        d,box=self.form("我的專案")
        d.resize(620,430)
        label(box,"本機專案庫  ·  最近儲存的排在最上方","heading")
        listing=QListWidget()
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QIcon
        listing.setIconSize(QSize(112,56))
        box.addWidget(listing)
        files=sorted(self.library.glob("*.raman"),key=lambda f:f.stat().st_mtime,reverse=True)
        for file in files:
            stamp=datetime.fromtimestamp(file.stat().st_mtime).strftime("%Y-%m-%d  %H:%M")
            item=QListWidgetItem(file.stem+"\n"+stamp)
            image=file.with_suffix(".png")
            if image.is_file():
                item.setIcon(QIcon(str(image)))
            item.setToolTip(file.stem)
            listing.addItem(item)
        if files:
            listing.setCurrentRow(0)
        else:
            label(box,"目前沒有專案。加入光譜後按儲存，或匯入既有專案。")
        listing.itemDoubleClicked.connect(lambda *_:d.accept())
        tools=row(box)
        button(tools,"匯入 .raman…",lambda:d.done(2))
        button(tools,"取消",d.reject)
        button(tools,"開啟",d.accept,"primary").setEnabled(bool(files))
        result=d.exec()
        if result==2:
            self.import_copy()
        elif result==1 and listing.currentRow()>=0:
            self.open_path(files[listing.currentRow()])
