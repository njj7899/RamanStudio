"""Stage a verified Windows release, then hand off to the local helper."""
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import zipfile

from .updates import REPO

LIMIT = 256 * 1024**2
FILES = {"LICENSE", "RamanStudio.exe", "00-試用說明.txt"}
FOLDERS = {"_internal", "samples", "notices"}


class OfficialAssets(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urllib.parse.urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in {
            "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"
        }:
            raise ValueError("下載位置不符")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def unpack(stream, dest, cancel):
    with zipfile.ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) > 15000 or sum(i.file_size for i in entries) > 4 * LIMIT:
            raise ValueError("更新包超出限制")
        manifest = archive.read("RamanStudio/SHA256SUMS.txt").decode("utf8")
        actual = {}
        for entry in entries:
            if cancel.is_set():
                raise InterruptedError
            root, *parts = entry.filename.split("/")
            if (root != "RamanStudio" or not parts
                    or any(not p or p.endswith((" ", ".")) or ":" in p or "\\" in p
                           or PureWindowsPath(p).is_reserved() for p in parts)
                    or stat.S_ISLNK(entry.external_attr >> 16)
                    or (parts[0] not in FOLDERS if len(parts)>1
                        else parts[0] not in FILES | {"SHA256SUMS.txt"})):
                raise ValueError("更新包路徑不符")
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(entry) as src, target.open("xb") as out:
                while chunk := src.read(1024**2):
                    out.write(chunk)
                    digest.update(chunk)
            if parts != ["SHA256SUMS.txt"]:
                actual["/".join(parts)] = digest.hexdigest()
        if (not all((dest / p).exists() for p in FILES | FOLDERS | {"_internal/Updater.exe"})
                or manifest != "".join(f"{actual[k]}  {k}\n" for k in sorted(actual))):
            raise ValueError("程式檔案不完整")


def prepare(stage, tag, asset, cancel, progress):
    name = f"RamanStudio-{tag}-Windows-x64.zip"
    size = asset.get("size")
    expected = asset.get("digest")
    if (not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) or asset.get("name") != name
            or not isinstance(size, int) or not 0 < size <= LIMIT
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", str(expected))):
        raise ValueError("缺少有效的官方檔案大小或 SHA-256 校驗資料")
    url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    digest = hashlib.sha256()
    opener = urllib.request.build_opener(OfficialAssets())
    with tempfile.TemporaryFile(dir=stage) as stream:
        with opener.open(url, timeout=20) as src:
            while chunk := src.read(256*1024):
                if cancel.is_set():
                    raise InterruptedError
                if stream.tell() + len(chunk) > size:
                    raise ValueError("下載大小不符")
                stream.write(chunk)
                digest.update(chunk)
                progress[0] = int(stream.tell()*100/size)
        if stream.tell() != size or "sha256:" + digest.hexdigest() != expected:
            raise ValueError("下載不完整或 SHA-256 校驗失敗")
        unpack(stream, stage / "RamanStudio", cancel)
    shutil.copyfile(Path(sys._MEIPASS) / "Updater.exe", stage / "Updater.exe")


def install(w, tag, asset):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QProgressDialog, QMessageBox
    if QApplication.activeModalWidget() or w.writing or w.job or w.worker or w.pending:
        w.status.setText("請先完成目前工作，再檢查更新")
        return
    root = Path(sys.executable).resolve().parent
    stage = None
    helper = None
    cancel = threading.Event()
    progress = [0]
    try:
        stage = Path(tempfile.mkdtemp(prefix=".RamanStudio-update-", dir=root))
        dialog = QProgressDialog(f"正在下載 {tag}…", "取消", 0, 101, w)
        dialog.setWindowTitle("更新 RamanStudio")
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.canceled.connect(cancel.set)
        future = w.executor.submit(prepare, stage, tag, asset, cancel, progress)
        timer = QTimer(dialog)

        def poll():
            dialog.setValue(progress[0])
            if progress[0] == 100:
                dialog.setLabelText("正在驗證及解壓縮…")
            if future.done():
                timer.stop()
                dialog.accept()

        timer.timeout.connect(poll)
        timer.start(100)
        if not dialog.exec() or cancel.is_set():
            cancel.set()
            timer.stop()
            future.add_done_callback(lambda _: shutil.rmtree(stage, ignore_errors=True))
            w.status.setText("已取消更新")
            return
        future.result()
        helper = subprocess.Popen([str(stage / "Updater.exe"), str(os.getpid()), tag], cwd=stage)
        for _ in range(100):
            if (stage / "waiting").exists():
                break
            try:
                helper.wait(timeout=.05)
                raise RuntimeError("更新程式無法啟動")
            except subprocess.TimeoutExpired:
                pass
        else:
            raise RuntimeError("更新程式啟動逾時")
        if not w.close():
            w.status.setText("已取消更新，保留目前版本")
            return
        (stage / "apply").touch()
    except Exception as exc:
        QMessageBox.warning(w, "無法更新", f"保留目前版本。請確認資料夾可寫入並稍後重試。\n{str(exc)[:180]}")
    finally:
        if stage and not (stage / "apply").exists():
            if helper:
                (stage / "cancel").touch()
                try:
                    helper.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            if not cancel.is_set():
                shutil.rmtree(stage, ignore_errors=True)
