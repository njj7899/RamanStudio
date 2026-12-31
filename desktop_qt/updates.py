"""Check official Windows releases and obtain explicit install consent."""
import sys
from core.version import APP_VERSION, APP_VERSION_TAG
import json
import re

REPO="njj7899/RamanStudio"
CURRENT=(*map(int, APP_VERSION.split(".")),1,0)

def packages(data):
    if not isinstance(data,list):
        raise ValueError("無法辨識版本清單")
    found=[]
    for release in data:
        if not isinstance(release,dict) or release.get("draft") or release.get("prerelease"):
            continue
        tag=release.get("tag_name")
        match=re.fullmatch(r"v(\d{1,5})\.(\d{1,5})\.(\d{1,5})",str(tag))
        if not match:
            continue
        version=(*map(int,match.groups()),1,0)
        for asset in release.get("assets") or []:
            if (isinstance(asset,dict) and asset.get("state")=="uploaded"
                    and asset.get("name")==f"RamanStudio-{tag}-Windows-x64.zip"):
                found.append((version,tag,release,asset))
                break
    return sorted(found,key=lambda row:row[0])

def candidate(data):
    found=packages(data)
    return found[-1][1] if found and found[-1][0]>CURRENT else None

def enabled(w):
    return (w.root/"check-at-start").is_file()

def check(w,manual=True):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtNetwork import QNetworkRequest,QNetworkAccessManager,QNetworkReply
    from PySide6.QtWidgets import QMessageBox,QApplication
    if getattr(w,"update_request",None) is not None:
        w.status.setText("正在檢查更新…")
        return
    if not hasattr(w,"update_manager"):
        w.update_manager=QNetworkAccessManager(w)
    req=QNetworkRequest(QUrl(f"https://api.github.com/repos/{REPO}/releases?per_page=100"))
    req.setTransferTimeout(12000)
    req.setRawHeader(b"User-Agent",f"RamanStudio/{APP_VERSION}".encode())
    reply=w.update_request=w.update_manager.get(req)
    if manual:
        w.status.setText("正在向 GitHub 檢查 Studio 更新…")
    def done():
        parent=QApplication.activeModalWidget() or w
        w.update_request=None
        reply.deleteLater()
        try:
            if reply.error()!=QNetworkReply.NoError:
                raise ValueError(reply.errorString())
            releases=json.loads(bytes(reply.readAll()))
            found=packages(releases)
            if not found:
                raise ValueError("找不到正式版 Windows 套件")
            version,tag,release,asset=found[-1]
        except (ValueError,TypeError) as e:
            if manual:
                QMessageBox.warning(parent,"檢查更新失敗","無法取得公開版本，請稍後重試。\n"+str(e)[:150])
                w.status.setText("未能確認最新版")
            return
        if version<=CURRENT:
            if manual:
                message=(f"已是最新版本 {APP_VERSION_TAG}" if version==CURRENT else
                         f"目前版本 {APP_VERSION_TAG} 高於公開版 {tag}，無需更新。")
                w.status.setText(message)
                QMessageBox.information(parent,"RamanStudio",message)
            return
        w.status.setText(f"有可用更新 {tag}")
        if parent is not w and parent.objectName()!="ramanSettings":
            return
        packaged=getattr(sys,"frozen",False) and sys.platform=="win32"
        dialog=QMessageBox(parent)
        from PySide6.QtCore import Qt,QTimer
        dialog.setTextFormat(Qt.PlainText)
        dialog.setWindowTitle("有可用更新")
        dialog.setText(f"目前版本 {APP_VERSION_TAG}，發現新版 {tag}。")
        if packaged:
            dialog.setInformativeText("要立即下載、驗證並自動更新嗎？更新後會重新啟動。"
                                      "若有未儲存的變更，關閉前會先詢問。"
                                      + ("目前的設定也會套用。" if parent is not w else ""))
        else:
            dialog.setInformativeText("原始碼模式無法自動更新。要開啟官方下載頁嗎？")
        dialog.setDetailedText(str(release.get("body") or tag)[:4000])
        dialog.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        dialog.setDefaultButton(QMessageBox.No)
        if dialog.exec()!=QMessageBox.Yes:
            return
        if packaged:
            from .updater import install
            if parent is not w:
                parent.accept()
            QTimer.singleShot(0,lambda:install(w,tag,asset))
        else:
            url=f"https://github.com/{REPO}/releases/tag/{tag}"
            if not QDesktopServices.openUrl(QUrl(url)):
                QMessageBox.information(parent,"下載頁",url)
    reply.finished.connect(done)


def verify_download(w):
    import hashlib
    from pathlib import Path
    from PySide6.QtWidgets import QFileDialog,QMessageBox
    name,_=QFileDialog.getOpenFileName(w,"選取下載的 ZIP，旁邊須有同名 .sha256 檔","","ZIP (*.zip)")
    if not name:return
    path=Path(name)
    check=Path(name+".sha256")
    if not check.is_file() or check.stat().st_size>4096:
        raise ValueError("請將同一版本的 .zip.sha256 和 ZIP 下載至相同資料夾")
    parts=check.read_text("utf8").strip().split(None,1)
    if len(parts)!=2 or parts[1]!=path.name:raise ValueError("校驗檔的檔名不符")
    with path.open("rb") as f:
        digest=hashlib.file_digest(f,"sha256").hexdigest()
    if digest!=parts[0].lower():raise ValueError("SHA-256 不一致，請勿解壓或執行")
    QMessageBox.information(w,"下載檔校驗","ZIP 與校驗檔一致。請確認兩者皆來自官方發布頁。")
