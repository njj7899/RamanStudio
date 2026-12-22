"""Downstream access to immutable processing results.

This module is the Node 4 bridge between the processing-variant store and the
existing plotting/data APIs.  It deliberately keeps formal results immutable:
active-result selection belongs to a variant, while every result retains its
own name, configuration and data snapshot.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from .models import ProcessingStatus, Spectrum, SpectrumMetadata
from .processing_artifacts import (
    ProcessingResult,
    ProcessingResultStatus,
    ProcessingSettingStatus,
    ProcessingVariant,
    _read_store,
    _utc_now_iso,
    _write_store,
    get_processing_result,
    list_processing_results,
    list_processing_variants,
    load_processing_result_data,
)
from .raman_config import RamanConfig
from .workspace import list_workspace_spectra, load_spectrum_from_workspace, load_workspace
from .workspace_settings import processing_group_id, processing_summary


class ProcessingResultLineageError(ValueError):
    """Raised when a result, variant and source no longer form valid lineage."""


@dataclass(frozen=True, slots=True)
class ProcessingResultRecord:
    """Lightweight result row used by plotting and workspace-management UIs."""

    processing_result_id: str
    processing_variant_id: str
    source_spectrum_id: str
    processed_display_name: str
    original_display_name: str
    setting_group: str
    processing_summary: str
    point_count: int
    warning_count: int
    software_version: str
    created_at: str
    is_active: bool
    is_eligible_for_analysis: bool
    variant_result_status: ProcessingResultStatus
    data_file: str
    metadata_file: str
    config_digest: str


@dataclass(frozen=True, slots=True)
class ProcessingResultDeletion:
    """Outcome of deleting one immutable result."""

    processing_result_id: str
    processing_variant_id: str
    source_spectrum_id: str
    was_active: bool
    removed_files: tuple[str, ...]


def _source_entries(workspace_path: str | Path) -> dict[str, dict[str, Any]]:
    return {
        str(entry["spectrum_id"]): entry
        for entry in list_workspace_spectra(workspace_path)
    }


def _validate_lineage(
    variants: dict[str, ProcessingVariant],
    results: dict[str, ProcessingResult],
    sources: dict[str, dict[str, Any]],
) -> None:
    for variant in variants.values():
        if variant.source_spectrum_id not in sources:
            raise ProcessingResultLineageError(
                f"處理分支 {variant.processing_variant_id} 的原始資料不存在："
                f"{variant.source_spectrum_id}"
            )
        if variant.active_result_id is None:
            continue
        result = results.get(variant.active_result_id)
        if result is None:
            raise ProcessingResultLineageError(
                f"處理分支 {variant.processing_variant_id} 指向不存在的目前結果："
                f"{variant.active_result_id}"
            )
        if result.processing_variant_id != variant.processing_variant_id:
            raise ProcessingResultLineageError(
                f"目前結果 {result.processing_result_id} 不屬於指向它的處理分支。"
            )

    for result in results.values():
        variant = variants.get(result.processing_variant_id)
        if variant is None:
            raise ProcessingResultLineageError(
                f"正式結果 {result.processing_result_id} 的處理分支不存在："
                f"{result.processing_variant_id}"
            )
        if result.source_spectrum_id != variant.source_spectrum_id:
            raise ProcessingResultLineageError(
                f"正式結果 {result.processing_result_id} 與處理分支的原始資料不一致。"
            )
        if result.source_spectrum_id not in sources:
            raise ProcessingResultLineageError(
                f"正式結果 {result.processing_result_id} 的原始資料不存在："
                f"{result.source_spectrum_id}"
            )


def list_processing_result_records(
    workspace_path: str | Path,
    *,
    include_history: bool = True,
) -> tuple[ProcessingResultRecord, ...]:
    """Return validated formal results with active/history state.

    ``include_history=False`` returns only results that are both the variant's
    active result and currently completed.  Stale, failed and unprocessed
    variants never enter normal plotting/analysis selection.
    """

    workspace = Path(workspace_path).expanduser().resolve()
    load_workspace(workspace)
    sources = _source_entries(workspace)
    variants = {
        item.processing_variant_id: item
        for item in list_processing_variants(workspace)
    }
    results = {
        item.processing_result_id: item
        for item in list_processing_results(workspace)
    }
    _validate_lineage(variants, results, sources)

    records: list[ProcessingResultRecord] = []
    for result in results.values():
        variant = variants[result.processing_variant_id]
        source = sources[result.source_spectrum_id]
        is_active = variant.active_result_id == result.processing_result_id
        eligible = (
            is_active
            and variant.result_status is ProcessingResultStatus.COMPLETED
            and variant.setting_status is ProcessingSettingStatus.COMPLETE
        )
        if not include_history and not eligible:
            continue
        records.append(
            ProcessingResultRecord(
                processing_result_id=result.processing_result_id,
                processing_variant_id=result.processing_variant_id,
                source_spectrum_id=result.source_spectrum_id,
                processed_display_name=result.processed_display_name,
                original_display_name=str(
                    source.get("display_name", result.source_spectrum_id)
                ),
                setting_group=processing_group_id(result.config_snapshot),
                processing_summary=processing_summary(result.config_snapshot),
                point_count=int(result.point_count),
                warning_count=len(result.warning_messages),
                software_version=result.software_version,
                created_at=result.created_at,
                is_active=is_active,
                is_eligible_for_analysis=eligible,
                variant_result_status=variant.result_status,
                data_file=result.data_file,
                metadata_file=result.metadata_file,
                config_digest=result.config_digest,
            )
        )

    return tuple(
        sorted(
            records,
            key=lambda item: (
                item.original_display_name.casefold(),
                not item.is_active,
                item.processed_display_name.casefold(),
                item.created_at,
                item.processing_result_id,
            ),
        )
    )


def list_active_processing_results(
    workspace_path: str | Path,
) -> tuple[ProcessingResultRecord, ...]:
    """Return only current, completed results eligible for normal analysis."""

    return list_processing_result_records(workspace_path, include_history=False)


def active_processing_result_count(
    workspace_path: str | Path,
    *,
    legacy_fallback: bool = True,
) -> int:
    """Return the count used by workflow navigation and the global status bar.

    Once a v0.4 processing-artifact store exists, it is authoritative even when
    legacy ``processed_file`` entries remain for compatibility.  A workspace
    without the new store may still use the v0.3 processed-file count.
    """

    workspace = Path(workspace_path).expanduser().resolve()
    active_count = len(list_active_processing_results(workspace))
    store_path = workspace / "metadata" / "processing_artifacts.json"
    if store_path.exists() or not legacy_fallback:
        return active_count
    return sum(
        bool(entry.get("processed_file"))
        for entry in list_workspace_spectra(workspace)
    )


def _result_x_bounds(data) -> tuple[float | None, float | None]:
    for column in ("raman_shift_aligned", "raman_shift", "raman_shift_raw"):
        if column not in data.columns:
            continue
        values = data[column].to_numpy(dtype=float)
        finite = values[np.isfinite(values)]
        if finite.size:
            return float(np.min(finite)), float(np.max(finite))
    return None, None


def load_processing_result_spectrum(
    workspace_path: str | Path,
    processing_result_id: str,
) -> Spectrum:
    """Adapt one immutable result to the existing Spectrum plotting contract."""

    workspace = Path(workspace_path).expanduser().resolve()
    result = get_processing_result(workspace, processing_result_id)
    variant = next(
        (
            item
            for item in list_processing_variants(
                workspace,
                source_spectrum_id=result.source_spectrum_id,
            )
            if item.processing_variant_id == result.processing_variant_id
        ),
        None,
    )
    if variant is None:
        raise ProcessingResultLineageError(
            f"正式結果 {result.processing_result_id} 的處理分支不存在。"
        )
    if variant.source_spectrum_id != result.source_spectrum_id:
        raise ProcessingResultLineageError(
            f"正式結果 {result.processing_result_id} 與處理分支來源不一致。"
        )

    source = load_spectrum_from_workspace(workspace, result.source_spectrum_id)
    data = load_processing_result_data(workspace, result.processing_result_id)
    config = RamanConfig.from_dict(result.config_snapshot)
    status = (
        ProcessingStatus.WARNING
        if result.warning_messages
        else ProcessingStatus.PROCESSED
    )
    intensity_unit = (
        "counts/s"
        if config.processing.normalize_by_time
        else source.metadata.intensity_unit
    )
    metadata = SpectrumMetadata(
        spectrum_id=result.processing_result_id,
        display_name=result.processed_display_name,
        source_path=source.metadata.source_path,
        batch_name=source.metadata.batch_name,
        exposure_s=source.metadata.exposure_s,
        accumulations=source.metadata.accumulations,
        intensity_unit=intensity_unit,
        processing_status=status,
        warning_messages=list(result.warning_messages),
    )
    spectrum = Spectrum(
        metadata=metadata,
        x_raw=source.x_raw.copy(),
        y_raw=source.y_raw.copy(),
        processed_data=data.copy(),
        x_shift_cm=float(source.x_shift_cm),
        processing_history=list(result.processing_history),
        processing_config=dict(result.config_snapshot),
    )
    x_min, x_max = _result_x_bounds(data)
    spectrum.metadata.point_count = int(result.point_count)
    spectrum.metadata.x_min = x_min
    spectrum.metadata.x_max = x_max
    return spectrum


def processing_result_inventory_signature(workspace_path: str | Path) -> str:
    """Return a stable fingerprint of variants and immutable formal results."""

    workspace = Path(workspace_path).expanduser().resolve()
    manifest = load_workspace(workspace)
    variants = list_processing_variants(workspace)
    results = list_processing_results(workspace)
    payload = {
        "workspace_id": manifest["workspace_id"],
        "variants": [
            {
                "processing_variant_id": item.processing_variant_id,
                "source_spectrum_id": item.source_spectrum_id,
                "setting_status": item.setting_status.value,
                "result_status": item.result_status.value,
                "active_result_id": item.active_result_id,
                "processed_display_name": item.processed_display_name,
                "config_digest": item.config_digest,
            }
            for item in sorted(
                variants,
                key=lambda value: value.processing_variant_id,
            )
        ],
        "results": [
            {
                "processing_result_id": item.processing_result_id,
                "processing_variant_id": item.processing_variant_id,
                "source_spectrum_id": item.source_spectrum_id,
                "processed_display_name": item.processed_display_name,
                "config_digest": item.config_digest,
                "data_file": item.data_file,
                "metadata_file": item.metadata_file,
                "point_count": item.point_count,
                "created_at": item.created_at,
            }
            for item in sorted(
                results,
                key=lambda value: value.processing_result_id,
            )
        ],
    }
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha1(serialized).hexdigest()[:16]


def _safe_result_path(workspace: Path, relative_value: str) -> Path:
    relative = PurePosixPath(str(relative_value).replace("\\", "/"))
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ProcessingResultLineageError(
            f"正式處理結果包含不安全的工作區路徑：{relative_value}"
        )
    candidate = workspace.joinpath(*relative.parts).resolve()
    try:
        candidate.relative_to(workspace)
    except ValueError as exc:
        raise ProcessingResultLineageError(
            f"正式處理結果路徑超出工作區：{relative_value}"
        ) from exc
    return candidate


def delete_processing_result(
    workspace_path: str | Path,
    processing_result_id: str,
) -> ProcessingResultDeletion:
    """Delete one result without deleting its source, variant or sibling results.

    Deleting the active result clears ``active_result_id`` and returns the
    variant to ``unprocessed``.  Older history is never promoted implicitly.
    """

    workspace = Path(workspace_path).expanduser().resolve()
    result = get_processing_result(workspace, processing_result_id)
    store = _read_store(workspace)
    raw_variant = store["variants"].get(result.processing_variant_id)
    if not isinstance(raw_variant, dict):
        raise ProcessingResultLineageError(
            f"正式結果 {result.processing_result_id} 的處理分支不存在。"
        )
    variant = ProcessingVariant.from_dict(dict(raw_variant))
    if variant.source_spectrum_id != result.source_spectrum_id:
        raise ProcessingResultLineageError(
            f"正式結果 {result.processing_result_id} 與處理分支來源不一致。"
        )

    data_path = _safe_result_path(workspace, result.data_file)
    metadata_path = _safe_result_path(workspace, result.metadata_file)
    was_active = variant.active_result_id == result.processing_result_id

    store["results"].pop(result.processing_result_id, None)
    if was_active:
        variant.active_result_id = None
        variant.result_status = ProcessingResultStatus.UNPROCESSED
        variant.updated_at = _utc_now_iso()
        store["variants"][variant.processing_variant_id] = variant.to_dict()
    _write_store(workspace, store)

    removed: list[str] = []
    for path in (data_path, metadata_path):
        if path.exists():
            path.unlink()
            removed.append(path.relative_to(workspace).as_posix())

    return ProcessingResultDeletion(
        processing_result_id=result.processing_result_id,
        processing_variant_id=result.processing_variant_id,
        source_spectrum_id=result.source_spectrum_id,
        was_active=was_active,
        removed_files=tuple(removed),
    )


@dataclass(frozen=True, slots=True)
class ProcessingSourceDeletion:
    """Files and store entries removed for one imported source."""

    source_spectrum_id: str
    removed_variant_ids: tuple[str, ...]
    removed_result_ids: tuple[str, ...]
    removed_files: tuple[str, ...]


def processing_result_display_status(record: ProcessingResultRecord) -> str:
    """Return the user-facing management status for one immutable result."""

    if record.is_eligible_for_analysis:
        return "目前有效"
    if record.is_active:
        if record.variant_result_status is ProcessingResultStatus.STALE:
            return "需重新處理"
        if record.variant_result_status is ProcessingResultStatus.FAILED:
            return "處理失敗"
        if record.variant_result_status is ProcessingResultStatus.UNPROCESSED:
            return "未處理"
        return "目前結果（設定未完成）"
    return "歷史結果"


def get_processing_result_record(
    workspace_path: str | Path,
    processing_result_id: str,
) -> ProcessingResultRecord:
    """Return one validated management record by immutable Result ID."""

    result_id = str(processing_result_id)
    for record in list_processing_result_records(workspace_path, include_history=True):
        if record.processing_result_id == result_id:
            return record
    raise KeyError(f"工作階段中找不到正式處理結果：{processing_result_id}")


def delete_source_processing_lineage(
    workspace_path: str | Path,
    source_spectrum_id: str,
) -> ProcessingSourceDeletion:
    """Remove every Variant/Result owned by one imported source.

    Finalized workspace outputs are deliberately not touched because they are
    self-contained records.  All Result paths are validated before the store is
    changed, so an unsafe path cannot partially remove lineage.
    """

    workspace = Path(workspace_path).expanduser().resolve()
    source_id = str(source_spectrum_id)
    store = _read_store(workspace)

    variant_ids = sorted(
        str(variant_id)
        for variant_id, raw in store["variants"].items()
        if isinstance(raw, dict)
        and str(raw.get("source_spectrum_id")) == source_id
    )
    variant_id_set = set(variant_ids)
    result_entries = [
        (str(result_id), dict(raw))
        for result_id, raw in store["results"].items()
        if isinstance(raw, dict)
        and (
            str(raw.get("source_spectrum_id")) == source_id
            or str(raw.get("processing_variant_id")) in variant_id_set
        )
    ]

    file_paths: list[Path] = []
    for _result_id, raw in result_entries:
        for key in ("data_file", "metadata_file"):
            relative_value = raw.get(key)
            if relative_value:
                file_paths.append(_safe_result_path(workspace, str(relative_value)))

    for result_id, _raw in result_entries:
        store["results"].pop(result_id, None)
    for variant_id in variant_ids:
        store["variants"].pop(variant_id, None)
    _write_store(workspace, store)

    removed_files: list[str] = []
    for file_path in file_paths:
        if file_path.exists():
            file_path.unlink()
            removed_files.append(file_path.relative_to(workspace).as_posix())

    return ProcessingSourceDeletion(
        source_spectrum_id=source_id,
        removed_variant_ids=tuple(variant_ids),
        removed_result_ids=tuple(result_id for result_id, _raw in result_entries),
        removed_files=tuple(removed_files),
    )
