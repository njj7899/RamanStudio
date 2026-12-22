import hashlib
import io
import sys
import threading
import zipfile

import pytest
from PySide6.QtWidgets import QMessageBox
from desktop_qt import updater
from tests_desktop.test_modules import viewer


def package(extra=None):
    stream=io.BytesIO()
    files={k:b"example" for k in updater.FILES | {"samples/a","notices/b","_internal/Updater.exe"}}
    if extra:
        files[extra]=b"bad"
    with zipfile.ZipFile(stream,"w") as z:
        for k,v in files.items():
            z.writestr("RamanStudio/"+k,v)
        z.writestr("RamanStudio/SHA256SUMS.txt","".join(
            f"{hashlib.sha256(files[k]).hexdigest()}  {k}\n" for k in sorted(files)))
    return stream.getvalue()


@pytest.mark.parametrize("bad",[None,"../escape","_internal/../escape","_internal/C:file","_internal/a\\b","evil.exe"])
def test_paths(tmp_path,bad):
    def run():
        updater.unpack(io.BytesIO(package(bad)),tmp_path/"fresh",threading.Event())
    if bad:
        with pytest.raises(ValueError):
            run()
        assert not (tmp_path/"escape").exists()
    else:
        run()
        assert (tmp_path/"fresh/RamanStudio.exe").read_bytes()==b"example"


def test_prepare(tmp_path,monkeypatch):
    data=package()
    class Opener:
        def open(self,url,timeout):
            assert url=="https://github.com/njj7899/RamanStudio/releases/download/v1.2.3/RamanStudio-v1.2.3-Windows-x64.zip"
            return io.BytesIO(data)
    monkeypatch.setattr(updater.urllib.request,"build_opener",lambda handler:Opener())
    local=tmp_path/"local"
    local.mkdir()
    (local/"Updater.exe").write_bytes(b"local")
    monkeypatch.setattr(sys,"_MEIPASS",str(local),raising=False)
    meta=dict(name="RamanStudio-v1.2.3-Windows-x64.zip",size=len(data),digest="sha256:"+"0"*64)
    cancel=threading.Event()
    def run():
        updater.prepare(tmp_path,"v1.2.3",meta,cancel,[0])
    with pytest.raises(ValueError,match="SHA-256"):
        run()
    assert not (tmp_path/"RamanStudio").exists()
    meta["digest"]="sha256:"+hashlib.sha256(data).hexdigest()
    cancel.set()
    with pytest.raises(InterruptedError):
        run()
    cancel.clear()
    run()
    assert (tmp_path/"Updater.exe").read_bytes()==b"local"


@pytest.mark.parametrize("allow",[False,True])
def test_handoff(viewer,tmp_path,monkeypatch,allow):
    seen=[]
    def start(args,cwd):
        seen.append(cwd)
        (cwd/"waiting").touch()
        return type("Helper",(),{"wait":lambda *a,**kw:0})()
    monkeypatch.setattr(sys,"executable",str(tmp_path/"RamanStudio.exe"))
    monkeypatch.setattr(updater,"prepare",lambda *a:None)
    monkeypatch.setattr(updater.subprocess,"Popen",start)
    monkeypatch.setattr(viewer,"close",lambda:allow)
    monkeypatch.setattr(QMessageBox,"warning",lambda *a:pytest.fail(str(a)))
    updater.install(viewer,"v1.2.3",{})
    assert len(seen)==1
    assert (seen[0]/"apply").exists()==allow
