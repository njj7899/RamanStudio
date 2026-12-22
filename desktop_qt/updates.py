"""Read only the official Studio release feed. Do not run downloaded code."""
import json
import re

REPO="njj7899/RamanStudio"
CURRENT=(0,1,0,1,0)

def candidate(data):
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
        if version>CURRENT and any(isinstance(a,dict) and re.fullmatch(
                re.escape(f"RamanStudio-{tag}-Windows-x64.zip"),str(a.get("name"))) and a.get("state")=="uploaded"
                for a in release.get("assets") or []):
            found.append((version,tag))
    return max(found)[1] if found else None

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
    req.setRawHeader(b"User-Agent",b"RamanStudio/0.1.0")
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
            tag=candidate(releases)
        except (ValueError,TypeError) as e:
            if manual:
                QMessageBox.warning(parent,"檢查更新失敗","無法取得公開版本，請稍後重試。\n"+str(e)[:150])
                w.status.setText("未能確認最新版")
            return
        if manual:
            w.status.setText("版本檢查完成")
        if not tag:
            if manual:
                QMessageBox.information(parent,"RamanStudio V0.1.0","最近 100 筆發行紀錄中沒有較新的 RamanStudio Windows 版本。")
            return
        release=next(r for r in releases if isinstance(r,dict) and r.get("tag_name")==tag)
        dialog=QMessageBox(parent)
        from PySide6.QtCore import Qt
        dialog.setTextFormat(Qt.PlainText)
        dialog.setWindowTitle("有可用更新")
        dialog.setText(f"{tag}   開啟官方下載頁？\n請另解壓到新資料夾並保留舊版。")
        dialog.setInformativeText(str(release.get("body") or "請見版本頁面")[:480])
        dialog.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        if dialog.exec()==QMessageBox.Yes:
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
