"""Safe, verifiable workspace bundle export and import."""

from __future__ import annotations

import codecs
import hashlib
import json
import re
import shutil
import stat
import tempfile
import uuid
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable

import pandas as pd

from . import app_paths
from .output_lineage import normalize_output_source_refs
from .processing_artifacts import (
    list_processing_results,
    list_processing_variants,
)
from .processing_result_service import load_processing_result_spectrum
from .raman_config import RamanConfig
from .preferences_package import (
    PREFERENCES_COMPONENT_MANIFEST,
    PreferencesApplyResult,
    apply_preferences_component,
    stage_preferences_component,
    validate_preferences_component,
)
from .version import APP_VERSION
from .workspace import (
    WORKSPACE_SCHEMA_VERSION,
    load_spectrum_from_workspace,
    load_workspace,
)

PACKAGE_TYPE = "raman_workspace_bundle"
PACKAGE_SCHEMA_VERSION = 1
PACKAGE_MANIFEST_NAME = "package_manifest.json"
WORKSPACE_COMPONENT_TYPE = "raman_workspace"
WORKSPACE_COMPONENT_SCHEMA_VERSION = 1
WORKSPACE_COMPONENT_ROOT = "workspace"
WORKSPACE_COMPONENT_MANIFEST = "component_manifest.json"
WORKSPACE_DATA_ROOT = "data"
PREFERENCES_COMPONENT_ROOT = "preferences"
STANDARD_WORKSPACE_DIRECTORIES = (
    "uploads",
    "raw",
    "processed",
    "metadata",
    "previews",
    "fitting",
    "exports",
)
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
_WINDOWS_INVALID_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_WORKSPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,160}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class WorkspacePackageError(ValueError):
    """Raised when a workspace package is unsafe, invalid, or incompatible."""


@dataclass(frozen=True, slots=True)
class PackageSafetyLimits:
    maximum_file_count: int = 20_000
    maximum_single_file_size: int = 4 * 1024**3
    maximum_total_uncompressed_size: int = 20 * 1024**3
    maximum_compression_ratio: float = 1_000.0
    compression_ratio_minimum_size: int = 1024**2
    maximum_manifest_size: int = 8 * 1024**2


@dataclass(frozen=True, slots=True)
class PackageFileRecord:
    path: str
    size_bytes: int
    sha256: str
    role: str = "file"


@dataclass(frozen=True, slots=True)
class WorkspacePackageInfo:
    package_path: Path
    package_id: str
    application_version: str
    exported_at: str
    workspace_id: str
    workspace_name: str
    workspace_schema_version: int
    includes_preferences: bool
    file_count: int
    total_size_bytes: int


@dataclass(frozen=True, slots=True)
class WorkspacePackageExportResult:
    package_path: Path
    info: WorkspacePackageInfo
    preferences_requested: bool
    preferences_included: bool


@dataclass(frozen=True, slots=True)
class WorkspacePackageImportResult:
    workspace_path: Path
    workspace_id: str
    workspace_name: str
    original_workspace_id: str
    created_copy: bool
    package_id: str
    preferences_available: bool


@dataclass(frozen=True, slots=True)
class _ArchiveMember:
    normalized_name: str
    info: zipfile.ZipInfo


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_stream(file_object: Any) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: file_object.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspacePackageError(f"{label} 無法讀取：{path}") from exc
    if not isinstance(payload, dict):
        raise WorkspacePackageError(f"{label} 必須是 JSON 物件：{path}")
    return payload


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)


def _safe_output_name(name: str) -> str:
    cleaned = _WINDOWS_INVALID_RE.sub("_", str(name)).strip().rstrip(". ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "Workspace"
    if cleaned.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:80]


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _resolve_destination(
    destination_path: str | Path,
    *,
    workspace_name: str,
    workspace_path: Path,
) -> Path:
    requested = Path(destination_path).expanduser().resolve()
    if requested.suffix.lower() == ".zip":
        destination = requested
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            raise FileExistsError(f"輸出檔案已存在：{destination}")
    else:
        requested.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = f"Raman-Workspace-{_safe_output_name(workspace_name)}-{timestamp}"
        destination = requested / f"{base}.zip"
        counter = 2
        while destination.exists():
            destination = requested / f"{base}-{counter}.zip"
            counter += 1

    if _is_relative_to(destination, workspace_path):
        raise WorkspacePackageError("工作區封裝不可輸出到來源工作區內部。")
    return destination


def _copy_workspace_snapshot(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    for entry in sorted(source.rglob("*"), key=lambda value: value.as_posix().casefold()):
        if entry.is_symlink():
            raise WorkspacePackageError(f"工作區包含不允許的符號連結：{entry}")
        relative = entry.relative_to(source)
        target = destination / relative
        if entry.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif entry.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(entry, target)
        else:
            raise WorkspacePackageError(f"工作區包含不支援的特殊檔案：{entry}")


def _portable_source_path(value: Any, original_workspace: Path) -> Any:
    if not isinstance(value, str) or not value:
        return value
    normalized = value.replace("\\", "/")
    windows_path = PureWindowsPath(value)
    posix_path = PurePosixPath(normalized)
    is_absolute = windows_path.is_absolute() or posix_path.is_absolute()
    if not is_absolute:
        safe_parts = [part for part in posix_path.parts if part not in {"", ".", ".."}]
        return "/".join(safe_parts) if safe_parts else posix_path.name

    try:
        local_path = Path(value).expanduser().resolve()
        if _is_relative_to(local_path, original_workspace):
            return local_path.relative_to(original_workspace).as_posix()
    except (OSError, RuntimeError, ValueError):
        pass

    if windows_path.name:
        return windows_path.name
    return posix_path.name


def _redact_workspace_source_paths(snapshot: Path, original_workspace: Path) -> None:
    manifest_path = snapshot / "manifest.json"
    manifest = _read_json_object(manifest_path, "工作區索引")
    spectra = manifest.get("spectra", {})
    if isinstance(spectra, dict):
        for entry in spectra.values():
            if isinstance(entry, dict) and "source_path" in entry:
                entry["source_path"] = _portable_source_path(
                    entry["source_path"],
                    original_workspace,
                )
    _write_json(manifest_path, manifest)

    metadata_root = snapshot / "metadata"
    if not metadata_root.exists():
        return
    for metadata_path in metadata_root.rglob("*.json"):
        if metadata_path.is_symlink() or not metadata_path.is_file():
            raise WorkspacePackageError(f"工作區 metadata 包含不支援項目：{metadata_path}")
        payload = _read_json_object(metadata_path, "光譜 metadata")
        metadata = payload.get("metadata")
        if isinstance(metadata, dict) and "source_path" in metadata:
            metadata["source_path"] = _portable_source_path(
                metadata["source_path"],
                original_workspace,
            )
            _write_json(metadata_path, payload)


def _safe_workspace_relative_path(value: Any, label: str) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise WorkspacePackageError(f"工作區索引缺少有效的 {label}。")
    normalized = value.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_PREFIX_RE.match(normalized):
        raise WorkspacePackageError(f"工作區索引包含絕對路徑：{value}")
    path = PurePosixPath(normalized)
    if any(part in {"", ".", ".."} for part in path.parts):
        raise WorkspacePackageError(f"工作區索引包含非法相對路徑：{value}")
    return path


def _workspace_file(
    workspace_root: Path,
    root_resolved: Path,
    value: Any,
    label: str,
) -> Path:
    relative = _safe_workspace_relative_path(value, label)
    target = (workspace_root / Path(*relative.parts)).resolve()
    if not _is_relative_to(target, root_resolved) or not target.is_file():
        raise WorkspacePackageError(f"工作區缺少{label}：{relative.as_posix()}")
    return target


def _validate_processing_artifact_data(
    workspace_root: Path,
    spectra: dict[str, Any],
) -> None:
    store_path = workspace_root / "metadata" / "processing_artifacts.json"
    if not store_path.exists():
        return
    try:
        variants = list_processing_variants(workspace_root)
        results = list_processing_results(workspace_root)
    except Exception as exc:
        raise WorkspacePackageError("Processing Artifact 索引驗證失敗。") from exc

    variant_map = {item.processing_variant_id: item for item in variants}
    result_map = {item.processing_result_id: item for item in results}
    primary_counts: dict[str, int] = {}
    for variant in variants:
        if variant.source_spectrum_id not in spectra:
            raise WorkspacePackageError(
                f"處理分支指向不存在的原始資料：{variant.processing_variant_id}"
            )
        if variant.is_primary:
            primary_counts[variant.source_spectrum_id] = (
                primary_counts.get(variant.source_spectrum_id, 0) + 1
            )
        if variant.confirmed_config is not None:
            try:
                RamanConfig.from_dict(variant.confirmed_config)
            except Exception as exc:
                raise WorkspacePackageError(
                    f"處理分支設定無法讀取：{variant.processing_variant_id}"
                ) from exc
        if variant.active_result_id is not None:
            active = result_map.get(variant.active_result_id)
            if active is None:
                raise WorkspacePackageError(
                    f"處理分支指向不存在的目前結果：{variant.processing_variant_id}"
                )
            if (
                active.processing_variant_id != variant.processing_variant_id
                or active.source_spectrum_id != variant.source_spectrum_id
            ):
                raise WorkspacePackageError(
                    f"處理分支與目前結果 lineage 不一致：{variant.processing_variant_id}"
                )
    if any(count > 1 for count in primary_counts.values()):
        raise WorkspacePackageError("同一原始資料存在多個主要處理分支。")

    root_resolved = workspace_root.resolve()
    for result in results:
        variant = variant_map.get(result.processing_variant_id)
        if variant is None:
            raise WorkspacePackageError(
                f"處理結果指向不存在的分支：{result.processing_result_id}"
            )
        if result.source_spectrum_id not in spectra:
            raise WorkspacePackageError(
                f"處理結果指向不存在的原始資料：{result.processing_result_id}"
            )
        if variant.source_spectrum_id != result.source_spectrum_id:
            raise WorkspacePackageError(
                f"處理結果 lineage 不一致：{result.processing_result_id}"
            )
        data_path = _workspace_file(
            workspace_root,
            root_resolved,
            result.data_file,
            "處理結果 CSV",
        )
        metadata_path = _workspace_file(
            workspace_root,
            root_resolved,
            result.metadata_file,
            "處理結果 metadata",
        )
        metadata = _read_json_object(metadata_path, "處理結果 metadata")
        required_equal = {
            "processing_result_id": result.processing_result_id,
            "processing_variant_id": result.processing_variant_id,
            "source_spectrum_id": result.source_spectrum_id,
            "data_file": result.data_file,
            "metadata_file": result.metadata_file,
        }
        for field, expected in required_equal.items():
            if str(metadata.get(field)) != str(expected):
                raise WorkspacePackageError(
                    f"處理結果 metadata 欄位不一致：{result.processing_result_id} / {field}"
                )
        try:
            metadata_config = RamanConfig.from_dict(metadata["config_snapshot"]).to_dict()
        except Exception as exc:
            raise WorkspacePackageError(
                f"處理結果設定快照無法讀取：{result.processing_result_id}"
            ) from exc
        if metadata_config != result.config_snapshot:
            raise WorkspacePackageError(
                f"處理結果設定快照與索引不一致：{result.processing_result_id}"
            )
        try:
            frame = pd.read_csv(data_path)
        except Exception as exc:
            raise WorkspacePackageError(
                f"處理結果 CSV 無法讀取：{result.processing_result_id}"
            ) from exc
        if len(frame) != result.point_count:
            raise WorkspacePackageError(
                f"處理結果資料列數不一致：{result.processing_result_id}"
            )
        if [str(column) for column in frame.columns] != result.columns:
            raise WorkspacePackageError(
                f"處理結果欄位不一致：{result.processing_result_id}"
            )
        try:
            loaded = load_processing_result_spectrum(
                workspace_root,
                result.processing_result_id,
            )
        except Exception as exc:
            raise WorkspacePackageError(
                f"處理結果無法重新載入：{result.processing_result_id}"
            ) from exc
        if loaded.processed_data is None or len(loaded.processed_data) != result.point_count:
            raise WorkspacePackageError(
                f"處理結果重新載入後資料不一致：{result.processing_result_id}"
            )


def _validate_output_data(
    workspace_root: Path,
    manifest: dict[str, Any],
) -> None:
    outputs = manifest.get("outputs", {})
    if not isinstance(outputs, dict):
        raise WorkspacePackageError("工作區 outputs 索引格式不正確。")
    root_resolved = workspace_root.resolve()
    for output_id, entry in outputs.items():
        if not isinstance(output_id, str) or not isinstance(entry, dict):
            raise WorkspacePackageError("工作區 Output 索引格式不正確。")
        if str(entry.get("output_id")) != output_id:
            raise WorkspacePackageError(f"輸出成果 ID 索引不一致：{output_id}")
        image_path = _workspace_file(
            workspace_root,
            root_resolved,
            entry.get("image_file"),
            "輸出成果圖片",
        )
        data_path = _workspace_file(
            workspace_root,
            root_resolved,
            entry.get("data_file"),
            "輸出成果 CSV",
        )
        metadata_path = _workspace_file(
            workspace_root,
            root_resolved,
            entry.get("metadata_file"),
            "輸出成果 metadata",
        )
        del image_path
        metadata = _read_json_object(metadata_path, "輸出成果 metadata")
        if str(metadata.get("output_id")) != output_id:
            raise WorkspacePackageError(f"輸出成果 metadata ID 不一致：{output_id}")
        if str(metadata.get("output_type")) != str(entry.get("output_type")):
            raise WorkspacePackageError(f"輸出成果類型不一致：{output_id}")

        formal_refs = metadata.get("source_refs")
        if not isinstance(formal_refs, list):
            formal_refs = entry.get("source_refs")
        if isinstance(formal_refs, list) and formal_refs:
            try:
                normalized_refs = normalize_output_source_refs(formal_refs)
            except Exception as exc:
                raise WorkspacePackageError(
                    f"輸出成果 source_refs 無效：{output_id}"
                ) from exc
            entry_refs = entry.get("source_refs")
            if isinstance(entry_refs, list) and entry_refs:
                try:
                    if normalize_output_source_refs(entry_refs) != normalized_refs:
                        raise WorkspacePackageError(
                            f"輸出成果 source_refs 索引不一致：{output_id}"
                        )
                except WorkspacePackageError:
                    raise
                except Exception as exc:
                    raise WorkspacePackageError(
                        f"輸出成果 source_refs 索引無效：{output_id}"
                    ) from exc
        parameters = metadata.get("parameters")
        lineage = parameters.get("source_lineage") if isinstance(parameters, dict) else None
        if isinstance(lineage, list) and lineage:
            try:
                normalize_output_source_refs(lineage, require_display_name=False)
            except Exception as exc:
                raise WorkspacePackageError(
                    f"輸出成果舊 lineage 無效：{output_id}"
                ) from exc

        try:
            frame = pd.read_csv(data_path)
        except Exception as exc:
            raise WorkspacePackageError(f"輸出成果 CSV 無法讀取：{output_id}") from exc
        expected_rows = metadata.get("row_count", entry.get("row_count"))
        if expected_rows is not None and int(expected_rows) != len(frame):
            raise WorkspacePackageError(f"輸出成果資料列數不一致：{output_id}")
        canonical_bytes = data_path.read_bytes()
        if canonical_bytes.startswith(codecs.BOM_UTF8):
            canonical_bytes = canonical_bytes[len(codecs.BOM_UTF8):]
        expected_data_sha1 = metadata.get("data_sha1", entry.get("data_sha1"))
        if expected_data_sha1 and hashlib.sha1(canonical_bytes).hexdigest() != expected_data_sha1:
            raise WorkspacePackageError(f"輸出成果 CSV SHA-1 不一致：{output_id}")

        origin_value = entry.get("origin_data_file") or metadata.get("origin_data_file")
        if origin_value:
            origin_path = _workspace_file(
                workspace_root,
                root_resolved,
                origin_value,
                "輸出成果 Origin CSV",
            )
            expected_origin_sha1 = metadata.get(
                "origin_data_sha1",
                entry.get("origin_data_sha1"),
            )
            if (
                expected_origin_sha1
                and hashlib.sha1(origin_path.read_bytes()).hexdigest()
                != expected_origin_sha1
            ):
                raise WorkspacePackageError(
                    f"輸出成果 Origin CSV SHA-1 不一致：{output_id}"
                )


def _validate_workspace_data(workspace_root: Path) -> dict[str, Any]:
    try:
        manifest = load_workspace(workspace_root)
    except Exception as exc:
        raise WorkspacePackageError("工作區 manifest 驗證失敗。") from exc

    workspace_id = manifest.get("workspace_id")
    if not isinstance(workspace_id, str) or not _WORKSPACE_ID_RE.fullmatch(workspace_id):
        raise WorkspacePackageError("工作區 ID 格式不正確。")
    if not isinstance(manifest.get("workspace_name"), str):
        raise WorkspacePackageError("工作區名稱格式不正確。")

    spectra = manifest.get("spectra")
    if not isinstance(spectra, dict):
        raise WorkspacePackageError("工作區 spectra 索引格式不正確。")

    root_resolved = workspace_root.resolve()
    for spectrum_id, entry in spectra.items():
        if not isinstance(spectrum_id, str) or not isinstance(entry, dict):
            raise WorkspacePackageError("工作區光譜索引格式不正確。")
        if entry.get("spectrum_id") != spectrum_id:
            raise WorkspacePackageError("工作區光譜 ID 索引不一致。")
        for field in ("metadata_file", "raw_file"):
            relative = _safe_workspace_relative_path(entry.get(field), field)
            target = (workspace_root / Path(*relative.parts)).resolve()
            if not _is_relative_to(target, root_resolved) or not target.is_file():
                raise WorkspacePackageError(f"工作區缺少必要檔案：{relative.as_posix()}")
        processed = entry.get("processed_file")
        if processed:
            relative = _safe_workspace_relative_path(processed, "processed_file")
            target = (workspace_root / Path(*relative.parts)).resolve()
            if not _is_relative_to(target, root_resolved) or not target.is_file():
                raise WorkspacePackageError(f"工作區缺少處理結果：{relative.as_posix()}")
        try:
            load_spectrum_from_workspace(workspace_root, spectrum_id)
        except Exception as exc:
            raise WorkspacePackageError(f"工作區光譜無法讀回：{spectrum_id}") from exc
    _validate_processing_artifact_data(workspace_root, spectra)
    _validate_output_data(workspace_root, manifest)
    folder = workspace_root / "fitting"
    if folder.exists() and any(p.is_file() for p in folder.rglob("*")):
        raise WorkspacePackageError("此版本不支援含擬合結果的工作區，請保留原始檔案。")
    return manifest


def _file_records(root: Path, *, role_prefix: str) -> list[PackageFileRecord]:
    records: list[PackageFileRecord] = []
    for path in sorted(root.rglob("*"), key=lambda value: value.as_posix().casefold()):
        if path.is_symlink():
            raise WorkspacePackageError(f"封裝來源包含符號連結：{path}")
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            records.append(
                PackageFileRecord(
                    path=relative,
                    size_bytes=path.stat().st_size,
                    sha256=_sha256_file(path),
                    role=f"{role_prefix}_file",
                )
            )
        elif not path.is_dir():
            raise WorkspacePackageError(f"封裝來源包含特殊檔案：{path}")
    return records


def _directory_records(root: Path) -> list[str]:
    return [
        path.relative_to(root).as_posix()
        for path in sorted(root.rglob("*"), key=lambda value: value.as_posix().casefold())
        if path.is_dir()
    ]


def _write_workspace_component(component_root: Path, snapshot_root: Path) -> dict[str, Any]:
    manifest = _validate_workspace_data(snapshot_root)
    records = _file_records(snapshot_root, role_prefix="workspace")
    component_manifest = {
        "component_type": WORKSPACE_COMPONENT_TYPE,
        "component_schema_version": WORKSPACE_COMPONENT_SCHEMA_VERSION,
        "workspace_schema_version": manifest["schema_version"],
        "workspace_id": manifest["workspace_id"],
        "workspace_name": manifest["workspace_name"],
        "source_paths_redacted": True,
        "data_root": WORKSPACE_DATA_ROOT,
        "summary": {
            "file_count": len(records),
            "total_size_bytes": sum(record.size_bytes for record in records),
        },
        "files": [asdict(record) for record in records],
        "directories": _directory_records(snapshot_root),
        "extensions": {},
    }
    _write_json(component_root / WORKSPACE_COMPONENT_MANIFEST, component_manifest)
    return component_manifest


def _validate_file_record_payload(value: Any, label: str) -> PackageFileRecord:
    if not isinstance(value, dict):
        raise WorkspacePackageError(f"{label} 的檔案紀錄格式不正確。")
    path = value.get("path")
    size = value.get("size_bytes")
    digest = value.get("sha256")
    role = value.get("role", "file")
    if not isinstance(path, str) or not path:
        raise WorkspacePackageError(f"{label} 的檔案路徑無效。")
    if not isinstance(size, int) or size < 0:
        raise WorkspacePackageError(f"{label} 的檔案大小無效。")
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
        raise WorkspacePackageError(f"{label} 的 SHA-256 無效。")
    if not isinstance(role, str):
        raise WorkspacePackageError(f"{label} 的檔案角色無效。")
    return PackageFileRecord(path=path, size_bytes=size, sha256=digest, role=role)


def _validate_component_records(component_root: Path, manifest: dict[str, Any]) -> None:
    data_root_name = manifest.get("data_root")
    if data_root_name != WORKSPACE_DATA_ROOT:
        raise WorkspacePackageError("工作區元件的 data_root 不正確。")
    data_root = component_root / WORKSPACE_DATA_ROOT
    if not data_root.is_dir():
        raise WorkspacePackageError("工作區元件缺少 data 目錄。")

    record_values = manifest.get("files")
    if not isinstance(record_values, list):
        raise WorkspacePackageError("工作區元件缺少檔案清單。")
    records = [
        _validate_file_record_payload(value, "工作區元件")
        for value in record_values
    ]
    record_map: dict[str, PackageFileRecord] = {}
    for record in records:
        relative = _safe_workspace_relative_path(record.path, "component file")
        normalized = relative.as_posix()
        key = normalized.casefold()
        if key in record_map:
            raise WorkspacePackageError("工作區元件包含重複檔案紀錄。")
        record_map[key] = PackageFileRecord(
            path=normalized,
            size_bytes=record.size_bytes,
            sha256=record.sha256,
            role=record.role,
        )

    actual_files = {
        path.relative_to(data_root).as_posix().casefold(): path
        for path in data_root.rglob("*")
        if path.is_file() and not path.is_symlink()
    }
    if set(actual_files) != set(record_map):
        raise WorkspacePackageError("工作區元件的實際檔案與索引不一致。")
    for key, path in actual_files.items():
        record = record_map[key]
        if path.stat().st_size != record.size_bytes:
            raise WorkspacePackageError(f"工作區元件檔案大小不符：{record.path}")
        if _sha256_file(path) != record.sha256:
            raise WorkspacePackageError(f"工作區元件 SHA-256 驗證失敗：{record.path}")

    summary = manifest.get("summary")
    if not isinstance(summary, dict):
        raise WorkspacePackageError("工作區元件缺少摘要。")
    if summary.get("file_count") != len(records):
        raise WorkspacePackageError("工作區元件檔案數量不一致。")
    if summary.get("total_size_bytes") != sum(record.size_bytes for record in records):
        raise WorkspacePackageError("工作區元件總大小不一致。")


def _validate_workspace_component(component_root: Path) -> dict[str, Any]:
    manifest = _read_json_object(
        component_root / WORKSPACE_COMPONENT_MANIFEST,
        "工作區元件索引",
    )
    if manifest.get("component_type") != WORKSPACE_COMPONENT_TYPE:
        raise WorkspacePackageError("工作區元件類型不正確。")
    if manifest.get("component_schema_version") != WORKSPACE_COMPONENT_SCHEMA_VERSION:
        raise WorkspacePackageError("工作區元件版本不相容。")
    if manifest.get("workspace_schema_version") != WORKSPACE_SCHEMA_VERSION:
        raise WorkspacePackageError("工作區 Schema 版本不相容。")
    if manifest.get("source_paths_redacted") is not True:
        raise WorkspacePackageError("工作區元件未標示完成本機路徑清理。")
    _validate_component_records(component_root, manifest)
    workspace_manifest = _validate_workspace_data(component_root / WORKSPACE_DATA_ROOT)
    if manifest.get("workspace_id") != workspace_manifest.get("workspace_id"):
        raise WorkspacePackageError("工作區元件 ID 與 manifest 不一致。")
    if manifest.get("workspace_name") != workspace_manifest.get("workspace_name"):
        raise WorkspacePackageError("工作區元件名稱與 manifest 不一致。")
    return manifest


def _validate_windows_component(part: str) -> None:
    if not part or part in {".", ".."}:
        raise WorkspacePackageError("ZIP 包含空白或父層路徑。")
    if _WINDOWS_INVALID_RE.search(part):
        raise WorkspacePackageError(f"ZIP 路徑含 Windows 非法字元：{part}")
    if part.endswith((" ", ".")):
        raise WorkspacePackageError(f"ZIP 路徑尾端含空白或句點：{part}")
    if part.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        raise WorkspacePackageError(f"ZIP 路徑使用 Windows 保留名稱：{part}")


def _normalize_archive_name(name: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name:
        raise WorkspacePackageError("ZIP 包含無效檔名。")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_PREFIX_RE.match(normalized):
        raise WorkspacePackageError(f"ZIP 包含絕對路徑：{name}")
    path = PurePosixPath(normalized.rstrip("/"))
    if path.is_absolute() or not path.parts:
        raise WorkspacePackageError(f"ZIP 包含無效路徑：{name}")
    for part in path.parts:
        _validate_windows_component(part)
    return path.as_posix()


def _archive_member_is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_IFMT(mode) == stat.S_IFLNK


def _archive_member_is_special(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    file_type = stat.S_IFMT(mode)
    return file_type not in {0, stat.S_IFREG, stat.S_IFDIR}


def _scan_archive(
    archive: zipfile.ZipFile,
    limits: PackageSafetyLimits,
) -> list[_ArchiveMember]:
    members: list[_ArchiveMember] = []
    seen: set[str] = set()
    file_count = 0
    total_size = 0

    for info in archive.infolist():
        normalized = _normalize_archive_name(info.filename)
        key = normalized.casefold()
        if key in seen:
            raise WorkspacePackageError(f"ZIP 包含重複或大小寫衝突路徑：{normalized}")
        seen.add(key)
        if info.flag_bits & 0x1:
            raise WorkspacePackageError(f"不支援加密 ZIP 項目：{normalized}")
        if _archive_member_is_symlink(info):
            raise WorkspacePackageError(f"ZIP 包含符號連結：{normalized}")
        if _archive_member_is_special(info):
            raise WorkspacePackageError(f"ZIP 包含特殊檔案：{normalized}")

        if not info.is_dir():
            file_count += 1
            total_size += info.file_size
            if file_count > limits.maximum_file_count:
                raise WorkspacePackageError("ZIP 檔案數量超過安全限制。")
            if info.file_size > limits.maximum_single_file_size:
                raise WorkspacePackageError(f"ZIP 單一檔案超過安全限制：{normalized}")
            if total_size > limits.maximum_total_uncompressed_size:
                raise WorkspacePackageError("ZIP 解壓縮總大小超過安全限制。")
            if info.file_size >= limits.compression_ratio_minimum_size:
                if info.compress_size <= 0:
                    raise WorkspacePackageError(f"ZIP 壓縮比例異常：{normalized}")
                if info.file_size / info.compress_size > limits.maximum_compression_ratio:
                    raise WorkspacePackageError(f"ZIP 壓縮比例超過安全限制：{normalized}")
        members.append(_ArchiveMember(normalized, info))
    return members


def _read_archive_manifest(
    archive: zipfile.ZipFile,
    members: Iterable[_ArchiveMember],
    limits: PackageSafetyLimits,
) -> dict[str, Any]:
    manifest_member = next(
        (
            member
            for member in members
            if member.normalized_name == PACKAGE_MANIFEST_NAME and not member.info.is_dir()
        ),
        None,
    )
    if manifest_member is None:
        raise WorkspacePackageError("ZIP 缺少 package_manifest.json。")
    if manifest_member.info.file_size > limits.maximum_manifest_size:
        raise WorkspacePackageError("package_manifest.json 超過安全大小限制。")
    try:
        with archive.open(manifest_member.info, "r") as file:
            payload = json.loads(file.read().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError, zipfile.BadZipFile) as exc:
        raise WorkspacePackageError("package_manifest.json 無法讀取。") from exc
    if not isinstance(payload, dict):
        raise WorkspacePackageError("package_manifest.json 必須是 JSON 物件。")
    return payload


def _manifest_file_records(manifest: dict[str, Any]) -> list[PackageFileRecord]:
    values = manifest.get("files")
    if not isinstance(values, list):
        raise WorkspacePackageError("套件索引缺少檔案清單。")
    records = [_validate_file_record_payload(value, "套件") for value in values]
    seen: set[str] = set()
    normalized_records: list[PackageFileRecord] = []
    for record in records:
        normalized = _normalize_archive_name(record.path)
        if normalized == PACKAGE_MANIFEST_NAME:
            raise WorkspacePackageError("package manifest 不可列入自己的雜湊清單。")
        key = normalized.casefold()
        if key in seen:
            raise WorkspacePackageError("套件索引包含重複檔案紀錄。")
        seen.add(key)
        normalized_records.append(
            PackageFileRecord(
                path=normalized,
                size_bytes=record.size_bytes,
                sha256=record.sha256,
                role=record.role,
            )
        )
    return normalized_records


def _validate_package_manifest_structure(
    manifest: dict[str, Any],
    members: Iterable[_ArchiveMember],
    *,
    verify_hashes: bool,
    archive: zipfile.ZipFile,
) -> WorkspacePackageInfo:
    if manifest.get("package_type") != PACKAGE_TYPE:
        raise WorkspacePackageError("套件類型不是 Raman 工作區封裝。")
    if manifest.get("package_schema_version") != PACKAGE_SCHEMA_VERSION:
        raise WorkspacePackageError("套件 Schema 版本不相容。")

    package_id = manifest.get("package_id")
    application_version = manifest.get("application_version")
    exported_at = manifest.get("exported_at")
    workspace = manifest.get("workspace")
    components = manifest.get("components")
    if not isinstance(package_id, str) or not package_id:
        raise WorkspacePackageError("套件缺少 package_id。")
    if not isinstance(application_version, str) or not application_version:
        raise WorkspacePackageError("套件缺少應用程式版本。")
    if not isinstance(exported_at, str) or not exported_at:
        raise WorkspacePackageError("套件缺少匯出時間。")
    if not isinstance(workspace, dict):
        raise WorkspacePackageError("套件缺少工作區摘要。")
    if not isinstance(components, list):
        raise WorkspacePackageError("套件缺少 component 清單。")

    component_names: set[str] = set()
    for component in components:
        if not isinstance(component, dict):
            raise WorkspacePackageError("套件 component 紀錄格式不正確。")
        name = component.get("name")
        manifest_path = component.get("manifest")
        if name not in {WORKSPACE_COMPONENT_ROOT, PREFERENCES_COMPONENT_ROOT}:
            raise WorkspacePackageError(f"套件包含不支援的 component：{name}")
        if name in component_names:
            raise WorkspacePackageError("套件包含重複 component。")
        component_names.add(name)
        expected_manifest = (
            f"{WORKSPACE_COMPONENT_ROOT}/{WORKSPACE_COMPONENT_MANIFEST}"
            if name == WORKSPACE_COMPONENT_ROOT
            else f"{PREFERENCES_COMPONENT_ROOT}/{PREFERENCES_COMPONENT_MANIFEST}"
        )
        if manifest_path != expected_manifest:
            raise WorkspacePackageError(f"component manifest 路徑不正確：{name}")
    if WORKSPACE_COMPONENT_ROOT not in component_names:
        raise WorkspacePackageError("套件缺少必要的 workspace component。")

    records = _manifest_file_records(manifest)
    member_map = {
        member.normalized_name.casefold(): member
        for member in members
        if not member.info.is_dir() and member.normalized_name != PACKAGE_MANIFEST_NAME
    }
    record_map = {record.path.casefold(): record for record in records}
    if set(member_map) != set(record_map):
        raise WorkspacePackageError("ZIP 實際檔案與 package manifest 不一致。")

    for key, member in member_map.items():
        record = record_map[key]
        if member.info.file_size != record.size_bytes:
            raise WorkspacePackageError(f"套件檔案大小不符：{record.path}")
        if verify_hashes:
            try:
                with archive.open(member.info, "r") as file:
                    digest = _sha256_stream(file)
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                raise WorkspacePackageError(f"套件檔案無法讀取：{record.path}") from exc
            if digest != record.sha256:
                raise WorkspacePackageError(f"套件 SHA-256 驗證失敗：{record.path}")

    summary = manifest.get("summary")
    if not isinstance(summary, dict):
        raise WorkspacePackageError("套件缺少摘要。")
    total_size = sum(record.size_bytes for record in records)
    if summary.get("file_count") != len(records):
        raise WorkspacePackageError("套件檔案數量摘要不一致。")
    if summary.get("total_size_bytes") != total_size:
        raise WorkspacePackageError("套件總大小摘要不一致。")

    workspace_id = workspace.get("workspace_id")
    workspace_name = workspace.get("workspace_name")
    workspace_schema = workspace.get("workspace_schema_version")
    if not isinstance(workspace_id, str) or not _WORKSPACE_ID_RE.fullmatch(workspace_id):
        raise WorkspacePackageError("套件工作區 ID 無效。")
    if not isinstance(workspace_name, str):
        raise WorkspacePackageError("套件工作區名稱無效。")
    if workspace_schema != WORKSPACE_SCHEMA_VERSION:
        raise WorkspacePackageError("套件工作區 Schema 版本不相容。")

    return WorkspacePackageInfo(
        package_path=Path(archive.filename).resolve(),
        package_id=package_id,
        application_version=application_version,
        exported_at=exported_at,
        workspace_id=workspace_id,
        workspace_name=workspace_name,
        workspace_schema_version=workspace_schema,
        includes_preferences=PREFERENCES_COMPONENT_ROOT in component_names,
        file_count=len(records),
        total_size_bytes=total_size,
    )


def _safe_extract(
    archive: zipfile.ZipFile,
    members: Iterable[_ArchiveMember],
    destination: Path,
) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    root = destination.resolve()
    for member in members:
        target = (destination / Path(*PurePosixPath(member.normalized_name).parts)).resolve()
        if not _is_relative_to(target, root):
            raise WorkspacePackageError(f"ZIP 解壓縮路徑越界：{member.normalized_name}")
        if member.info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with archive.open(member.info, "r") as source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
            raise WorkspacePackageError(f"ZIP 項目解壓縮失敗：{member.normalized_name}") from exc


def _open_and_validate_archive(
    package_path: Path,
    limits: PackageSafetyLimits,
    *,
    verify_hashes: bool,
) -> tuple[WorkspacePackageInfo, dict[str, Any], list[_ArchiveMember]]:
    try:
        with zipfile.ZipFile(package_path, "r") as archive:
            members = _scan_archive(archive, limits)
            manifest = _read_archive_manifest(archive, members, limits)
            info = _validate_package_manifest_structure(
                manifest,
                members,
                verify_hashes=verify_hashes,
                archive=archive,
            )
            return info, manifest, members
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise WorkspacePackageError(f"工作區封裝不是可讀取的 ZIP：{package_path}") from exc


def inspect_workspace_package(
    package_path: str | Path,
    *,
    safety_limits: PackageSafetyLimits | None = None,
) -> WorkspacePackageInfo:
    """Inspect package structure and safety limits without hashing every file."""

    path = Path(package_path).expanduser().resolve()
    limits = safety_limits or PackageSafetyLimits()
    info, _, _ = _open_and_validate_archive(path, limits, verify_hashes=False)
    return info


def _validate_extracted_components(extracted_root: Path, info: WorkspacePackageInfo) -> None:
    workspace_manifest = _validate_workspace_component(
        extracted_root / WORKSPACE_COMPONENT_ROOT
    )
    if workspace_manifest.get("workspace_id") != info.workspace_id:
        raise WorkspacePackageError("頂層與工作區元件的 workspace_id 不一致。")
    if workspace_manifest.get("workspace_name") != info.workspace_name:
        raise WorkspacePackageError("頂層與工作區元件的 workspace_name 不一致。")
    preferences_root = extracted_root / PREFERENCES_COMPONENT_ROOT
    if info.includes_preferences:
        validate_preferences_component(preferences_root)
    elif preferences_root.exists():
        raise WorkspacePackageError("套件含未登記的 preferences component。")


def validate_workspace_package(
    package_path: str | Path,
    *,
    safety_limits: PackageSafetyLimits | None = None,
) -> WorkspacePackageInfo:
    """Fully verify hashes, extract safely to staging, and validate components."""

    path = Path(package_path).expanduser().resolve()
    limits = safety_limits or PackageSafetyLimits()
    info, _, members = _open_and_validate_archive(path, limits, verify_hashes=True)
    with tempfile.TemporaryDirectory(prefix="raman-package-validate-") as temporary:
        extracted = Path(temporary) / "package"
        with zipfile.ZipFile(path, "r") as archive:
            _safe_extract(archive, members, extracted)
        _validate_extracted_components(extracted, info)
    return info


def _write_zip(source_root: Path, destination: Path) -> None:
    with zipfile.ZipFile(
        destination,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        allowZip64=True,
    ) as archive:
        for path in sorted(
            source_root.rglob("*"),
            key=lambda value: (not value.is_dir(), value.as_posix().casefold()),
        ):
            if path.is_symlink():
                raise WorkspacePackageError(f"封裝 staging 包含符號連結：{path}")
            relative = path.relative_to(source_root).as_posix()
            if path.is_dir():
                archive.writestr(f"{relative.rstrip('/')}/", b"")
            elif path.is_file():
                archive.write(path, relative)
            else:
                raise WorkspacePackageError(f"封裝 staging 包含特殊檔案：{path}")


def export_workspace_package(
    workspace_path: str | Path,
    destination_path: str | Path,
    *,
    include_preferences: bool = False,
    preferences_path: str | Path | None = None,
    safety_limits: PackageSafetyLimits | None = None,
) -> WorkspacePackageExportResult:
    """Export one complete workspace and optionally bundle preferences separately."""

    workspace = Path(workspace_path).expanduser().resolve()
    if not workspace.is_dir():
        raise WorkspacePackageError(f"找不到工作區：{workspace}")
    source_manifest = _validate_workspace_data(workspace)
    destination = _resolve_destination(
        destination_path,
        workspace_name=source_manifest["workspace_name"],
        workspace_path=workspace,
    )
    limits = safety_limits or PackageSafetyLimits()
    package_id = uuid.uuid4().hex
    exported_at = _utc_now_iso()
    temporary_zip = destination.with_name(
        f".{destination.name}.{uuid.uuid4().hex[:8]}.tmp"
    )

    try:
        with tempfile.TemporaryDirectory(
            prefix="raman-package-export-",
            dir=str(destination.parent),
        ) as temporary:
            package_root = Path(temporary) / "package"
            package_root.mkdir()
            workspace_component = package_root / WORKSPACE_COMPONENT_ROOT
            workspace_component.mkdir()
            snapshot = workspace_component / WORKSPACE_DATA_ROOT
            _copy_workspace_snapshot(workspace, snapshot)
            for directory in STANDARD_WORKSPACE_DIRECTORIES:
                (snapshot / directory).mkdir(parents=True, exist_ok=True)
            _redact_workspace_source_paths(snapshot, workspace)
            workspace_component_manifest = _write_workspace_component(
                workspace_component,
                snapshot,
            )

            preferences_included = False
            if include_preferences:
                preferences_info = stage_preferences_component(
                    package_root / PREFERENCES_COMPONENT_ROOT,
                    source_path=preferences_path,
                )
                preferences_included = preferences_info is not None

            component_entries = [
                {
                    "name": WORKSPACE_COMPONENT_ROOT,
                    "type": WORKSPACE_COMPONENT_TYPE,
                    "schema_version": WORKSPACE_COMPONENT_SCHEMA_VERSION,
                    "manifest": (
                        f"{WORKSPACE_COMPONENT_ROOT}/{WORKSPACE_COMPONENT_MANIFEST}"
                    ),
                }
            ]
            if preferences_included:
                component_entries.append(
                    {
                        "name": PREFERENCES_COMPONENT_ROOT,
                        "type": "raman_preferences",
                        "schema_version": 1,
                        "manifest": (
                            f"{PREFERENCES_COMPONENT_ROOT}/"
                            f"{PREFERENCES_COMPONENT_MANIFEST}"
                        ),
                    }
                )

            top_records = [
                PackageFileRecord(
                    path=path.relative_to(package_root).as_posix(),
                    size_bytes=path.stat().st_size,
                    sha256=_sha256_file(path),
                    role=(
                        "component_manifest"
                        if path.name == WORKSPACE_COMPONENT_MANIFEST
                        else "component_file"
                    ),
                )
                for path in sorted(
                    package_root.rglob("*"),
                    key=lambda value: value.as_posix().casefold(),
                )
                if path.is_file() and path.name != PACKAGE_MANIFEST_NAME
            ]
            package_manifest = {
                "package_type": PACKAGE_TYPE,
                "package_schema_version": PACKAGE_SCHEMA_VERSION,
                "package_id": package_id,
                "application_version": APP_VERSION,
                "exported_at": exported_at,
                "workspace": {
                    "workspace_schema_version": workspace_component_manifest[
                        "workspace_schema_version"
                    ],
                    "workspace_id": workspace_component_manifest["workspace_id"],
                    "workspace_name": workspace_component_manifest["workspace_name"],
                    "created_at": source_manifest.get("created_at"),
                    "updated_at": source_manifest.get("updated_at"),
                },
                "components": component_entries,
                "summary": {
                    "file_count": len(top_records),
                    "total_size_bytes": sum(
                        record.size_bytes for record in top_records
                    ),
                },
                "files": [asdict(record) for record in top_records],
                "extensions": {},
            }
            _write_json(package_root / PACKAGE_MANIFEST_NAME, package_manifest)
            _write_zip(package_root, temporary_zip)

        info = validate_workspace_package(
            temporary_zip,
            safety_limits=limits,
        )
        temporary_zip.replace(destination)
        final_info = WorkspacePackageInfo(
            package_path=destination,
            package_id=info.package_id,
            application_version=info.application_version,
            exported_at=info.exported_at,
            workspace_id=info.workspace_id,
            workspace_name=info.workspace_name,
            workspace_schema_version=info.workspace_schema_version,
            includes_preferences=info.includes_preferences,
            file_count=info.file_count,
            total_size_bytes=info.total_size_bytes,
        )
        return WorkspacePackageExportResult(
            package_path=destination,
            info=final_info,
            preferences_requested=include_preferences,
            preferences_included=preferences_included,
        )
    except Exception:
        temporary_zip.unlink(missing_ok=True)
        raise


def _new_workspace_id() -> str:
    return f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"


def _write_import_identity(
    workspace_path: Path,
    *,
    new_workspace_id: str,
    original_workspace_id: str,
    package_id: str,
    created_copy: bool,
) -> None:
    manifest_path = workspace_path / "manifest.json"
    manifest = _read_json_object(manifest_path, "匯入工作區索引")
    manifest["workspace_id"] = new_workspace_id
    manifest["imported_at"] = _utc_now_iso()
    manifest["imported_package_id"] = package_id
    if created_copy:
        manifest["imported_from_workspace_id"] = original_workspace_id
    temporary = manifest_path.with_suffix(".json.tmp")
    _write_json(temporary, manifest)
    temporary.replace(manifest_path)


def _extract_validated_package(
    package_path: Path,
    destination: Path,
    limits: PackageSafetyLimits,
) -> WorkspacePackageInfo:
    info, _, members = _open_and_validate_archive(
        package_path,
        limits,
        verify_hashes=True,
    )
    with zipfile.ZipFile(package_path, "r") as archive:
        _safe_extract(archive, members, destination)
    _validate_extracted_components(destination, info)
    return info


def import_workspace_package(
    package_path: str | Path,
    *,
    workspace_root_path: str | Path | None = None,
    safety_limits: PackageSafetyLimits | None = None,
) -> WorkspacePackageImportResult:
    """Import only the workspace component; existing workspaces are never overwritten."""

    package = Path(package_path).expanduser().resolve()
    root = (
        Path(workspace_root_path).expanduser().resolve()
        if workspace_root_path is not None
        else app_paths.workspace_root()
    )
    root.mkdir(parents=True, exist_ok=True)
    limits = safety_limits or PackageSafetyLimits()

    with tempfile.TemporaryDirectory(prefix="raman-package-import-") as temporary:
        extracted = Path(temporary) / "package"
        info = _extract_validated_package(package, extracted, limits)
        source_workspace = (
            extracted / WORKSPACE_COMPONENT_ROOT / WORKSPACE_DATA_ROOT
        )
        original_id = info.workspace_id
        target_id = original_id
        created_copy = (root / target_id).exists()
        if created_copy:
            target_id = _new_workspace_id()
            while (root / target_id).exists():
                target_id = _new_workspace_id()

        staging = root / f".importing-{uuid.uuid4().hex}"
        target = root / target_id
        try:
            shutil.copytree(source_workspace, staging)
            for directory in STANDARD_WORKSPACE_DIRECTORIES:
                (staging / directory).mkdir(parents=True, exist_ok=True)
            _write_import_identity(
                staging,
                new_workspace_id=target_id,
                original_workspace_id=original_id,
                package_id=info.package_id,
                created_copy=created_copy,
            )
            _validate_workspace_data(staging)
            if target.exists():
                raise WorkspacePackageError(f"匯入目的工作區已存在：{target}")
            staging.replace(target)
        except Exception:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            raise

    return WorkspacePackageImportResult(
        workspace_path=target,
        workspace_id=target_id,
        workspace_name=info.workspace_name,
        original_workspace_id=original_id,
        created_copy=created_copy,
        package_id=info.package_id,
        preferences_available=info.includes_preferences,
    )


def apply_preferences_from_workspace_package(
    package_path: str | Path,
    *,
    target_path: str | Path | None = None,
    backup_root: str | Path | None = None,
    safety_limits: PackageSafetyLimits | None = None,
) -> PreferencesApplyResult:
    """Apply the optional preferences component as a separate transaction."""

    package = Path(package_path).expanduser().resolve()
    limits = safety_limits or PackageSafetyLimits()
    with tempfile.TemporaryDirectory(prefix="raman-preferences-import-") as temporary:
        extracted = Path(temporary) / "package"
        info = _extract_validated_package(package, extracted, limits)
        if not info.includes_preferences:
            raise WorkspacePackageError("此工作區封裝不包含個人預設。")
        return apply_preferences_component(
            extracted / PREFERENCES_COMPONENT_ROOT,
            target_path=target_path,
            backup_root=backup_root,
        )
