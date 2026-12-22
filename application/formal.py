"""Only isolated workspaces are ever passed to the 0.4 persistence services."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import uuid

import numpy as np

from application.project import Entry, Project
from application.preview import Recipe, Preview
from core.models import Spectrum
from core.processing_artifacts import processing_config_digest
from core.processing_artifacts import list_processing_variants, load_processing_result_data, create_processing_variant
from core.processing_variant_service import (ensure_processing_variant_workspace,
    overwrite_processing_variants, process_processing_variants)
from core.workspace import (create_workspace, save_spectrum_to_workspace,
                            list_workspace_spectra, load_spectrum_from_workspace)
from core.workspace_package import export_workspace_package, import_workspace_package


def bundle(workspace, parent):
    dest=Path(parent)/"transfer.zip"
    export_workspace_package(workspace,dest)
    return dest.read_bytes()


def unpack(data, parent):
    path=Path(parent)/"input.zip"
    path.write_bytes(data)
    return import_workspace_package(path,workspace_root_path=Path(parent)/"copies").workspace_path


def finalize(project):
    if project.valid_lineage():
        return project
    with TemporaryDirectory() as td:
        root=Path(td)
        ws=create_workspace("Desktop",root/"workspaces")
        refs=[]
        for i,e in enumerate(project.entries):
            if e.parent is not None:
                refs.append(dict(source=refs[e.parent]["source"],result=None))
                continue
            s=e.spectrum
            md=deepcopy(s.metadata)
            md.spectrum_id=uuid.uuid4().hex
            refs.append(dict(source=md.spectrum_id,result=None))
            save_spectrum_to_workspace(ws,Spectrum(md,s.x_raw,s.y_raw))
        ensure_processing_variant_workspace(ws,backup_root=root/"backups")
        variants=list_processing_variants(ws)
        ids=[]
        primary={v.source_spectrum_id:v for v in variants}
        owners={}
        shared={}
        for i,e in enumerate(project.entries):
            r=e.result.recipe
            if r.cropped or r.enabled or r.smoothing!="none":
                source=refs[i]["source"]
                key=(source,processing_config_digest(r.config()))
                if key in shared:
                    refs[i]=refs[shared[key]]
                    continue
                shared[key]=i
                if e.parent is None:
                    v=primary[source]
                    overwrite_processing_variants(ws,[v.processing_variant_id],r.config())
                else:
                    v=create_processing_variant(ws,source,config=r.config(),is_primary=False,
                                                processed_display_name=e.spectrum.metadata.display_name)
                owners[v.processing_variant_id]=i
                ids.append(v.processing_variant_id)
        if ids:
            outcome=process_processing_variants(ws,ids)
            if outcome.issues or len(outcome.results)!=len(ids):
                raise ValueError(str(outcome.issues)[:500])
            for result in outcome.results:
                i=owners[result.processing_variant_id]
                frame=load_processing_result_data(ws,result.processing_result_id)
                entry=project.entries[i]
                x,raw=entry.result.xy(entry.spectrum)
                np.testing.assert_allclose(frame.raman_shift_aligned,x,rtol=1e-12,atol=1e-10)
                np.testing.assert_allclose(frame.counts,raw,rtol=1e-12,atol=1e-10)
                # The legacy service persists and reloads decimal CSV twice.
                np.testing.assert_allclose(frame.corrected,project.entries[i].result.intensity,
                                           rtol=1e-7,atol=1e-6)
                refs[i].update(result=result.processing_result_id,config=result.config_digest)
        return replace(project,bundle=bundle(ws,td),lineage=dict(identity=project.identity(),refs=refs))


def legacy(path, colors):
    """Validate a legacy transfer package, use only original measurements for a fresh project."""
    with TemporaryDirectory() as td:
        ws=unpack(Path(path).read_bytes(),td)
        entries=[]
        for row in list_workspace_spectra(ws):
            s=load_spectrum_from_workspace(ws,row["spectrum_id"])
            raw=Spectrum(s.metadata,s.x_raw.copy(),s.y_raw.copy())
            entries.append(Entry(raw,Preview(Recipe(),raw.y_raw),colors[len(entries)%len(colors)],True))
        if not entries:
            raise ValueError("工作區沒有原始光譜")
        return Project(entries,dict(focus=0,normalized=False,mode="preview",bounds=None))

from core.processing_artifacts import get_processing_result

def check_source(ws,project,index):
    ref=project.lineage["refs"][index]
    result_id=ref["result"]
    if not result_id:
        raise ValueError("此樣品尚無正式處理值，請先套用處理並建立正式版本")
    result=get_processing_result(ws,result_id)
    if result.source_spectrum_id!=ref["source"] or result.config_digest!=ref["config"]:
        raise ValueError("正式來源或參數不符")
    data=load_processing_result_data(ws,result_id)
    entry=project.entries[index]
    x,_=entry.result.xy(entry.spectrum)
    np.testing.assert_allclose(data.raman_shift_aligned,x,rtol=1e-12,atol=1e-10)
    np.testing.assert_allclose(data.corrected,entry.result.intensity,rtol=1e-7,atol=1e-6)
    return result_id


