"""Application service for named processing variants and independent results.

This module is the boundary used by the v0.4.0 processing UI.  It keeps the
Streamlit layer away from artifact-store details, synchronizes newly imported
sources into the processing-variant model, validates user-owned names, plans
branch operations with complete RamanConfig equality, and runs formal
processing without writing back to the legacy per-spectrum processed file.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .processing import process_spectrum
from .processing_artifacts import (
    EquivalentProcessingVariantError,
    ProcessingNameMode,
    ProcessingResult,
    ProcessingResultStatus,
    ProcessingSettingStatus,
    ProcessingVariant,
    get_processing_source_entry,
    mark_processing_variant_attempt_failed,
    normalize_processing_config,
    overwrite_processing_variant_set,
    save_processing_variant_records,
    automatic_processing_name,
    create_processing_variant,
    delete_processing_variant,
    find_equivalent_processing_variant,
    get_processing_result,
    get_processing_variant,
    list_processing_variants,
    processing_config_digest,
    save_processing_result,
    update_processing_variant_config,
)
from .raman_config import RamanConfig
from .workspace import list_workspace_spectra, load_spectrum_from_workspace, load_workspace
from .workspace_migration import (
    PROCESSING_FOUNDATION_MIGRATION_ID,
    ProcessingFoundationMigrationReport,
    migrate_legacy_workspace_processing,
)
from .workspace_settings import (
    SETTING_COMPLETE,
    get_setting_records,
    processing_group_id,
    processing_summary,
)

_WINDOWS_INVALID_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
_MAX_PROCESSING_NAME_LENGTH = 160

_SETTING_LABELS = {
    ProcessingSettingStatus.INCOMPLETE: "未完成",
    ProcessingSettingStatus.COMPLETE: "完成",
}
_RESULT_LABELS = {
    ProcessingResultStatus.UNPROCESSED: "未處理",
    ProcessingResultStatus.COMPLETED: "已完成",
    ProcessingResultStatus.STALE: "需重算",
    ProcessingResultStatus.FAILED: "失敗",
}


class ProcessingVariantServiceError(RuntimeError):
    """Base error for processing-variant application operations."""


class ProcessingNameValidationError(ProcessingVariantServiceError):
    """Raised when one or more requested processing names are invalid."""

    def __init__(self, issues: Iterable[str]) -> None:
        self.issues = tuple(str(issue) for issue in issues)
        super().__init__("；".join(self.issues) or "處理資料名不合法。")


@dataclass(frozen=True, slots=True)
class ProcessingVariantWorkspaceSync:
    """Outcome of ensuring a workspace has one primary variant per source."""

    migration_report: ProcessingFoundationMigrationReport | None
    sources_seen: int
    primary_variants_created: int
    primary_variants_updated: int


@dataclass(frozen=True, slots=True)
class ProcessingVariantRow:
    """UI-facing row for one processing variant."""

    processing_variant_id: str
    source_spectrum_id: str
    is_primary: bool
    setting_status: str
    original_display_name: str
    processed_display_name: str
    setting_group: str
    processing_summary: str
    point_count: int
    result_status: str
    warning_count: int
    active_result_id: str | None
    confirmed_config: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class BranchPlanItem:
    """One source-level decision for a create-branch operation."""

    source_spectrum_id: str
    original_display_name: str
    action: str
    target_variant_id: str | None
    existing_variant_id: str | None
    message: str


@dataclass(frozen=True, slots=True)
class BranchPlan:
    """Complete dry-run plan for applying one preview config as branches."""

    config: dict[str, Any]
    items: tuple[BranchPlanItem, ...]

    @property
    def direct_count(self) -> int:
        return sum(item.action == "apply_existing" for item in self.items)

    @property
    def create_count(self) -> int:
        return sum(item.action == "create" for item in self.items)

    @property
    def skip_count(self) -> int:
        return sum(item.action == "skip_equivalent" for item in self.items)


@dataclass(frozen=True, slots=True)
class ProcessingOperationDetail:
    processing_variant_id: str | None
    source_spectrum_id: str
    display_name: str
    action: str
    message: str


@dataclass(frozen=True, slots=True)
class ProcessingOperationSummary:
    direct: int
    created: int
    updated: int
    skipped: int
    failed: int
    details: tuple[ProcessingOperationDetail, ...]


@dataclass(frozen=True, slots=True)
class ProcessingBatchIssue:
    processing_variant_id: str
    source_spectrum_id: str
    processed_display_name: str
    stage: str
    error_type: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ProcessingBatchOutcome:
    results: tuple[ProcessingResult, ...]
    issues: tuple[ProcessingBatchIssue, ...]


ProgressCallback = Callable[[int, int, str], None]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _migration_record_path(workspace: Path) -> Path:
    return (
        workspace
        / "metadata"
        / "migrations"
        / f"{PROCESSING_FOUNDATION_MIGRATION_ID}.json"
    )


def _primary_variant(variants: Iterable[ProcessingVariant]) -> ProcessingVariant | None:
    primary = [variant for variant in variants if variant.is_primary]
    if len(primary) > 1:
        raise ProcessingVariantServiceError("同一筆原始資料存在多個主要處理分支。")
    return primary[0] if primary else None


def ensure_processing_variant_workspace(
    workspace_path: str | Path,
    *,
    backup_root: str | Path | None = None,
) -> ProcessingVariantWorkspaceSync:
    """Migrate once, then incrementally create primaries for newly imported data."""

    workspace = Path(workspace_path).expanduser().resolve()
    load_workspace(workspace)

    migration_report: ProcessingFoundationMigrationReport | None = None
    if not _migration_record_path(workspace).is_file():
        migration_report = migrate_legacy_workspace_processing(
            workspace,
            backup_root=backup_root,
        )
    else:
        # Reading the artifact store validates its schema before incremental sync.
        list_processing_variants(workspace)

    entries = list_workspace_spectra(workspace)
    records = get_setting_records(workspace, entries)
    created = 0
    updated = 0

    for entry in entries:
        source_id = str(entry["spectrum_id"])
        variants = list_processing_variants(
            workspace,
            source_spectrum_id=source_id,
        )
        primary = _primary_variant(variants)
        record = records.get(source_id, {})
        config = (
            record.get("confirmed_config")
            if record.get("status") == SETTING_COMPLETE
            and isinstance(record.get("confirmed_config"), dict)
            else None
        )

        if primary is None:
            if variants:
                raise ProcessingVariantServiceError(
                    f"原始資料 {source_id} 已有處理分支，但沒有主要分支。"
                )
            create_processing_variant(
                workspace,
                source_id,
                config=config,
                is_primary=True,
            )
            created += 1
            continue

        if (
            primary.setting_status is ProcessingSettingStatus.INCOMPLETE
            and isinstance(config, dict)
            and primary.active_result_id is None
        ):
            update_processing_variant_config(
                workspace,
                primary.processing_variant_id,
                config,
            )
            updated += 1

    _ensure_all_auto_names_unique(workspace)
    return ProcessingVariantWorkspaceSync(
        migration_report=migration_report,
        sources_seen=len(entries),
        primary_variants_created=created,
        primary_variants_updated=updated,
    )


def normalize_processing_display_name(value: str) -> str:
    """Validate and normalize a user-facing processing-data name."""

    name = str(value).strip()
    if not name:
        raise ProcessingNameValidationError(("處理資料名不可為空白。",))
    if len(name) > _MAX_PROCESSING_NAME_LENGTH:
        raise ProcessingNameValidationError(
            (f"處理資料名不可超過 {_MAX_PROCESSING_NAME_LENGTH} 個字元。",)
        )
    if _WINDOWS_INVALID_RE.search(name):
        raise ProcessingNameValidationError(
            (f"處理資料名包含 Windows 不允許的字元：{name}",)
        )
    if name.endswith((".", " ")):
        raise ProcessingNameValidationError(
            (f"處理資料名不可使用句點或空白結尾：{name}",)
        )
    stem = name.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        raise ProcessingNameValidationError(
            (f"處理資料名不可使用 Windows 保留名稱：{name}",)
        )
    return name


def _name_key(value: str) -> str:
    return normalize_processing_display_name(value).casefold()


def _unique_auto_name(
    preferred: str,
    *,
    occupied: set[str],
) -> str:
    base = normalize_processing_display_name(preferred)
    candidate = base
    counter = 2
    while candidate.casefold() in occupied:
        candidate = f"{base}_{counter}"
        counter += 1
    return candidate


def _save_variant(workspace: Path, variant: ProcessingVariant) -> ProcessingVariant:
    return save_processing_variant_records(workspace, (variant,))[0]


def _ensure_all_auto_names_unique(workspace: Path) -> None:
    variants = list_processing_variants(workspace)
    occupied_custom = {
        variant.processed_display_name.casefold()
        for variant in variants
        if variant.name_mode is ProcessingNameMode.CUSTOM
    }
    occupied = set(occupied_custom)
    changed: list[ProcessingVariant] = []
    for variant in variants:
        if variant.name_mode is not ProcessingNameMode.AUTO:
            continue
        source = get_processing_source_entry(workspace, variant.source_spectrum_id)
        preferred = automatic_processing_name(
            str(source.get("display_name", variant.source_spectrum_id)),
            variant.confirmed_config,
        )
        unique = _unique_auto_name(preferred, occupied=occupied)
        occupied.add(unique.casefold())
        if unique != variant.processed_display_name:
            variant.processed_display_name = unique
            variant.updated_at = _utc_now_iso()
            changed.append(variant)
    save_processing_variant_records(workspace, changed)


def set_processing_variant_names(
    workspace_path: str | Path,
    updates: Mapping[str, str],
) -> tuple[ProcessingVariant, ...]:
    """Atomically save valid user-owned names and reject all conflicts."""

    workspace = Path(workspace_path).expanduser().resolve()
    variants = list_processing_variants(workspace)
    by_id = {variant.processing_variant_id: variant for variant in variants}
    normalized_updates: dict[str, str] = {}
    issues: list[str] = []

    for variant_id, raw_name in updates.items():
        if variant_id not in by_id:
            issues.append(f"找不到處理分支：{variant_id}")
            continue
        try:
            normalized_updates[variant_id] = normalize_processing_display_name(raw_name)
        except ProcessingNameValidationError as exc:
            issues.extend(exc.issues)

    final_names = {
        variant.processing_variant_id: normalized_updates.get(
            variant.processing_variant_id,
            variant.processed_display_name,
        )
        for variant in variants
    }
    groups: dict[str, list[str]] = {}
    for variant_id, name in final_names.items():
        try:
            key = _name_key(name)
        except ProcessingNameValidationError as exc:
            issues.extend(exc.issues)
            continue
        groups.setdefault(key, []).append(variant_id)

    for variant_ids in groups.values():
        if len(variant_ids) <= 1:
            continue
        name = final_names[variant_ids[0]]
        issues.append(
            f"處理資料名「{name}」與其他處理分支重複。"
        )

    if issues:
        raise ProcessingNameValidationError(dict.fromkeys(issues))

    if not normalized_updates:
        return ()

    changed: list[ProcessingVariant] = []
    for variant_id, name in normalized_updates.items():
        variant = by_id[variant_id]
        if name == variant.processed_display_name:
            continue
        variant.processed_display_name = name
        variant.name_mode = ProcessingNameMode.CUSTOM
        variant.updated_at = _utc_now_iso()
        changed.append(variant)
    return save_processing_variant_records(workspace, changed)


def reset_processing_variant_to_auto_name(
    workspace_path: str | Path,
    processing_variant_id: str,
) -> ProcessingVariant:
    workspace = Path(workspace_path).expanduser().resolve()
    variant = get_processing_variant(workspace, processing_variant_id)
    occupied = {
        item.processed_display_name.casefold()
        for item in list_processing_variants(workspace)
        if item.processing_variant_id != variant.processing_variant_id
    }
    source = get_processing_source_entry(workspace, variant.source_spectrum_id)
    preferred = automatic_processing_name(
        str(source.get("display_name", variant.source_spectrum_id)),
        variant.confirmed_config,
    )
    variant.processed_display_name = _unique_auto_name(preferred, occupied=occupied)
    variant.name_mode = ProcessingNameMode.AUTO
    variant.updated_at = _utc_now_iso()
    return _save_variant(workspace, variant)


def _refresh_auto_name(workspace: Path, variant: ProcessingVariant) -> ProcessingVariant:
    if variant.name_mode is not ProcessingNameMode.AUTO:
        return variant
    occupied = {
        item.processed_display_name.casefold()
        for item in list_processing_variants(workspace)
        if item.processing_variant_id != variant.processing_variant_id
    }
    source = get_processing_source_entry(workspace, variant.source_spectrum_id)
    preferred = automatic_processing_name(
        str(source.get("display_name", variant.source_spectrum_id)),
        variant.confirmed_config,
    )
    unique = _unique_auto_name(preferred, occupied=occupied)
    if unique != variant.processed_display_name:
        variant.processed_display_name = unique
        variant.updated_at = _utc_now_iso()
        return _save_variant(workspace, variant)
    return variant


def set_processing_variant_incomplete(
    workspace_path: str | Path,
    processing_variant_id: str,
) -> ProcessingVariant:
    """Clear a variant setting while retaining any previous result as stale."""

    workspace = Path(workspace_path).expanduser().resolve()
    variant = get_processing_variant(workspace, processing_variant_id)
    variant.confirmed_config = None
    variant.config_digest = None
    variant.setting_status = ProcessingSettingStatus.INCOMPLETE
    variant.result_status = (
        ProcessingResultStatus.STALE
        if variant.active_result_id is not None
        else ProcessingResultStatus.UNPROCESSED
    )
    if variant.name_mode is ProcessingNameMode.AUTO:
        source = get_processing_source_entry(workspace, variant.source_spectrum_id)
        variant.processed_display_name = automatic_processing_name(
            str(source.get("display_name", variant.source_spectrum_id)),
            None,
        )
    variant.updated_at = _utc_now_iso()
    saved = _save_variant(workspace, variant)
    return _refresh_auto_name(workspace, saved)


def _choose_overwrite_survivor(
    selected: list[ProcessingVariant],
    existing_equivalent: ProcessingVariant | None,
) -> ProcessingVariant:
    selected_primary = next((item for item in selected if item.is_primary), None)
    if selected_primary is not None:
        return selected_primary
    if existing_equivalent is not None:
        return existing_equivalent
    return selected[0]


def overwrite_processing_variants(
    workspace_path: str | Path,
    processing_variant_ids: Iterable[str],
    config: RamanConfig | dict[str, Any],
) -> ProcessingOperationSummary:
    """Atomically overwrite selected rows one source at a time."""

    workspace = Path(workspace_path).expanduser().resolve()
    normalized = normalize_processing_config(config)
    selected: list[ProcessingVariant] = []
    seen: set[str] = set()
    for value in processing_variant_ids:
        variant_id = str(value)
        if variant_id in seen:
            continue
        seen.add(variant_id)
        selected.append(get_processing_variant(workspace, variant_id))

    by_source: dict[str, list[ProcessingVariant]] = {}
    source_order: list[str] = []
    for variant in selected:
        if variant.source_spectrum_id not in by_source:
            by_source[variant.source_spectrum_id] = []
            source_order.append(variant.source_spectrum_id)
        by_source[variant.source_spectrum_id].append(variant)

    details: list[ProcessingOperationDetail] = []
    updated = 0
    skipped = 0
    failed = 0

    for source_id in source_order:
        source_selected = by_source[source_id]
        try:
            equivalent = find_equivalent_processing_variant(
                workspace,
                source_id,
                normalized,
            )
            survivor = _choose_overwrite_survivor(source_selected, equivalent)
            remove_ids = [
                item.processing_variant_id
                for item in source_selected
                if item.processing_variant_id != survivor.processing_variant_id
                and not item.is_primary
            ]
            if (
                equivalent is not None
                and equivalent.processing_variant_id != survivor.processing_variant_id
                and not equivalent.is_primary
            ):
                remove_ids.append(equivalent.processing_variant_id)

            config_changed = survivor.confirmed_config != normalized
            outcome = overwrite_processing_variant_set(
                workspace,
                survivor.processing_variant_id,
                remove_ids,
                normalized,
            )
            survivor = outcome.survivor

            if config_changed:
                updated += 1
                details.append(
                    ProcessingOperationDetail(
                        survivor.processing_variant_id,
                        source_id,
                        survivor.processed_display_name,
                        "updated",
                        "已原子覆蓋設定並保留為此來源唯一的相同設定列。",
                    )
                )
            else:
                skipped += 1
                details.append(
                    ProcessingOperationDetail(
                        survivor.processing_variant_id,
                        source_id,
                        survivor.processed_display_name,
                        "skipped",
                        "此來源已存在相同完整設定，沿用既有處理列。",
                    )
                )

            for removed in outcome.removed:
                updated += 1
                item = removed.processing_variant
                details.append(
                    ProcessingOperationDetail(
                        item.processing_variant_id,
                        source_id,
                        item.processed_display_name,
                        "removed",
                        "覆蓋後設定重複，已移除分支及 "
                        f"{len(removed.processing_result_ids)} 份正式結果。",
                    )
                )
            if outcome.cleanup_warnings:
                details.append(
                    ProcessingOperationDetail(
                        survivor.processing_variant_id,
                        source_id,
                        survivor.processed_display_name,
                        "warning",
                        "；".join(outcome.cleanup_warnings),
                    )
                )
        except Exception as exc:
            failed += 1
            details.append(
                ProcessingOperationDetail(None, source_id, source_id, "failed", str(exc))
            )

    _ensure_all_auto_names_unique(workspace)
    return ProcessingOperationSummary(
        direct=0,
        created=0,
        updated=updated,
        skipped=skipped,
        failed=failed,
        details=tuple(details),
    )


def plan_processing_branches(
    workspace_path: str | Path,
    selected_variant_ids: Iterable[str],
    config: RamanConfig | dict[str, Any],
) -> BranchPlan:
    """Dry-run create-branch behavior, deduplicating selected rows by source."""

    workspace = Path(workspace_path).expanduser().resolve()
    normalized = normalize_processing_config(config)
    selected: list[ProcessingVariant] = []
    seen_variant_ids: set[str] = set()
    for value in selected_variant_ids:
        variant_id = str(value)
        if variant_id in seen_variant_ids:
            continue
        seen_variant_ids.add(variant_id)
        selected.append(get_processing_variant(workspace, variant_id))

    by_source: dict[str, list[ProcessingVariant]] = {}
    source_order: list[str] = []
    for variant in selected:
        if variant.source_spectrum_id not in by_source:
            by_source[variant.source_spectrum_id] = []
            source_order.append(variant.source_spectrum_id)
        by_source[variant.source_spectrum_id].append(variant)

    items: list[BranchPlanItem] = []
    for source_id in source_order:
        source = get_processing_source_entry(workspace, source_id)
        source_name = str(source.get("display_name", source_id))
        equivalent = find_equivalent_processing_variant(
            workspace,
            source_id,
            normalized,
        )
        if equivalent is not None:
            items.append(
                BranchPlanItem(
                    source_id,
                    source_name,
                    "skip_equivalent",
                    None,
                    equivalent.processing_variant_id,
                    f"已存在相同完整設定：{equivalent.processed_display_name}",
                )
            )
            continue

        all_variants = list_processing_variants(
            workspace,
            source_spectrum_id=source_id,
        )
        selected_incomplete = next(
            (
                variant
                for variant in by_source[source_id]
                if variant.setting_status is ProcessingSettingStatus.INCOMPLETE
            ),
            None,
        )
        primary = _primary_variant(all_variants)
        target = selected_incomplete
        if target is None and primary is not None:
            if primary.setting_status is ProcessingSettingStatus.INCOMPLETE:
                target = primary

        if target is not None:
            items.append(
                BranchPlanItem(
                    source_id,
                    source_name,
                    "apply_existing",
                    target.processing_variant_id,
                    None,
                    "目前有未設定列，將直接套用為該列設定。",
                )
            )
        else:
            items.append(
                BranchPlanItem(
                    source_id,
                    source_name,
                    "create",
                    None,
                    None,
                    "保留既有設定並建立新處理分支。",
                )
            )

    return BranchPlan(config=normalized, items=tuple(items))


def execute_processing_branch_plan(
    workspace_path: str | Path,
    plan: BranchPlan,
) -> ProcessingOperationSummary:
    workspace = Path(workspace_path).expanduser().resolve()
    details: list[ProcessingOperationDetail] = []
    direct = 0
    created = 0
    skipped = 0
    failed = 0

    for item in plan.items:
        if item.action == "skip_equivalent":
            skipped += 1
            details.append(
                ProcessingOperationDetail(
                    item.existing_variant_id,
                    item.source_spectrum_id,
                    item.original_display_name,
                    "skipped",
                    item.message,
                )
            )
            continue
        try:
            if item.action == "apply_existing":
                if item.target_variant_id is None:
                    raise ProcessingVariantServiceError("分支計畫缺少目標處理分支。")
                variant = update_processing_variant_config(
                    workspace,
                    item.target_variant_id,
                    plan.config,
                )
                variant = _refresh_auto_name(workspace, variant)
                direct += 1
                action = "direct"
                message = "已直接套用到原本未設定的處理列。"
            elif item.action == "create":
                variant = create_processing_variant(
                    workspace,
                    item.source_spectrum_id,
                    config=plan.config,
                    is_primary=False,
                )
                variant = _refresh_auto_name(workspace, variant)
                created += 1
                action = "created"
                message = "已建立新處理分支。"
            else:
                raise ProcessingVariantServiceError(
                    f"不支援的分支計畫動作：{item.action}"
                )
        except EquivalentProcessingVariantError as exc:
            skipped += 1
            details.append(
                ProcessingOperationDetail(
                    exc.existing_variant_id,
                    item.source_spectrum_id,
                    item.original_display_name,
                    "skipped",
                    "執行前已出現相同完整設定，因此略過。",
                )
            )
        except Exception as exc:
            failed += 1
            details.append(
                ProcessingOperationDetail(
                    item.target_variant_id,
                    item.source_spectrum_id,
                    item.original_display_name,
                    "failed",
                    str(exc),
                )
            )
        else:
            details.append(
                ProcessingOperationDetail(
                    variant.processing_variant_id,
                    variant.source_spectrum_id,
                    variant.processed_display_name,
                    action,
                    message,
                )
            )

    return ProcessingOperationSummary(
        direct=direct,
        created=created,
        updated=0,
        skipped=skipped,
        failed=failed,
        details=tuple(details),
    )


def cancel_processing_variant_settings(
    workspace_path: str | Path,
    processing_variant_ids: Iterable[str],
) -> ProcessingOperationSummary:
    """Cancel settings while keeping only the persistent primary source row."""

    workspace = Path(workspace_path).expanduser().resolve()
    details: list[ProcessingOperationDetail] = []
    updated = 0
    skipped = 0
    failed = 0

    for variant_id in dict.fromkeys(str(value) for value in processing_variant_ids):
        try:
            variant = get_processing_variant(workspace, variant_id)
            if variant.is_primary:
                if variant.setting_status is ProcessingSettingStatus.INCOMPLETE:
                    skipped += 1
                    details.append(
                        ProcessingOperationDetail(
                            variant.processing_variant_id,
                            variant.source_spectrum_id,
                            variant.processed_display_name,
                            "skipped",
                            "主要處理列原本即為未完成設定。",
                        )
                    )
                    continue
                after = set_processing_variant_incomplete(workspace, variant_id)
                updated += 1
                details.append(
                    ProcessingOperationDetail(
                        after.processing_variant_id,
                        after.source_spectrum_id,
                        after.processed_display_name,
                        "updated",
                        "主要處理列已取消設定。",
                    )
                )
            else:
                removed_results = delete_processing_variant(
                    workspace,
                    variant.processing_variant_id,
                    delete_results=True,
                )
                updated += 1
                details.append(
                    ProcessingOperationDetail(
                        variant.processing_variant_id,
                        variant.source_spectrum_id,
                        variant.processed_display_name,
                        "removed",
                        f"處理分支已移除，並刪除 {len(removed_results)} 份分支正式結果。",
                    )
                )
        except Exception as exc:
            failed += 1
            details.append(
                ProcessingOperationDetail(variant_id, "", variant_id, "failed", str(exc))
            )

    _ensure_all_auto_names_unique(workspace)
    return ProcessingOperationSummary(
        direct=0,
        created=0,
        updated=updated,
        skipped=skipped,
        failed=failed,
        details=tuple(details),
    )


def list_processing_variant_rows(
    workspace_path: str | Path,
) -> tuple[ProcessingVariantRow, ...]:
    workspace = Path(workspace_path).expanduser().resolve()
    entries = {
        str(entry["spectrum_id"]): entry
        for entry in list_workspace_spectra(workspace)
    }
    rows: list[ProcessingVariantRow] = []
    for variant in list_processing_variants(workspace):
        entry = entries.get(variant.source_spectrum_id)
        if entry is None:
            # Removed source data are not rendered; cleanup is handled separately.
            continue
        config = variant.confirmed_config
        rows.append(
            ProcessingVariantRow(
                processing_variant_id=variant.processing_variant_id,
                source_spectrum_id=variant.source_spectrum_id,
                is_primary=variant.is_primary,
                setting_status=_SETTING_LABELS[variant.setting_status],
                original_display_name=str(entry.get("display_name", variant.source_spectrum_id)),
                processed_display_name=variant.processed_display_name,
                setting_group=processing_group_id(config),
                processing_summary=processing_summary(config),
                point_count=int(entry.get("point_count", 0)),
                result_status=_RESULT_LABELS[variant.result_status],
                warning_count=int(entry.get("warning_count", 0)),
                active_result_id=variant.active_result_id,
                confirmed_config=(dict(config) if isinstance(config, dict) else None),
            )
        )
    return tuple(
        sorted(
            rows,
            key=lambda row: (
                row.original_display_name.casefold(),
                not row.is_primary,
                row.processed_display_name.casefold(),
                row.processing_variant_id,
            ),
        )
    )


def validate_processing_variant_names(
    workspace_path: str | Path,
    processing_variant_ids: Iterable[str] | None = None,
) -> None:
    workspace = Path(workspace_path).expanduser().resolve()
    variants = list_processing_variants(workspace)
    selected = (
        set(str(value) for value in processing_variant_ids)
        if processing_variant_ids is not None
        else {variant.processing_variant_id for variant in variants}
    )
    issues: list[str] = []
    groups: dict[str, list[ProcessingVariant]] = {}
    for variant in variants:
        try:
            key = _name_key(variant.processed_display_name)
        except ProcessingNameValidationError as exc:
            if variant.processing_variant_id in selected:
                issues.extend(exc.issues)
            continue
        groups.setdefault(key, []).append(variant)
    for group in groups.values():
        if len(group) <= 1:
            continue
        if not any(item.processing_variant_id in selected for item in group):
            continue
        issues.append(
            f"處理資料名「{group[0].processed_display_name}」重複，請先修改。"
        )
    if issues:
        raise ProcessingNameValidationError(dict.fromkeys(issues))


def process_processing_variants(
    workspace_path: str | Path,
    processing_variant_ids: Iterable[str],
    progress_callback: ProgressCallback | None = None,
) -> ProcessingBatchOutcome:
    """Run selected variants from immutable raw sources and save independent results."""

    workspace = Path(workspace_path).expanduser().resolve()
    variant_ids = list(dict.fromkeys(str(value) for value in processing_variant_ids))
    validate_processing_variant_names(workspace, variant_ids)
    results: list[ProcessingResult] = []
    issues: list[ProcessingBatchIssue] = []
    total = len(variant_ids)

    for index, variant_id in enumerate(variant_ids, start=1):
        variant = get_processing_variant(workspace, variant_id)
        if progress_callback is not None:
            progress_callback(index, total, variant.processed_display_name)
        if (
            variant.setting_status is not ProcessingSettingStatus.COMPLETE
            or not isinstance(variant.confirmed_config, dict)
        ):
            issues.append(
                ProcessingBatchIssue(
                    variant.processing_variant_id,
                    variant.source_spectrum_id,
                    variant.processed_display_name,
                    "setting",
                    "IncompleteSetting",
                    "此處理分支尚未完成設定。",
                )
            )
            continue

        try:
            spectrum = load_spectrum_from_workspace(
                workspace,
                variant.source_spectrum_id,
            )
            process_spectrum(
                spectrum,
                RamanConfig.from_dict(variant.confirmed_config),
            )
            if spectrum.processed_data is None:
                raise ProcessingVariantServiceError("處理完成後沒有產生資料表。")
            result = save_processing_result(
                workspace,
                variant.processing_variant_id,
                spectrum.processed_data,
                config_snapshot=(
                    spectrum.processing_config
                    if isinstance(spectrum.processing_config, dict)
                    else variant.confirmed_config
                ),
                processing_history=spectrum.processing_history,
                warning_messages=spectrum.metadata.warning_messages,
            )
            results.append(result)
        except Exception as exc:
            mark_processing_variant_attempt_failed(workspace, variant.processing_variant_id)
            issues.append(
                ProcessingBatchIssue(
                    variant.processing_variant_id,
                    variant.source_spectrum_id,
                    variant.processed_display_name,
                    "process",
                    type(exc).__name__,
                    str(exc),
                )
            )

    return ProcessingBatchOutcome(tuple(results), tuple(issues))

def reset_processing_variant_names_to_auto(
    workspace_path: str | Path,
    processing_variant_ids: Iterable[str],
) -> ProcessingOperationSummary:
    """Reset selected processing names to deterministic automatic defaults."""

    workspace = Path(workspace_path).expanduser().resolve()
    selected_ids = list(dict.fromkeys(str(value) for value in processing_variant_ids))
    variants = list_processing_variants(workspace)
    by_id = {variant.processing_variant_id: variant for variant in variants}
    selected_set = set(selected_ids)
    occupied = {
        variant.processed_display_name.casefold()
        for variant in variants
        if variant.processing_variant_id not in selected_set
    }
    changed: list[ProcessingVariant] = []
    details: list[ProcessingOperationDetail] = []
    updated = 0
    skipped = 0
    failed = 0

    for variant_id in selected_ids:
        variant = by_id.get(variant_id)
        if variant is None:
            failed += 1
            details.append(
                ProcessingOperationDetail(
                    variant_id,
                    "",
                    variant_id,
                    "failed",
                    "找不到要恢復預設名稱的處理分支。",
                )
            )
            continue
        try:
            source = get_processing_source_entry(workspace, variant.source_spectrum_id)
            preferred = automatic_processing_name(
                str(source.get("display_name", variant.source_spectrum_id)),
                variant.confirmed_config,
            )
            automatic_name = _unique_auto_name(preferred, occupied=occupied)
            occupied.add(automatic_name.casefold())
        except Exception as exc:
            failed += 1
            details.append(
                ProcessingOperationDetail(
                    variant.processing_variant_id,
                    variant.source_spectrum_id,
                    variant.processed_display_name,
                    "failed",
                    str(exc),
                )
            )
            continue

        if (
            variant.name_mode is ProcessingNameMode.AUTO
            and variant.processed_display_name == automatic_name
        ):
            skipped += 1
            details.append(
                ProcessingOperationDetail(
                    variant.processing_variant_id,
                    variant.source_spectrum_id,
                    variant.processed_display_name,
                    "skipped",
                    "處理資料名原本即為預設值。",
                )
            )
            continue

        variant.processed_display_name = automatic_name
        variant.name_mode = ProcessingNameMode.AUTO
        variant.updated_at = _utc_now_iso()
        changed.append(variant)
        updated += 1
        details.append(
            ProcessingOperationDetail(
                variant.processing_variant_id,
                variant.source_spectrum_id,
                variant.processed_display_name,
                "updated",
                "已恢復自動命名；後續設定變更時名稱會同步更新。",
            )
        )

    save_processing_variant_records(workspace, changed)
    return ProcessingOperationSummary(
        direct=0,
        created=0,
        updated=updated,
        skipped=skipped,
        failed=failed,
        details=tuple(details),
    )
