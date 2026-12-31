"""Desktop preview export. Each curve keeps its own sampling grid."""
import csv
import json
from core.version import APP_VERSION
from dataclasses import asdict, dataclass
from datetime import datetime
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np


@dataclass(frozen=True)
class Trace:
    number: int
    name: str
    source: str
    color: str
    x: np.ndarray
    raw: np.ndarray
    preview: object
    shown: np.ndarray
    raw_x: np.ndarray | None = None
    details: dict | None = None

    def label(self):
        return f"{self.number} · {self.name}"


@dataclass(frozen=True)
class Snapshot:
    traces: tuple
    mode: str
    unit: str
    bounds: tuple
    context: dict | None = None

    def columns(self, cropped):
        left, right = self.bounds[0]
        headers, arrays = [], []
        for t in self.traces:
            p = t.preview
            columns = {"X_cm-1": t.x, "raw_counts": t.raw}
            if t.raw_x is not None:
                columns["source_X_cm-1"] = t.raw_x
            if p.baseline is not None:
                columns["baseline_counts"] = p.baseline
            if (t.details or {}).get("stage"):
                columns={"X_cm-1":t.x,t.details["stage"]+"_counts":t.shown}
                if t.raw_x is not None and not np.array_equal(t.x,t.raw_x):
                    columns["source_X_cm-1"]=t.raw_x
            else:
                columns["processed_counts"] = p.intensity
            columns["display_" + self.unit] = t.shown
            mask = (t.x >= left) & (t.x <= right) if cropped else slice(None)
            if not len(t.x[mask]):
                raise ValueError(f"{t.label()} 在所選 X 範圍內沒有資料點，請改用完整範圍。")
            for key, values in columns.items():
                headers.append(f"S{t.number} | {t.name} | {key}")
                arrays.append(values[mask])
        return headers, arrays

    def save(self, parent, image, data=True, cropped=False, *, pair=None, publication=None):
        if image is None and not data and publication is None:
            raise ValueError("請選擇至少一種格式")
        parent = Path(parent)
        name = datetime.now().strftime("Raman-%Y%m%d-%H%M%S-%f")
        target = parent / name
        with TemporaryDirectory(dir=parent) as tmp:
            stage = Path(tmp) / name
            stage.mkdir()
            if data:
                headers, arrays = self.columns(cropped)
                with (stage/"spectra.csv").open("w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(headers)
                    writer.writerows(zip_longest(*arrays, fillvalue=""))
            if image is not None and not image.save(str(stage/"plot.png"), "PNG"):
                raise OSError("無法寫入 PNG")
            meta = dict(version=f"RamanStudio {APP_VERSION}", mode=self.mode, display_unit=self.unit,
                        plot_xy=self.bounds, csv_range=("view" if cropped else "full") if data else None,
                        samples=[dict(id=t.number, name=t.name, source=t.source, color=t.color,
                                      asls=asdict(t.preview.recipe),
                                      divisor=float(t.preview.divisor) if self.unit=="relative" and t.preview.divisor is not None else None)
                                 for t in self.traces])
            if pair is not None:
                original,comparison,roots=pair
                for filename,picture in (("original.png",original),("comparison.png",comparison)):
                    if not picture.save(str(stage/filename),"PNG"):
                        raise OSError("無法寫入 "+filename)
                meta["original"]=dict(unit="counts",range="full",sources=roots)
            if self.context is not None:
                meta.update(version=f"RamanStudio {APP_VERSION}", context=self.context)
                for sample,t in zip(meta["samples"],self.traces):
                    sample["details"]=t.details
                    if t.details and "annotations" in t.details:
                        (x1,x2),(y1,y2)=self.bounds
                        sample["details"]=dict(t.details,annotations=[
                            m for m in t.details["annotations"]
                            if x1<=m["x"]<=x2 and y1<=m["y"]<=y2])
                    sample["processing"]=sample.pop("asls")
                    if t.details:
                        sample["divisor"]=t.details["divisor"]
            (stage/"settings.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2,
                                                         allow_nan=False), encoding="utf-8")
            if publication is not None:
                publication(stage)
            if target.exists():
                raise FileExistsError(target)
            stage.rename(target)
        return target
