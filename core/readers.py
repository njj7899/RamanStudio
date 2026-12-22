"""Unified Raman spectrum file readers and folder scanning utilities."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from .models import FileScanResult, Spectrum, SpectrumMetadata
from .raman_config import ReaderConfig


class SpectrumReadError(ValueError):
    """Raised when a file cannot be interpreted as a Raman spectrum."""


_HEADER_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "exposure_s": (
        re.compile(
            r"Exposure\s*Time\s*(?:\(\s*(?:secs?|seconds?)\s*\))?\s*[:=]\s*"
            r"([0-9]+(?:\.[0-9]+)?)",
            re.I,
        ),
        re.compile(
            r"(?:Integration|Acquisition)\s*Time\s*"
            r"(?:\(\s*(?:secs?|seconds?)\s*\))?\s*[:=]\s*"
            r"([0-9]+(?:\.[0-9]+)?)",
            re.I,
        ),
        re.compile(r"曝光時間\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)", re.I),
    ),
    "accumulations": (
        re.compile(r"Number\s*of\s*Accumulations\s*[:=]\s*([0-9]+)", re.I),
        re.compile(r"Accumulations?\s*[:=]\s*([0-9]+)", re.I),
        re.compile(r"累積次數\s*[:=]\s*([0-9]+)", re.I),
    ),
}


def _normalize_extensions(extensions: Iterable[str]) -> set[str]:
    return {
        extension.lower() if extension.startswith(".") else f".{extension.lower()}"
        for extension in extensions
    }


def scan_folder(
    folder_path: str | Path,
    include_subfolders: bool = True,
    allowed_extensions: Iterable[str] = (".txt", ".asc", ".csv", ".xlsx"),
) -> list[FileScanResult]:
    """Scan a folder and return supported Raman data files."""

    root = Path(folder_path).expanduser()
    if not root.exists():
        raise FileNotFoundError(f"找不到資料夾：{root}")
    if not root.is_dir():
        raise NotADirectoryError(f"指定路徑不是資料夾：{root}")

    allowed = _normalize_extensions(allowed_extensions)
    iterator = root.rglob("*") if include_subfolders else root.glob("*")
    results: list[FileScanResult] = []

    for path in iterator:
        if not path.is_file():
            continue
        if path.name.startswith("~$") or path.name.startswith("."):
            continue

        extension = path.suffix.lower()
        if extension not in allowed:
            continue

        try:
            size_bytes = path.stat().st_size
            status = "ready" if size_bytes > 0 else "invalid"
            message = "" if size_bytes > 0 else "檔案是空的。"
        except OSError as exc:
            size_bytes = 0
            status = "invalid"
            message = f"無法讀取檔案資訊：{exc}"

        results.append(
            FileScanResult(
                path=str(path.resolve()),
                file_name=path.name,
                extension=extension,
                size_bytes=size_bytes,
                status=status,
                message=message,
            )
        )

    return sorted(results, key=lambda item: (item.file_name.lower(), item.path.lower()))


def parse_header_params(text: str) -> tuple[float | None, int | None]:
    """Extract acquisition time and accumulation count from instrument text."""

    exposure_s: float | None = None
    accumulations: int | None = None

    for pattern in _HEADER_PATTERNS["exposure_s"]:
        match = pattern.search(text)
        if match:
            exposure_s = float(match.group(1))
            break

    for pattern in _HEADER_PATTERNS["accumulations"]:
        match = pattern.search(text)
        if match:
            accumulations = int(match.group(1))
            break

    return exposure_s, accumulations


def _read_text_with_fallback(path: Path) -> tuple[str, str]:
    encodings = ("utf-8-sig", "utf-8", "cp950", "big5", "latin-1")
    last_error: UnicodeDecodeError | None = None

    for encoding in encodings:
        try:
            return path.read_text(encoding=encoding), encoding
        except UnicodeDecodeError as exc:
            last_error = exc

    raise SpectrumReadError(f"無法辨識文字編碼：{last_error}")


def _columns(records):
    rows = []
    pair = None
    width = None
    for record in records:
        parts = [str(v).strip() for v in record]
        if not any(parts):
            continue
        if not rows:
            xs = [i for i,v in enumerate(parts) if re.match(r"^(?:x|raman|shift|wavenumber|波數)(?:\b|_)",v,re.I)]
            ys = [i for i,v in enumerate(parts) if re.match(r"^(?:y|intensity|counts?|強度)(?:\b|_)",v,re.I)]
            if len(xs)==len(ys)==1:
                pair = xs[0],ys[0]
                width = len(parts)
                continue
        def number(i):
            try:
                return float(parts[i])
            except (ValueError,IndexError):
                return np.nan
        x,y = map(number, pair or (0,1))
        if not rows and pair is None and (len(parts)<2 or np.isnan(x) and np.isnan(y)):
            continue
        if not rows and pair is None and np.isnan(x) and parts[0] and parts[0].lower()!="nan":
            continue
        if any(parts[width or 2:]):
            raise SpectrumReadError("無法確定資料欄位。請只保留兩欄，或標明 X、Y 表頭並移除千分位逗號。")
        rows.append((x,y))
    if not rows:
        raise SpectrumReadError("檔案中找不到可辨識的兩欄數值資料。")
    return tuple(np.asarray(rows,dtype=float).T)


def _parse_numeric_text(text: str) -> tuple[np.ndarray, np.ndarray]:
    import csv
    def records():
        for line in text.lstrip("\ufeff").splitlines():
            if not line.strip() or line.lstrip().startswith(("#","//")):
                continue
            sep = next((s for s in ("\t",";",",") if s in line),None)
            if sep=="," and re.match(r"^\s*[+-]?[\d.]+\s+[+-]?\d+,\d",line):
                raise SpectrumReadError("數字含逗號，請移除千分位並使用小數點。")
            yield next(csv.reader([line],delimiter=sep,skipinitialspace=True)) if sep else line.split()
    return _columns(records())


def _read_excel(path: Path) -> tuple[np.ndarray, np.ndarray, str]:
    try:
        frame = pd.read_excel(path, header=None, dtype=object)
    except Exception as exc:
        raise SpectrumReadError(f"Excel 檔案讀取失敗：{exc}") from exc

    if frame.empty or frame.shape[1] < 2:
        raise SpectrumReadError("Excel 檔案中找不到至少兩欄資料。")

    x,y = _columns(frame.fillna("").itertuples(index=False,name=None))
    header_text = "\n".join(
        " ".join(str(value) for value in row if pd.notna(value))
        for row in frame.head(100).itertuples(index=False, name=None)
    )
    return x, y, header_text


def _clean_spectrum_arrays(
    x: np.ndarray,
    y: np.ndarray, options=None,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    warnings: list[str] = []
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)

    if x.ndim != 1 or y.ndim != 1 or x.size != y.size:
        raise SpectrumReadError("X、Y 資料長度不一致。")

    options = options or {}
    finite_mask = np.isfinite(x) & np.isfinite(y)
    removed_non_finite = int((~finite_mask).sum())
    if removed_non_finite and options.get("finite"):
        raise SpectrumReadError("存在無效數值，依設定停止匯入")
    if removed_non_finite:
        warnings.append(f"已移除 {removed_non_finite} 筆非數值或無限值資料。")
    x = x[finite_mask]
    y = y[finite_mask]

    non_negative_mask = np.ones(len(x), dtype=bool) if options.get("negative") else x >= 0
    removed_negative = int((~non_negative_mask).sum())
    if removed_negative:
        warnings.append(f"已移除 {removed_negative} 筆負 Raman shift 資料。")
    x = x[non_negative_mask]
    y = y[non_negative_mask]

    for key,mask,title in (("zero", y==0, "零強度"), ("intensity", y<0, "負強度")):
        action=options.get(key,0)
        if action and mask.any():
            warnings.append(f"{title} {mask.sum()} 點，已"+("排除" if action==1 else "歸零"))
            if action==1:
                x,y=x[~mask],y[~mask]
            else:
                y=np.maximum(y,0)
    if x.size < 2:
        raise SpectrumReadError("有效光譜資料不足兩點。")

    order = np.argsort(x, kind="stable")
    if not np.array_equal(order, np.arange(x.size)):
        warnings.append("X 軸原本不是遞增排列，已自動排序。")
    x = x[order]
    y = y[order]

    if np.unique(x).size != x.size:
        duplicate_count = int(x.size - np.unique(x).size)
        frame = pd.DataFrame({"x": x, "y": y})
        method=("mean","first","last")[options.get("duplicates",0)]
        grouped = frame.groupby("x", as_index=False, sort=True)["y"].agg(method)
        x = grouped["x"].to_numpy(dtype=float)
        y = grouped["y"].to_numpy(dtype=float)
        warnings.append(f"發現 {duplicate_count} 筆重複 X 值，已合併（{method}）。" if method!="mean" else f"發現 {duplicate_count} 筆重複 X 值，已以平均強度合併。")

    if x.size < 2:
        raise SpectrumReadError("至少需要兩個不同的 X 值。")
    return x, y, warnings


def _make_spectrum_id(path: Path) -> str:
    normalized = str(path.resolve()).casefold().encode("utf-8")
    return hashlib.sha1(normalized).hexdigest()[:12]


def load_spectrum(
    file_path: str | Path,
    config: ReaderConfig | None = None, *, options=None,
) -> Spectrum:
    """Read one supported Raman file into the common Spectrum model."""

    config = config or ReaderConfig()
    path = Path(file_path).expanduser()

    if not path.exists():
        raise FileNotFoundError(f"找不到檔案：{path}")
    if not path.is_file():
        raise SpectrumReadError(f"指定路徑不是檔案：{path}")
    if path.stat().st_size == 0:
        raise SpectrumReadError("檔案是空的。")

    extension = path.suffix.lower()
    if extension not in set(config.allowed_extensions):
        supported = "、".join(config.allowed_extensions)
        raise SpectrumReadError(
            f"不支援 {extension or '無副檔名'} 格式；目前支援：{supported}"
        )

    read_warnings: list[str] = []
    source_text = ""

    if extension == ".xlsx":
        x, y, source_text = _read_excel(path)
    else:
        source_text, encoding = _read_text_with_fallback(path)
        x, y = _parse_numeric_text(source_text)
        if encoding not in {"utf-8", "utf-8-sig"}:
            read_warnings.append(f"檔案使用 {encoding} 編碼讀取。")

    x, y, clean_warnings = _clean_spectrum_arrays(x, y, options)
    exposure_s, accumulations = parse_header_params(source_text)

    metadata = SpectrumMetadata(
        spectrum_id=_make_spectrum_id(path),
        display_name=path.stem,
        source_path=str(path.resolve()),
        batch_name=path.parent.name,
        exposure_s=exposure_s if exposure_s is not None else config.default_exposure_s,
        accumulations=(
            accumulations if accumulations is not None else config.default_accumulations
        ),
        intensity_unit="counts",
    )

    if exposure_s is None:
        metadata.add_warning(
            "檔案中找不到曝光時間，已套用預設值 "
            f"{config.default_exposure_s:g} 秒。若啟用 counts/s，程式會使用此值換算；"
            "請確認實際量測條件，否則不同資料間的強度比較可能失真。"
        )
    if accumulations is None:
        metadata.add_warning(
            "檔案中找不到累積次數，已套用預設值 "
            f"{config.default_accumulations} 次。若啟用 counts/s，程式會使用此值換算；"
            "請確認實際量測條件，否則不同資料間的強度比較可能失真。"
        )

    for warning in read_warnings + clean_warnings:
        metadata.add_warning(warning)

    return Spectrum(metadata=metadata, x_raw=x, y_raw=y)
