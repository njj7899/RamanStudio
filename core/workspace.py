"""Physical workspace storage for Raman spectra and processing results."""

from __future__ import annotations

import json
import re
import shutil
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import pandas as pd

from . import app_paths
from .models import ProcessingStatus, Spectrum, SpectrumMetadata

WORKSPACE_SCHEMA_VERSION = 1


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _manifest_path(workspace_path: str | Path) -> Path:
    return Path(workspace_path) / "manifest.json"


def _resolved_workspace_root(root_path: str | Path | None) -> Path:
    if root_path is None:
        return app_paths.workspace_root()
    return Path(root_path).expanduser().resolve()


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
    temporary.replace(path)


def _create_workspace_directories(workspace_path: Path) -> None:
    for directory_name in (
        "uploads",
        "raw",
        "processed",
        "metadata",
        "previews",
        "fitting",
        "exports",
    ):
        (workspace_path / directory_name).mkdir(parents=True, exist_ok=True)


def create_workspace(
    workspace_name: str = "未命名工作階段",
    root_path: str | Path | None = None,
) -> Path:
    """Create an empty physical workspace and return its path."""

    root = _resolved_workspace_root(root_path)
    root.mkdir(parents=True, exist_ok=True)
    workspace_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"
    workspace_path = root / workspace_id
    workspace_path.mkdir(parents=False, exist_ok=False)
    _create_workspace_directories(workspace_path)

    now = _utc_now_iso()
    manifest = {
        "schema_version": WORKSPACE_SCHEMA_VERSION,
        "workspace_id": workspace_id,
        "workspace_name": workspace_name.strip() or "未命名工作階段",
        "created_at": now,
        "updated_at": now,
        "spectra": {},
    }
    _write_json_atomic(_manifest_path(workspace_path), manifest)
    return workspace_path


def load_workspace(workspace_path: str | Path) -> dict[str, Any]:
    """Load and validate a workspace manifest."""

    workspace = Path(workspace_path)
    manifest_path = _manifest_path(workspace)
    if not manifest_path.exists():
        raise FileNotFoundError(f"找不到工作階段索引：{manifest_path}")

    with manifest_path.open("r", encoding="utf-8") as file:
        manifest = json.load(file)

    if manifest.get("schema_version") != WORKSPACE_SCHEMA_VERSION:
        raise ValueError("工作階段版本不相容。")
    if not isinstance(manifest.get("spectra"), dict):
        raise ValueError("工作階段索引格式錯誤。")
    return manifest


def _safe_upload_relative_path(file_name: str) -> Path:
    """Convert a browser-provided relative path into a safe local path."""

    normalized = file_name.replace("\\", "/")
    parts: list[str] = []

    for part in PurePosixPath(normalized).parts:
        if part in {"", ".", "..", "/"}:
            continue
        safe_part = re.sub(r'[<>:"|?*\x00-\x1f]', "_", part).strip()
        if safe_part:
            parts.append(safe_part)

    if not parts:
        raise ValueError("上傳檔案缺少有效檔名。")

    return Path(*parts)


def stage_uploaded_files(
    workspace_path: str | Path,
    uploaded_files: Iterable[tuple[str, bytes]],
) -> list[Path]:
    """Persist browser uploads inside the workspace and return local paths.

    Each input item is a pair of ``(relative_name, file_bytes)``. Directory
    structure supplied by the browser is preserved after path sanitization.
    """

    workspace = Path(workspace_path)
    load_workspace(workspace)
    _create_workspace_directories(workspace)
    upload_root = workspace / "uploads"
    staged_paths: list[Path] = []

    for original_name, content in uploaded_files:
        relative_path = _safe_upload_relative_path(original_name)
        target = upload_root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.exists() and target.read_bytes() != content:
            counter = 2
            while True:
                candidate = target.with_name(
                    f"{target.stem}_{counter}{target.suffix}"
                )
                if not candidate.exists():
                    target = candidate
                    break
                if candidate.read_bytes() == content:
                    target = candidate
                    break
                counter += 1

        target.write_bytes(content)
        staged_paths.append(target)

    return staged_paths


def _metadata_to_dict(metadata: SpectrumMetadata) -> dict[str, Any]:
    data = asdict(metadata)
    data["processing_status"] = metadata.processing_status.value
    return data


def _metadata_from_dict(data: dict[str, Any]) -> SpectrumMetadata:
    copied = dict(data)
    copied["processing_status"] = ProcessingStatus(
        copied.get("processing_status", ProcessingStatus.RAW.value)
    )
    return SpectrumMetadata(**copied)


def save_spectrum_to_workspace(
    workspace_path: str | Path,
    spectrum: Spectrum,
) -> None:
    """Store one spectrum as CSV plus JSON and update the manifest.

    When the spectrum contains a formal processed result, the complete
    ``RamanConfig`` dictionary used to produce it is stored with the spectrum
    metadata. Older workspace entries without this optional field remain
    readable.
    """

    workspace = Path(workspace_path)
    manifest = load_workspace(workspace)
    _create_workspace_directories(workspace)

    spectrum_id = spectrum.metadata.spectrum_id
    raw_relative = Path("raw") / f"{spectrum_id}.csv"
    metadata_relative = Path("metadata") / f"{spectrum_id}.json"
    processed_relative: Path | None = None

    pd.DataFrame(
        {
            "raman_shift_raw": spectrum.x_raw,
            "counts": spectrum.y_raw,
        }
    ).to_csv(workspace / raw_relative, index=False)

    if spectrum.processed_data is not None:
        processed_relative = Path("processed") / f"{spectrum_id}.csv"
        spectrum.processed_data.to_csv(workspace / processed_relative, index=False)

    metadata_payload = {
        "metadata": _metadata_to_dict(spectrum.metadata),
        "x_shift_cm": float(spectrum.x_shift_cm),
        "processing_history": list(spectrum.processing_history),
        "processing_config": spectrum.processing_config,
        "raw_file": raw_relative.as_posix(),
        "processed_file": processed_relative.as_posix() if processed_relative else None,
    }
    _write_json_atomic(workspace / metadata_relative, metadata_payload)

    manifest["spectra"][spectrum_id] = {
        "spectrum_id": spectrum_id,
        "display_name": spectrum.metadata.display_name,
        "source_path": spectrum.metadata.source_path,
        "status": spectrum.metadata.processing_status.value,
        "warning_count": len(spectrum.metadata.warning_messages),
        "warning_messages": list(spectrum.metadata.warning_messages),
        "point_count": spectrum.metadata.point_count,
        "metadata_file": metadata_relative.as_posix(),
        "raw_file": raw_relative.as_posix(),
        "processed_file": processed_relative.as_posix() if processed_relative else None,
    }
    manifest["updated_at"] = _utc_now_iso()
    _write_json_atomic(_manifest_path(workspace), manifest)


def load_spectrum_from_workspace(
    workspace_path: str | Path,
    spectrum_id: str,
) -> Spectrum:
    """Restore one spectrum from the physical workspace."""

    workspace = Path(workspace_path)
    manifest = load_workspace(workspace)
    entry = manifest["spectra"].get(spectrum_id)
    if entry is None:
        raise KeyError(f"工作階段中找不到資料：{spectrum_id}")

    with (workspace / entry["metadata_file"]).open("r", encoding="utf-8") as file:
        payload = json.load(file)

    raw_frame = pd.read_csv(workspace / payload["raw_file"])
    required_raw_columns = {"raman_shift_raw", "counts"}
    if not required_raw_columns.issubset(raw_frame.columns):
        raise ValueError(f"暫存原始資料缺少欄位：{required_raw_columns}")

    processed_data = None
    if payload.get("processed_file"):
        processed_path = workspace / payload["processed_file"]
        if processed_path.exists():
            processed_data = pd.read_csv(processed_path)

    return Spectrum(
        metadata=_metadata_from_dict(payload["metadata"]),
        x_raw=raw_frame["raman_shift_raw"].to_numpy(dtype=float),
        y_raw=raw_frame["counts"].to_numpy(dtype=float),
        processed_data=processed_data,
        x_shift_cm=float(payload.get("x_shift_cm", 0.0)),
        processing_history=list(payload.get("processing_history", [])),
        processing_config=payload.get("processing_config"),
    )


def list_workspace_spectra(workspace_path: str | Path) -> list[dict[str, Any]]:
    """Return lightweight spectrum entries without loading CSV files."""

    manifest = load_workspace(workspace_path)
    return sorted(
        manifest["spectra"].values(),
        key=lambda item: item["display_name"].casefold(),
    )


def remove_spectrum_from_workspace(
    workspace_path: str | Path,
    spectrum_id: str,
) -> None:
    """Remove one cached spectrum and all registered generated files."""

    workspace = Path(workspace_path)
    manifest = load_workspace(workspace)
    entry = manifest["spectra"].pop(spectrum_id, None)
    if entry is None:
        return

    for key in ("metadata_file", "raw_file", "processed_file"):
        relative_path = entry.get(key)
        if relative_path:
            (workspace / relative_path).unlink(missing_ok=True)

    manifest["updated_at"] = _utc_now_iso()
    _write_json_atomic(_manifest_path(workspace), manifest)


def clear_workspace(workspace_path: str | Path) -> None:
    """Remove all spectra and uploads while keeping the workspace available."""

    workspace = Path(workspace_path)
    manifest = load_workspace(workspace)

    for directory_name in (
        "uploads",
        "raw",
        "processed",
        "metadata",
        "previews",
        "fitting",
        "exports",
    ):
        directory = workspace / directory_name
        if directory.exists():
            shutil.rmtree(directory)
    _create_workspace_directories(workspace)

    manifest["spectra"] = {}
    manifest["updated_at"] = _utc_now_iso()
    _write_json_atomic(_manifest_path(workspace), manifest)


def cleanup_old_workspaces(
    root_path: str | Path | None = None,
    maximum_age_days: int = 7,
) -> list[Path]:
    """Delete workspaces whose update time exceeds the age limit."""

    if maximum_age_days < 0:
        raise ValueError("maximum_age_days cannot be negative.")

    root = _resolved_workspace_root(root_path)
    if not root.exists():
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(days=maximum_age_days)
    removed: list[Path] = []

    for workspace in root.iterdir():
        if not workspace.is_dir():
            continue
        try:
            manifest = load_workspace(workspace)
            updated_at = datetime.fromisoformat(manifest["updated_at"])
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            continue

        if updated_at < cutoff:
            shutil.rmtree(workspace)
            removed.append(workspace)

    return removed
