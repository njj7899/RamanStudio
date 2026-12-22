"""Independent processing variants and formal processing results.

This module introduces the v0.4.0 foundation data layer without changing the
current Streamlit workflow yet. Imported spectra remain the immutable source of
truth, while each processing variant stores one confirmed configuration and
may point to an independently stored processing result.
"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from .raman_config import RamanConfig
from .version import APP_VERSION
from .workspace import load_workspace
from .workspace_settings import processing_group_id


PROCESSING_ARTIFACT_SCHEMA_VERSION = 1


class ProcessingNameMode(str, Enum):
    """Whether a processing-data name is maintained automatically or by user."""

    AUTO = "auto"
    CUSTOM = "custom"


class ProcessingSettingStatus(str, Enum):
    """Confirmation state of one processing variant."""

    INCOMPLETE = "incomplete"
    COMPLETE = "complete"


class ProcessingResultStatus(str, Enum):
    """Formal-result state of one processing variant."""

    UNPROCESSED = "unprocessed"
    COMPLETED = "completed"
    STALE = "stale"
    FAILED = "failed"


class EquivalentProcessingVariantError(ValueError):
    """Raised when the same source already has an equivalent full config."""

    def __init__(self, existing_variant_id: str) -> None:
        self.existing_variant_id = str(existing_variant_id)
        super().__init__(
            "同一筆原始資料已存在完整設定相同的處理分支："
            f"{self.existing_variant_id}"
        )


@dataclass(slots=True)
class ProcessingVariant:
    """One named processing configuration derived from an imported spectrum."""

    processing_variant_id: str
    source_spectrum_id: str
    is_primary: bool
    setting_status: ProcessingSettingStatus
    confirmed_config: dict[str, Any] | None
    config_digest: str | None
    processed_display_name: str
    name_mode: ProcessingNameMode
    result_status: ProcessingResultStatus
    active_result_id: str | None
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "processing_variant_id": self.processing_variant_id,
            "source_spectrum_id": self.source_spectrum_id,
            "is_primary": bool(self.is_primary),
            "setting_status": self.setting_status.value,
            "confirmed_config": self.confirmed_config,
            "config_digest": self.config_digest,
            "processed_display_name": self.processed_display_name,
            "name_mode": self.name_mode.value,
            "result_status": self.result_status.value,
            "active_result_id": self.active_result_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProcessingVariant":
        config_data = data.get("confirmed_config")
        normalized = _normalize_config(config_data) if isinstance(config_data, dict) else None
        setting_status = ProcessingSettingStatus(
            data.get("setting_status", ProcessingSettingStatus.INCOMPLETE.value)
        )
        if setting_status is ProcessingSettingStatus.COMPLETE and normalized is None:
            raise ValueError("完成的處理分支缺少 confirmed_config。")
        return cls(
            processing_variant_id=str(data["processing_variant_id"]),
            source_spectrum_id=str(data["source_spectrum_id"]),
            is_primary=bool(data.get("is_primary", False)),
            setting_status=setting_status,
            confirmed_config=normalized,
            config_digest=(
                processing_config_digest(normalized) if normalized is not None else None
            ),
            processed_display_name=_validate_display_name(
                str(data.get("processed_display_name", ""))
            ),
            name_mode=ProcessingNameMode(
                data.get("name_mode", ProcessingNameMode.AUTO.value)
            ),
            result_status=ProcessingResultStatus(
                data.get("result_status", ProcessingResultStatus.UNPROCESSED.value)
            ),
            active_result_id=(
                str(data["active_result_id"])
                if data.get("active_result_id") is not None
                else None
            ),
            created_at=str(data["created_at"]),
            updated_at=str(data["updated_at"]),
        )


@dataclass(slots=True)
class ProcessingResult:
    """One immutable formal result generated from a processing variant."""

    processing_result_id: str
    processing_variant_id: str
    source_spectrum_id: str
    processed_display_name: str
    config_snapshot: dict[str, Any]
    config_digest: str
    data_file: str
    metadata_file: str
    processing_history: list[str]
    warning_messages: list[str]
    software_version: str
    point_count: int
    columns: list[str]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "processing_result_id": self.processing_result_id,
            "processing_variant_id": self.processing_variant_id,
            "source_spectrum_id": self.source_spectrum_id,
            "processed_display_name": self.processed_display_name,
            "config_snapshot": self.config_snapshot,
            "config_digest": self.config_digest,
            "data_file": self.data_file,
            "metadata_file": self.metadata_file,
            "processing_history": list(self.processing_history),
            "warning_messages": list(self.warning_messages),
            "software_version": self.software_version,
            "point_count": int(self.point_count),
            "columns": list(self.columns),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProcessingResult":
        config_snapshot = _normalize_config(dict(data["config_snapshot"]))
        return cls(
            processing_result_id=str(data["processing_result_id"]),
            processing_variant_id=str(data["processing_variant_id"]),
            source_spectrum_id=str(data["source_spectrum_id"]),
            processed_display_name=_validate_display_name(
                str(data["processed_display_name"])
            ),
            config_snapshot=config_snapshot,
            config_digest=processing_config_digest(config_snapshot),
            data_file=str(data["data_file"]),
            metadata_file=str(data["metadata_file"]),
            processing_history=[str(value) for value in data.get("processing_history", [])],
            warning_messages=[str(value) for value in data.get("warning_messages", [])],
            software_version=str(data.get("software_version", "unknown")),
            point_count=int(data.get("point_count", 0)),
            columns=[str(value) for value in data.get("columns", [])],
            created_at=str(data["created_at"]),
        )


@dataclass(frozen=True, slots=True)
class RemovedProcessingVariant:
    processing_variant: ProcessingVariant
    processing_result_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProcessingVariantOverwriteResult:
    survivor: ProcessingVariant
    removed: tuple[RemovedProcessingVariant, ...]
    cleanup_warnings: tuple[str, ...]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store_path(workspace_path: str | Path) -> Path:
    return Path(workspace_path) / "metadata" / "processing_artifacts.json"


def _empty_store() -> dict[str, Any]:
    return {
        "schema_version": PROCESSING_ARTIFACT_SCHEMA_VERSION,
        "variants": {},
        "results": {},
    }


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
    temporary.replace(path)


def _read_store(workspace_path: str | Path) -> dict[str, Any]:
    load_workspace(workspace_path)
    path = _store_path(workspace_path)
    if not path.exists():
        return _empty_store()
    try:
        with path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"處理分支索引無法讀取：{path}") from exc

    if not isinstance(payload, dict):
        raise ValueError("處理分支索引格式錯誤。")
    if payload.get("schema_version") != PROCESSING_ARTIFACT_SCHEMA_VERSION:
        raise ValueError("處理分支索引版本不相容。")
    if not isinstance(payload.get("variants"), dict):
        raise ValueError("處理分支索引缺少 variants。")
    if not isinstance(payload.get("results"), dict):
        raise ValueError("處理分支索引缺少 results。")
    return payload


def _write_store(workspace_path: str | Path, payload: dict[str, Any]) -> None:
    copied = dict(payload)
    copied["schema_version"] = PROCESSING_ARTIFACT_SCHEMA_VERSION
    copied.setdefault("variants", {})
    copied.setdefault("results", {})
    _write_json_atomic(_store_path(workspace_path), copied)


def _normalize_config(config: RamanConfig | dict[str, Any]) -> dict[str, Any]:
    if isinstance(config, RamanConfig):
        return config.to_dict()
    if not isinstance(config, dict):
        raise TypeError("處理設定必須是 RamanConfig 或 dict。")
    return RamanConfig.from_dict(config).to_dict()


def normalize_processing_config(
    config: RamanConfig | dict[str, Any],
) -> dict[str, Any]:
    """Return the canonical complete Raman configuration used by artifacts."""

    return _normalize_config(config)


def get_processing_source_entry(
    workspace_path: str | Path,
    source_spectrum_id: str,
) -> dict[str, Any]:
    """Return one validated source manifest entry for application services."""

    return dict(_source_entry(workspace_path, source_spectrum_id))


def _canonical_config_bytes(config: dict[str, Any]) -> bytes:
    return json.dumps(
        config,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")


def processing_config_digest(config: RamanConfig | dict[str, Any]) -> str:
    """Return a full SHA-256 digest for a normalized complete RamanConfig."""

    normalized = _normalize_config(config)
    return hashlib.sha256(_canonical_config_bytes(normalized)).hexdigest()


def processing_configs_equal(
    first: RamanConfig | dict[str, Any],
    second: RamanConfig | dict[str, Any],
) -> bool:
    """Compare complete normalized configurations rather than display codes."""

    return _normalize_config(first) == _normalize_config(second)


def _validate_display_name(value: str) -> str:
    name = str(value).strip()
    if not name:
        raise ValueError("處理資料名不可為空白。")
    return name


def _source_entry(workspace_path: str | Path, source_spectrum_id: str) -> dict[str, Any]:
    manifest = load_workspace(workspace_path)
    entry = manifest["spectra"].get(str(source_spectrum_id))
    if entry is None:
        raise KeyError(f"工作階段中找不到原始資料：{source_spectrum_id}")
    return entry


def automatic_processing_name(
    source_display_name: str,
    config: RamanConfig | dict[str, Any] | None,
) -> str:
    """Build the hidden auto-name used until a user edits the name directly."""

    source_name = _validate_display_name(source_display_name)
    if config is None:
        return f"{source_name}__未設定"
    normalized = _normalize_config(config)
    return f"{source_name}__{processing_group_id(normalized)}"


def initialize_processing_artifact_store(workspace_path: str | Path) -> None:
    """Create the independent processing store if it does not exist."""

    path = _store_path(workspace_path)
    if path.exists():
        _read_store(workspace_path)
        return
    load_workspace(workspace_path)
    _write_store(workspace_path, _empty_store())


def list_processing_variants(
    workspace_path: str | Path,
    *,
    source_spectrum_id: str | None = None,
) -> list[ProcessingVariant]:
    """List processing variants, optionally restricted to one source."""

    store = _read_store(workspace_path)
    variants = [
        ProcessingVariant.from_dict(dict(value))
        for value in store["variants"].values()
    ]
    if source_spectrum_id is not None:
        source_id = str(source_spectrum_id)
        variants = [item for item in variants if item.source_spectrum_id == source_id]
    return sorted(
        variants,
        key=lambda item: (
            item.source_spectrum_id,
            not item.is_primary,
            item.created_at,
            item.processing_variant_id,
        ),
    )


def get_processing_variant(
    workspace_path: str | Path,
    processing_variant_id: str,
) -> ProcessingVariant:
    store = _read_store(workspace_path)
    data = store["variants"].get(str(processing_variant_id))
    if not isinstance(data, dict):
        raise KeyError(f"工作階段中找不到處理分支：{processing_variant_id}")
    return ProcessingVariant.from_dict(dict(data))


def find_equivalent_processing_variant(
    workspace_path: str | Path,
    source_spectrum_id: str,
    config: RamanConfig | dict[str, Any],
    *,
    exclude_variant_id: str | None = None,
) -> ProcessingVariant | None:
    """Find an equal complete config for the same source using full settings."""

    normalized = _normalize_config(config)
    digest = processing_config_digest(normalized)
    excluded = str(exclude_variant_id) if exclude_variant_id is not None else None
    for variant in list_processing_variants(
        workspace_path,
        source_spectrum_id=str(source_spectrum_id),
    ):
        if variant.processing_variant_id == excluded:
            continue
        if variant.setting_status is not ProcessingSettingStatus.COMPLETE:
            continue
        if variant.config_digest != digest:
            continue
        if variant.confirmed_config == normalized:
            return variant
    return None


def create_processing_variant(
    workspace_path: str | Path,
    source_spectrum_id: str,
    *,
    config: RamanConfig | dict[str, Any] | None = None,
    processed_display_name: str | None = None,
    name_mode: ProcessingNameMode | str | None = None,
    is_primary: bool | None = None,
) -> ProcessingVariant:
    """Create a branch without modifying or duplicating the raw source data."""

    source_id = str(source_spectrum_id)
    source = _source_entry(workspace_path, source_id)
    store = _read_store(workspace_path)
    existing = list_processing_variants(workspace_path, source_spectrum_id=source_id)

    normalized: dict[str, Any] | None = None
    digest: str | None = None
    setting_status = ProcessingSettingStatus.INCOMPLETE
    if config is not None:
        normalized = _normalize_config(config)
        equivalent = find_equivalent_processing_variant(
            workspace_path,
            source_id,
            normalized,
        )
        if equivalent is not None:
            raise EquivalentProcessingVariantError(equivalent.processing_variant_id)
        digest = processing_config_digest(normalized)
        setting_status = ProcessingSettingStatus.COMPLETE

    primary = not existing if is_primary is None else bool(is_primary)
    if primary and any(item.is_primary for item in existing):
        raise ValueError(f"原始資料 {source_id} 已存在主要處理分支。")

    source_name = str(source.get("display_name", source_id))
    inferred_mode = (
        ProcessingNameMode.AUTO
        if processed_display_name is None
        else ProcessingNameMode.CUSTOM
    )
    effective_mode = (
        inferred_mode if name_mode is None else ProcessingNameMode(name_mode)
    )
    if processed_display_name is None:
        display_name = automatic_processing_name(source_name, normalized)
    else:
        display_name = _validate_display_name(processed_display_name)

    now = _utc_now_iso()
    variant = ProcessingVariant(
        processing_variant_id=f"pvar_{uuid.uuid4().hex[:16]}",
        source_spectrum_id=source_id,
        is_primary=primary,
        setting_status=setting_status,
        confirmed_config=normalized,
        config_digest=digest,
        processed_display_name=display_name,
        name_mode=effective_mode,
        result_status=ProcessingResultStatus.UNPROCESSED,
        active_result_id=None,
        created_at=now,
        updated_at=now,
    )
    store["variants"][variant.processing_variant_id] = variant.to_dict()
    _write_store(workspace_path, store)
    return variant


def update_processing_variant_config(
    workspace_path: str | Path,
    processing_variant_id: str,
    config: RamanConfig | dict[str, Any],
) -> ProcessingVariant:
    """Replace a variant config while retaining an existing result as stale."""

    normalized = _normalize_config(config)
    variant = get_processing_variant(workspace_path, processing_variant_id)
    if variant.confirmed_config == normalized:
        return variant

    equivalent = find_equivalent_processing_variant(
        workspace_path,
        variant.source_spectrum_id,
        normalized,
        exclude_variant_id=variant.processing_variant_id,
    )
    if equivalent is not None:
        raise EquivalentProcessingVariantError(equivalent.processing_variant_id)

    store = _read_store(workspace_path)
    variant.confirmed_config = normalized
    variant.config_digest = processing_config_digest(normalized)
    variant.setting_status = ProcessingSettingStatus.COMPLETE
    variant.result_status = (
        ProcessingResultStatus.STALE
        if variant.active_result_id is not None
        else ProcessingResultStatus.UNPROCESSED
    )
    if variant.name_mode is ProcessingNameMode.AUTO:
        source = _source_entry(workspace_path, variant.source_spectrum_id)
        variant.processed_display_name = automatic_processing_name(
            str(source.get("display_name", variant.source_spectrum_id)),
            normalized,
        )
    variant.updated_at = _utc_now_iso()
    store["variants"][variant.processing_variant_id] = variant.to_dict()
    _write_store(workspace_path, store)
    return variant


def save_processing_variant_records(
    workspace_path: str | Path,
    variants: Iterable[ProcessingVariant],
) -> tuple[ProcessingVariant, ...]:
    """Atomically persist existing processing-variant records in one store write."""

    workspace = Path(workspace_path).expanduser().resolve()
    records = tuple(variants)
    if not records:
        return ()
    store = _read_store(workspace)
    for variant in records:
        if variant.processing_variant_id not in store["variants"]:
            raise KeyError(
                f"工作階段中找不到處理分支：{variant.processing_variant_id}"
            )
        _source_entry(workspace, variant.source_spectrum_id)
        store["variants"][variant.processing_variant_id] = variant.to_dict()
    _write_store(workspace, store)
    return records


def mark_processing_variant_attempt_failed(
    workspace_path: str | Path,
    processing_variant_id: str,
) -> ProcessingVariant:
    """Mark a failed attempt without hiding a still-valid completed result."""

    workspace = Path(workspace_path).expanduser().resolve()
    variant = get_processing_variant(workspace, processing_variant_id)
    if (
        variant.result_status is ProcessingResultStatus.COMPLETED
        and variant.active_result_id is not None
        and isinstance(variant.confirmed_config, dict)
    ):
        try:
            active = get_processing_result(workspace, variant.active_result_id)
        except (KeyError, FileNotFoundError, ValueError):
            pass
        else:
            if active.config_digest == processing_config_digest(variant.confirmed_config):
                return variant
    variant.result_status = ProcessingResultStatus.FAILED
    variant.updated_at = _utc_now_iso()
    return save_processing_variant_records(workspace, (variant,))[0]


def overwrite_processing_variant_set(
    workspace_path: str | Path,
    survivor_variant_id: str,
    remove_variant_ids: Iterable[str],
    config: RamanConfig | dict[str, Any],
) -> ProcessingVariantOverwriteResult:
    """Atomically overwrite one source and remove redundant sibling lineage."""

    workspace = Path(workspace_path).expanduser().resolve()
    normalized = _normalize_config(config)
    store = _read_store(workspace)
    final_store = copy.deepcopy(store)

    survivor_raw = final_store["variants"].get(str(survivor_variant_id))
    if not isinstance(survivor_raw, dict):
        raise KeyError(f"工作階段中找不到處理分支：{survivor_variant_id}")
    survivor = ProcessingVariant.from_dict(dict(survivor_raw))
    source = _source_entry(workspace, survivor.source_spectrum_id)

    remove_ids = tuple(
        dict.fromkeys(
            str(value)
            for value in remove_variant_ids
            if str(value) != survivor.processing_variant_id
        )
    )
    removed: list[RemovedProcessingVariant] = []
    orphan_files: list[Path] = []
    for variant_id in remove_ids:
        raw = final_store["variants"].get(variant_id)
        if not isinstance(raw, dict):
            raise KeyError(f"工作階段中找不到處理分支：{variant_id}")
        candidate = ProcessingVariant.from_dict(dict(raw))
        if candidate.source_spectrum_id != survivor.source_spectrum_id:
            raise ValueError("原子覆蓋只能處理同一筆原始資料的分支。")
        if candidate.is_primary:
            raise ValueError("主要處理列不可在覆蓋交易中移除。")

        result_ids = tuple(
            str(result_id)
            for result_id, result_raw in final_store["results"].items()
            if isinstance(result_raw, dict)
            and str(result_raw.get("processing_variant_id")) == variant_id
        )
        for result_id in result_ids:
            result_raw = final_store["results"].pop(result_id)
            if result_raw.get("data_file"):
                orphan_files.append(workspace / str(result_raw["data_file"]))
            if result_raw.get("metadata_file"):
                orphan_files.append(workspace / str(result_raw["metadata_file"]))
        final_store["variants"].pop(variant_id)
        removed.append(RemovedProcessingVariant(candidate, result_ids))

    config_changed = survivor.confirmed_config != normalized
    survivor.confirmed_config = normalized
    survivor.config_digest = processing_config_digest(normalized)
    survivor.setting_status = ProcessingSettingStatus.COMPLETE
    if config_changed:
        survivor.result_status = (
            ProcessingResultStatus.STALE
            if survivor.active_result_id is not None
            else ProcessingResultStatus.UNPROCESSED
        )
    if survivor.name_mode is ProcessingNameMode.AUTO:
        survivor.processed_display_name = automatic_processing_name(
            str(source.get("display_name", survivor.source_spectrum_id)),
            normalized,
        )
    survivor.updated_at = _utc_now_iso()
    final_store["variants"][survivor.processing_variant_id] = survivor.to_dict()

    _write_store(workspace, final_store)

    cleanup_warnings: list[str] = []
    for path in orphan_files:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            cleanup_warnings.append(f"無法清理未引用檔案 {path}: {exc}")

    return ProcessingVariantOverwriteResult(
        survivor=survivor,
        removed=tuple(removed),
        cleanup_warnings=tuple(cleanup_warnings),
    )


def set_processing_variant_name(
    workspace_path: str | Path,
    processing_variant_id: str,
    processed_display_name: str,
) -> ProcessingVariant:
    """Set a user-owned name; uniqueness validation is handled before batches."""

    variant = get_processing_variant(workspace_path, processing_variant_id)
    variant.processed_display_name = _validate_display_name(processed_display_name)
    variant.name_mode = ProcessingNameMode.CUSTOM
    variant.updated_at = _utc_now_iso()
    store = _read_store(workspace_path)
    store["variants"][variant.processing_variant_id] = variant.to_dict()
    _write_store(workspace_path, store)
    return variant


def reset_processing_variant_auto_name(
    workspace_path: str | Path,
    processing_variant_id: str,
) -> ProcessingVariant:
    """Return a custom name to the hidden automatic naming behaviour."""

    variant = get_processing_variant(workspace_path, processing_variant_id)
    source = _source_entry(workspace_path, variant.source_spectrum_id)
    variant.processed_display_name = automatic_processing_name(
        str(source.get("display_name", variant.source_spectrum_id)),
        variant.confirmed_config,
    )
    variant.name_mode = ProcessingNameMode.AUTO
    variant.updated_at = _utc_now_iso()
    store = _read_store(workspace_path)
    store["variants"][variant.processing_variant_id] = variant.to_dict()
    _write_store(workspace_path, store)
    return variant


def save_processing_result(
    workspace_path: str | Path,
    processing_variant_id: str,
    data: pd.DataFrame,
    *,
    config_snapshot: RamanConfig | dict[str, Any] | None = None,
    processing_history: Iterable[str] = (),
    warning_messages: Iterable[str] = (),
    software_version: str = APP_VERSION,
) -> ProcessingResult:
    """Save an immutable formal result in its own CSV and metadata file."""

    if not isinstance(data, pd.DataFrame):
        raise TypeError("正式處理結果必須是 pandas DataFrame。")
    if data.empty:
        raise ValueError("正式處理結果不可為空。")

    workspace = Path(workspace_path)
    variant = get_processing_variant(workspace, processing_variant_id)
    if variant.setting_status is not ProcessingSettingStatus.COMPLETE:
        raise ValueError("未完成設定的處理分支不能產生正式結果。")
    if variant.confirmed_config is None:
        raise ValueError("處理分支缺少 confirmed_config。")
    _source_entry(workspace, variant.source_spectrum_id)
    effective_config = _normalize_config(
        variant.confirmed_config if config_snapshot is None else config_snapshot
    )

    result_id = f"pres_{uuid.uuid4().hex[:16]}"
    data_relative = Path("processed") / "results" / f"{result_id}.csv"
    metadata_relative = (
        Path("metadata") / "processing_results" / f"{result_id}.json"
    )
    data_path = workspace / data_relative
    metadata_path = workspace / metadata_relative
    data_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)

    created_at = _utc_now_iso()
    result = ProcessingResult(
        processing_result_id=result_id,
        processing_variant_id=variant.processing_variant_id,
        source_spectrum_id=variant.source_spectrum_id,
        processed_display_name=variant.processed_display_name,
        config_snapshot=effective_config,
        config_digest=processing_config_digest(effective_config),
        data_file=data_relative.as_posix(),
        metadata_file=metadata_relative.as_posix(),
        processing_history=[str(value) for value in processing_history],
        warning_messages=[str(value) for value in warning_messages],
        software_version=str(software_version),
        point_count=int(len(data)),
        columns=[str(column) for column in data.columns],
        created_at=created_at,
    )

    data_temporary = data_path.with_suffix(data_path.suffix + ".tmp")
    try:
        data.to_csv(data_temporary, index=False)
        data_temporary.replace(data_path)
        _write_json_atomic(metadata_path, result.to_dict())

        store = _read_store(workspace)
        store["results"][result.processing_result_id] = result.to_dict()
        variant.active_result_id = result.processing_result_id
        variant.result_status = ProcessingResultStatus.COMPLETED
        variant.updated_at = created_at
        store["variants"][variant.processing_variant_id] = variant.to_dict()
        _write_store(workspace, store)
    except Exception:
        data_temporary.unlink(missing_ok=True)
        data_path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        raise

    return result


def list_processing_results(
    workspace_path: str | Path,
    *,
    processing_variant_id: str | None = None,
    source_spectrum_id: str | None = None,
) -> list[ProcessingResult]:
    """List immutable processing results with optional lineage filters."""

    store = _read_store(workspace_path)
    results = [
        ProcessingResult.from_dict(dict(value))
        for value in store["results"].values()
    ]
    if processing_variant_id is not None:
        variant_id = str(processing_variant_id)
        results = [item for item in results if item.processing_variant_id == variant_id]
    if source_spectrum_id is not None:
        source_id = str(source_spectrum_id)
        results = [item for item in results if item.source_spectrum_id == source_id]
    return sorted(
        results,
        key=lambda item: (item.created_at, item.processing_result_id),
        reverse=True,
    )


def get_processing_result(
    workspace_path: str | Path,
    processing_result_id: str,
) -> ProcessingResult:
    """Load and validate formal-result metadata without reading its CSV."""

    workspace = Path(workspace_path)
    store = _read_store(workspace)
    entry = store["results"].get(str(processing_result_id))
    if not isinstance(entry, dict):
        raise KeyError(f"工作階段中找不到正式處理結果：{processing_result_id}")
    metadata_path = workspace / str(entry["metadata_file"])
    if not metadata_path.exists():
        raise FileNotFoundError(f"正式處理結果 metadata 遺失：{metadata_path}")
    try:
        with metadata_path.open("r", encoding="utf-8") as file:
            metadata = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"正式處理結果 metadata 無法讀取：{metadata_path}") from exc
    return ProcessingResult.from_dict(metadata)


def load_processing_result_data(
    workspace_path: str | Path,
    processing_result_id: str,
) -> pd.DataFrame:
    """Load one formal result without modifying its source or sibling results."""

    workspace = Path(workspace_path)
    result = get_processing_result(workspace, processing_result_id)
    data_path = workspace / result.data_file
    if not data_path.exists():
        raise FileNotFoundError(f"正式處理結果資料遺失：{data_path}")
    return pd.read_csv(data_path)


def delete_processing_variant(
    workspace_path: str | Path,
    processing_variant_id: str,
    *,
    delete_results: bool = True,
) -> tuple[str, ...]:
    """Delete one non-primary branch and its results without breaking lineage."""

    workspace = Path(workspace_path).expanduser().resolve()
    variant = get_processing_variant(workspace, processing_variant_id)
    if variant.is_primary:
        raise ValueError("主要處理列不可刪除，請改為取消其設定。")

    store = _read_store(workspace)
    result_ids = [
        str(result_id)
        for result_id, raw in store["results"].items()
        if isinstance(raw, dict)
        and str(raw.get("processing_variant_id")) == variant.processing_variant_id
    ]
    if result_ids and not delete_results:
        raise ValueError("此處理分支仍有正式結果，不能留下斷裂的來源關係。")

    files: list[Path] = []
    for result_id in result_ids:
        raw = store["results"].pop(result_id)
        if raw.get("data_file"):
            files.append(workspace / str(raw["data_file"]))
        if raw.get("metadata_file"):
            files.append(workspace / str(raw["metadata_file"]))

    store["variants"].pop(variant.processing_variant_id, None)
    _write_store(workspace, store)
    for result_path in files:
        result_path.unlink(missing_ok=True)
    return tuple(result_ids)
