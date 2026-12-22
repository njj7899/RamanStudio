"""Portable, self-contained desktop checkpoints. No pickle or archive extraction."""
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import zipfile

import numpy as np

from application.preview import Preview, Recipe, evaluate
from core.models import Spectrum, SpectrumMetadata, ProcessingStatus


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


@dataclass
class Entry:
    spectrum: Spectrum
    result: Preview
    color: str
    checked: bool
    parent: int | None = None

    def fingerprint(self):
        s = self.spectrum
        # An uncut RC2 project must retain its formal IDs and fitting history.
        recipe = {k:v for k,v in asdict(self.result.recipe).items() if v is not None}
        if self.parent is not None:
            recipe["parent"]=self.parent
        return digest(encode([s.metadata.spectrum_id, s.metadata.exposure_s, s.metadata.accumulations,
                              recipe]) + s.x_raw.tobytes() + s.y_raw.tobytes())


@dataclass
class Project:
    entries: list
    view: dict
    bundle: bytes = b""
    lineage: dict = None
    sheets: tuple = ()

    def identity(self):
        return digest(encode([e.fingerprint() for e in self.entries]))

    def valid_lineage(self):
        return bool(self.bundle and self.lineage and self.lineage["identity"] == self.identity())


def write_archive(path, project):
    if not project.entries:
        raise ValueError("專案中沒有光譜")
    pages=(project,*project.sheets)
    if len(pages)>64 or sum(len(p.entries) for p in pages)>100000:
        raise ValueError("超出專案圖形或資料筆數限制")
    with zipfile.ZipFile(path,"x",zipfile.ZIP_DEFLATED,compresslevel=1) as z:
        written=set()
        def blob(data):
            key=digest(data)
            if key not in written:
                z.writestr(key,data)
                written.add(key)
            return key

        def sheet(page):
            meta=dict(view=page.view,samples=[])
            for e in page.entries:
                s=e.spectrum
                raw=np.stack([s.x_raw,s.y_raw]).astype("<f8",copy=False).tobytes()
                meta["samples"].append(dict(metadata=asdict(s.metadata),color=e.color,
                    checked=e.checked,parent=e.parent,recipe=asdict(e.result.recipe),
                    raw=blob(raw),original=blob(s.source_bytes) if s.source_bytes else None,import_options=s.import_options,corrected=digest(e.result.intensity.tobytes())))
            if page.valid_lineage():
                meta.update(workspace=blob(page.bundle),lineage=page.lineage)
            return meta
        meta=dict(schema=2,saved=stamp(),pages=[sheet(p) for p in (project,*project.sheets)])
        body=encode(meta)
        if sum(info.file_size for info in z.infolist())+len(body)>2**30:
            raise ValueError("含來源檔的專案超過 1 GiB，請拆成多個專案")
        z.writestr("project.json",body)
        z.comment=digest(body).encode()


def read_archive(path):
    with zipfile.ZipFile(path) as z:
        if len(set(z.namelist()))!=len(z.namelist()) or sum(f.file_size for f in z.infolist())>2**30:
            raise ValueError("專案有重複項目或超出 1 GiB 上限")
        body=z.read("project.json")
        if digest(body).encode()!=z.comment:
            raise ValueError("專案索引校驗失敗")
        doc=json.loads(body)
        if doc["schema"]==1:
            return _read_page(z,doc,True,{})
        if doc["schema"]!=2 or not 1<=len(doc["pages"])<=64:
            raise ValueError("無法讀取這個專案版本")
        cache={}
        if sum(len(page["samples"]) for page in doc["pages"])>100000:
            raise ValueError("圖形資料筆數過多")
        first,*others=[_read_page(z,page,False,cache) for page in doc["pages"]]
        first.sheets=tuple(others)
        return first


def _read_page(z,doc,legacy,cache):
    if not doc["samples"]:
        raise ValueError("無法讀取這個專案版本")
    view=doc["view"]
    bounds=np.asarray(view["bounds"],dtype=float)
    if (bounds.shape!=(2,2) or not np.isfinite(bounds).all() or
            np.any(bounds[:,0]>=bounds[:,1]) or np.max(np.abs(bounds))>1e100 or
            not 0<=view["focus"]<len(doc["samples"])):
        raise ValueError("視圖範圍或選取無效")
    view["bounds"]=bounds.tolist()
    entries=[]
    for i,item in enumerate(doc["samples"]):
        key=f"{i}.bin" if legacy else item["raw"]
        if key not in cache:
            cache[key]=z.read(key)
        raw=cache[key]
        if digest(raw)!=item["raw"] or not re.fullmatch("#[a-fA-F0-9]{6}",item["color"]):
            raise ValueError(f"樣品 {i+1} 完整性檢查失敗")
        x,y=np.frombuffer(raw,dtype="<f8").reshape(2,-1)
        if not len(x) or not np.isfinite([x,y]).all() or np.any(np.diff(x)<0):
            raise ValueError("光譜座標或強度無效")
        md=SpectrumMetadata(**item["metadata"])
        md.processing_status=ProcessingStatus(md.processing_status)
        if not all(isinstance(v,str) and "\0" not in v for v in
                   (md.source_path,md.display_name,md.spectrum_id)) or not isinstance(md.warning_messages,list):
            raise ValueError("來源描述無效")
        if not all(isinstance(v,str) for v in md.warning_messages):
            raise ValueError("來源警告無效")
        s=Spectrum(md,x,y)
        original=item.get("original")
        if original:
            if original not in cache:
                cache[original]=z.read(original)
            if digest(cache[original])!=original:
                raise ValueError("來源檔校驗失敗")
            s.source_bytes=cache[original]
            s.import_options=dict(item.get("import_options",{}))
        recipe=Recipe(**item["recipe"])
        if (type(recipe.enabled) is not bool or type(recipe.clip) is not bool or
                recipe.method not in ("asls","airpls") or
                recipe.smoothing not in ("none","simple","savgol","percentile_savgol") or
                type(recipe.window) is not int or not 3<=recipe.window<=9999 or
                not 1<=recipe.lam<=1e14 or not .000001<=recipe.p<=.999999):
            raise ValueError("處理參數超出桌面版範圍")
        recipe.config().validate_or_raise()
        r=evaluate(s,recipe,view["normalized"],Preview(Recipe(),y))
        if digest(r.intensity.tobytes())!=item["corrected"]:
            raise ValueError(f"樣品 {i+1} 重算不一致，請以原版本開啟")
        parent=item.get("parent")
        if parent is not None:
            if type(parent) is not int or not 0<=parent<len(entries):
                raise ValueError("分支來源無效")
            src=entries[parent].spectrum
            if (src.metadata.spectrum_id!=s.metadata.spectrum_id or
                not np.array_equal(src.x_raw,s.x_raw) or not np.array_equal(src.y_raw,s.y_raw)):
                raise ValueError("分支原始資料不一致")
            s=Spectrum(s.metadata,src.x_raw,src.y_raw,source_bytes=s.source_bytes,import_options=s.import_options)
        entries.append(Entry(s,r,item["color"],item["checked"],parent))
    project=Project(entries,view)
    if "workspace" in doc:
        project.bundle=z.read("workspace.zip" if legacy else doc["workspace"])
        project.lineage=doc["lineage"]
        if digest(project.bundle)!=doc["workspace"] or not project.valid_lineage():
            raise ValueError("正式資料校驗失敗")
    return project


def save(path, project, expected=None, draft=False):
    """Compare-and-swap under a short-lived writer lock. Never overwrite an unrelated file."""
    from PySide6.QtCore import QLockFile
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    lock=QLockFile(str(path)+".lock")
    if not lock.tryLock(0):
        raise OSError("另一個視窗正在寫入，請稍後重試")
    try:
        with TemporaryDirectory(dir=path.parent) as td:
            stage=Path(td)/"new.raman"
            write_archive(stage,project)
            with stage.open("rb+") as f:
                os.fsync(f.fileno())
            with zipfile.ZipFile(stage) as z:
                if z.testzip() or sum(t.file_size for t in z.infolist())>2**30:
                    raise ValueError("專案超出限制或寫入不完整")
            new=digest(stage.read_bytes())
            if not draft:
                current=digest(path.read_bytes()) if path.exists() else None
                if current!=expected:
                    raise OSError("檔案已變更或名稱已存在，請另存新檔")
                if current:
                    history=path.parent/(path.name+".history")
                    history.mkdir(exist_ok=True)
                    backup=history/(stamp()+".raman")
                    with backup.open("xb") as dest, path.open("rb") as src:
                        shutil.copyfileobj(src,dest)
                    if digest(backup.read_bytes())!=current:
                        raise OSError("備份驗證失敗")
            stage.replace(path)
            return new
    finally:
        lock.unlock()
