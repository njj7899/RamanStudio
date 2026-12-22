"""Legacy workspace migration into processing variants and formal results.

The migration is intentionally additive during the v0.4.0 foundation period:
legacy ``processed_file`` fields remain untouched so the current v0.3 UI keeps
working, while an independent ProcessingVariant / ProcessingResult lineage is
created beside them.

A complete, verifiable workspace package is exported before mutation. The
migration journal stores enough state to roll back newly created processing
artifacts if an exception or interrupted previous attempt is detected.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from . import app_paths
from .processing_artifacts import (
    ProcessingResult,
    ProcessingSettingStatus,
    ProcessingVariant,
    create_processing_variant,
    get_processing_result,
    get_processing_variant,
    list_processing_variants,
    load_processing_result_data,
    processing_configs_equal,
    save_processing_result,
    update_processing_variant_config,
)
from .version import APP_VERSION
from .workspace import (
    list_workspace_spectra,
    load_spectrum_from_workspace,
    load_workspace,
)
from .workspace_package import (
    WorkspacePackageExportResult,
    export_workspace_package,
    validate_workspace_package,
)
from .workspace_settings import SETTING_COMPLETE, get_setting_records


PROCESSING_FOUNDATION_MIGRATION_ID = "processing_foundation_v1"
PROCESSING_FOUNDATION_MIGRATION_SCHEMA_VERSION = 1
LEGACY_RESULT_SOFTWARE_VERSION = "legacy-workspace-v0.3.x"


class WorkspaceMigrationError(RuntimeError):
    """Base error for a safe workspace migration failure."""

    def __init__(
        self,
        message: str,
        *,
        backup_package_path: str | Path | None = None,
    ) -> None:
        super().__init__(message)
        self.backup_package_path = (
            Path(backup_package_path).expanduser().resolve()
            if backup_package_path is not None
            else None
        )


class WorkspaceMigrationConflictError(WorkspaceMigrationError):
    """Raised when existing v0.4 artifacts conflict with legacy workspace data."""

    def __init__(
        self,
        source_spectrum_id: str,
        message: str,
        *,
        backup_package_path: str | Path | None = None,
    ) -> None:
        self.source_spectrum_id = str(source_spectrum_id)
        super().__init__(
            f"原始資料 {self.source_spectrum_id} 的遷移資料衝突：{message}",
            backup_package_path=backup_package_path,
        )


class WorkspaceMigrationValidationError(WorkspaceMigrationError):
    """Raised when a completed migration record no longer validates."""


@dataclass(frozen=True, slots=True)
class SourceProcessingMigration:
    """Migration outcome for one imported source spectrum."""

    source_spectrum_id: str
    processing_variant_id: str
    processing_result_id: str | None
    setting_status: str
    variant_action: str
    result_action: str
    legacy_processed_file: str | None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SourceProcessingMigration":
        return cls(
            source_spectrum_id=str(data["source_spectrum_id"]),
            processing_variant_id=str(data["processing_variant_id"]),
            processing_result_id=(
                str(data["processing_result_id"])
                if data.get("processing_result_id") is not None
                else None
            ),
            setting_status=str(data["setting_status"]),
            variant_action=str(data["variant_action"]),
            result_action=str(data["result_action"]),
            legacy_processed_file=(
                str(data["legacy_processed_file"])
                if data.get("legacy_processed_file") is not None
                else None
            ),
            note=str(data.get("note", "")),
        )


@dataclass(frozen=True, slots=True)
class ProcessingFoundationMigrationReport:
    """Result returned by the processing-foundation workspace migration."""

    workspace_path: Path
    workspace_id: str
    migration_id: str
    already_migrated: bool
    recovered_incomplete_attempt: bool
    backup_package_path: Path | None
    backup_sha256: str | None
    started_at: str
    completed_at: str
    source_count: int
    variants_created: int
    variants_reused: int
    results_created: int
    results_reused: int
    unresolved_legacy_results: int
    sources: tuple[SourceProcessingMigration, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_path": str(self.workspace_path),
            "workspace_id": self.workspace_id,
            "migration_id": self.migration_id,
            "already_migrated": self.already_migrated,
            "recovered_incomplete_attempt": self.recovered_incomplete_attempt,
            "backup_package_path": (
                str(self.backup_package_path)
                if self.backup_package_path is not None
                else None
            ),
            "backup_sha256": self.backup_sha256,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "source_count": self.source_count,
            "variants_created": self.variants_created,
            "variants_reused": self.variants_reused,
            "results_created": self.results_created,
            "results_reused": self.results_reused,
            "unresolved_legacy_results": self.unresolved_legacy_results,
            "sources": [source.to_dict() for source in self.sources],
        }


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _migration_directory(workspace_path: str | Path) -> Path:
    return Path(workspace_path) / "metadata" / "migrations"


def _completed_record_path(workspace_path: str | Path) -> Path:
    return _migration_directory(workspace_path) / (
        f"{PROCESSING_FOUNDATION_MIGRATION_ID}.json"
    )


def _journal_path(workspace_path: str | Path) -> Path:
    return _migration_directory(workspace_path) / (
        f".{PROCESSING_FOUNDATION_MIGRATION_ID}.in_progress.json"
    )


def _store_path(workspace_path: str | Path) -> Path:
    return Path(workspace_path) / "metadata" / "processing_artifacts.json"


def _store_snapshot_path(workspace_path: str | Path) -> Path:
    return _migration_directory(workspace_path) / (
        f".{PROCESSING_FOUNDATION_MIGRATION_ID}.processing_artifacts.bak"
    )


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
    temporary.replace(path)


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceMigrationValidationError(
            f"{label} 無法讀取：{path}"
        ) from exc
    if not isinstance(payload, dict):
        raise WorkspaceMigrationValidationError(f"{label} 格式錯誤：{path}")
    return payload


def _relative_existing_result_files(workspace: Path) -> list[str]:
    files: list[str] = []
    for directory in (
        workspace / "processed" / "results",
        workspace / "metadata" / "processing_results",
    ):
        if not directory.exists():
            continue
        for path in directory.rglob("*"):
            if path.is_file():
                files.append(path.relative_to(workspace).as_posix())
    return sorted(set(files))


def _remove_empty_directory(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass


def _prepare_journal(
    workspace: Path,
    *,
    backup_package: Path,
    backup_sha256: str,
    started_at: str,
) -> None:
    migration_directory = _migration_directory(workspace)
    migration_directory.mkdir(parents=True, exist_ok=True)
    store_path = _store_path(workspace)
    snapshot_path = _store_snapshot_path(workspace)
    snapshot_path.unlink(missing_ok=True)

    initial_store_existed = store_path.exists()
    if initial_store_existed:
        shutil.copy2(store_path, snapshot_path)

    journal = {
        "schema_version": PROCESSING_FOUNDATION_MIGRATION_SCHEMA_VERSION,
        "migration_id": PROCESSING_FOUNDATION_MIGRATION_ID,
        "status": "in_progress",
        "started_at": started_at,
        "backup_package_path": str(backup_package),
        "backup_sha256": backup_sha256,
        "initial_store_existed": initial_store_existed,
        "initial_result_files": _relative_existing_result_files(workspace),
    }
    _write_json_atomic(_journal_path(workspace), journal)


def _cleanup_transaction_files(workspace: Path) -> None:
    _journal_path(workspace).unlink(missing_ok=True)
    _store_snapshot_path(workspace).unlink(missing_ok=True)
    _journal_path(workspace).with_suffix(".json.tmp").unlink(missing_ok=True)
    _completed_record_path(workspace).with_suffix(".json.tmp").unlink(missing_ok=True)
    _store_path(workspace).with_suffix(".json.tmp").unlink(missing_ok=True)
    _remove_empty_directory(_migration_directory(workspace))


def recover_incomplete_processing_foundation_migration(
    workspace_path: str | Path,
) -> bool:
    """Roll back additive files left by an interrupted migration attempt."""

    workspace = Path(workspace_path).expanduser().resolve()
    load_workspace(workspace)
    journal_path = _journal_path(workspace)
    if not journal_path.exists():
        return False

    completed_path = _completed_record_path(workspace)
    if completed_path.exists():
        _cleanup_transaction_files(workspace)
        return False

    journal = _read_json_object(journal_path, "遷移交易紀錄")
    if journal.get("migration_id") != PROCESSING_FOUNDATION_MIGRATION_ID:
        raise WorkspaceMigrationValidationError("遷移交易紀錄識別碼不相容。")
    if journal.get("status") != "in_progress":
        raise WorkspaceMigrationValidationError("遷移交易紀錄狀態不正確。")

    initial_files = {
        str(value)
        for value in journal.get("initial_result_files", [])
        if isinstance(value, str)
    }
    for relative in _relative_existing_result_files(workspace):
        if relative not in initial_files:
            (workspace / relative).unlink(missing_ok=True)

    store_path = _store_path(workspace)
    snapshot_path = _store_snapshot_path(workspace)
    if bool(journal.get("initial_store_existed")):
        if not snapshot_path.is_file():
            raise WorkspaceMigrationValidationError(
                "遷移復原缺少 processing artifact store 備份。"
            )
        snapshot_path.replace(store_path)
    else:
        store_path.unlink(missing_ok=True)

    _cleanup_transaction_files(workspace)
    _remove_empty_directory(workspace / "processed" / "results")
    _remove_empty_directory(workspace / "metadata" / "processing_results")
    return True


def _backup_root(value: str | Path | None) -> Path:
    root = (
        Path(value).expanduser().resolve()
        if value is not None
        else app_paths.backups_root() / "workspace_migrations"
    )
    root.mkdir(parents=True, exist_ok=True)
    return root


def _create_verified_backup(
    workspace: Path,
    *,
    backup_root: str | Path | None,
) -> tuple[WorkspacePackageExportResult, str]:
    root = _backup_root(backup_root)
    export = export_workspace_package(
        workspace,
        root,
        include_preferences=False,
    )
    validate_workspace_package(export.package_path)
    return export, _sha256_file(export.package_path)


def _frames_equal(first: pd.DataFrame, second: pd.DataFrame) -> bool:
    try:
        pd.testing.assert_frame_equal(
            first.reset_index(drop=True),
            second.reset_index(drop=True),
            check_dtype=False,
            check_exact=True,
            check_like=False,
        )
    except AssertionError:
        return False
    return True


def _primary_variant(
    workspace: Path,
    source_spectrum_id: str,
) -> ProcessingVariant | None:
    variants = list_processing_variants(
        workspace,
        source_spectrum_id=source_spectrum_id,
    )
    primary = [variant for variant in variants if variant.is_primary]
    if len(primary) > 1:
        raise WorkspaceMigrationConflictError(
            source_spectrum_id,
            "存在多個主要處理分支。",
        )
    if not primary:
        if variants:
            raise WorkspaceMigrationConflictError(
                source_spectrum_id,
                "已有處理分支，但沒有可判定的主要分支。",
            )
        return None
    return primary[0]


def _ensure_primary_variant(
    workspace: Path,
    source_spectrum_id: str,
    config: dict[str, Any] | None,
) -> tuple[ProcessingVariant, str]:
    variant = _primary_variant(workspace, source_spectrum_id)
    if variant is None:
        return (
            create_processing_variant(
                workspace,
                source_spectrum_id,
                config=config,
                is_primary=True,
            ),
            "created",
        )

    if config is None:
        return variant, "reused"

    if variant.setting_status is ProcessingSettingStatus.INCOMPLETE:
        if variant.active_result_id is not None:
            raise WorkspaceMigrationConflictError(
                source_spectrum_id,
                "未完成設定的主要分支已連結正式結果。",
            )
        return (
            update_processing_variant_config(
                workspace,
                variant.processing_variant_id,
                config,
            ),
            "updated",
        )

    if variant.confirmed_config is None:
        raise WorkspaceMigrationConflictError(
            source_spectrum_id,
            "完成的主要分支缺少 confirmed_config。",
        )
    if not processing_configs_equal(variant.confirmed_config, config):
        raise WorkspaceMigrationConflictError(
            source_spectrum_id,
            "既有主要分支設定與舊工作區 confirmed_config 不一致。",
        )
    return variant, "reused"


def _ensure_legacy_result(
    workspace: Path,
    *,
    source_spectrum_id: str,
    variant: ProcessingVariant,
    legacy_data: pd.DataFrame,
    config: dict[str, Any],
    processing_history: list[str],
    warning_messages: list[str],
) -> tuple[ProcessingResult, str]:
    if variant.active_result_id is None:
        return (
            save_processing_result(
                workspace,
                variant.processing_variant_id,
                legacy_data,
                processing_history=processing_history,
                warning_messages=warning_messages,
                software_version=LEGACY_RESULT_SOFTWARE_VERSION,
            ),
            "created",
        )

    result = get_processing_result(workspace, variant.active_result_id)
    if result.source_spectrum_id != source_spectrum_id:
        raise WorkspaceMigrationConflictError(
            source_spectrum_id,
            "主要分支連結到其他原始資料的正式結果。",
        )
    if result.processing_variant_id != variant.processing_variant_id:
        raise WorkspaceMigrationConflictError(
            source_spectrum_id,
            "主要分支與正式結果的 lineage 不一致。",
        )
    if not processing_configs_equal(result.config_snapshot, config):
        raise WorkspaceMigrationConflictError(
            source_spectrum_id,
            "既有正式結果的設定快照與舊工作區設定不一致。",
        )
    current_data = load_processing_result_data(workspace, result.processing_result_id)
    if not _frames_equal(current_data, legacy_data):
        raise WorkspaceMigrationConflictError(
            source_spectrum_id,
            "既有正式結果與舊 processed CSV 的數值不一致。",
        )
    return result, "reused"


def _source_migration(
    workspace: Path,
    entry: dict[str, Any],
    setting_record: dict[str, Any],
) -> SourceProcessingMigration:
    source_id = str(entry["spectrum_id"])
    config = (
        dict(setting_record["confirmed_config"])
        if setting_record.get("status") == SETTING_COMPLETE
        and isinstance(setting_record.get("confirmed_config"), dict)
        else None
    )
    variant, variant_action = _ensure_primary_variant(
        workspace,
        source_id,
        config,
    )

    spectrum = load_spectrum_from_workspace(workspace, source_id)
    legacy_processed_file = (
        str(entry["processed_file"])
        if entry.get("processed_file") is not None
        else None
    )
    result_id: str | None = None
    result_action = "none"
    note = ""

    if spectrum.processed_data is not None:
        if config is None:
            result_action = "unresolved"
            note = (
                "舊工作區有 processed CSV，但沒有可驗證的完整處理設定；"
                "已保留舊結果，未建立 ProcessingResult。"
            )
        else:
            result, result_action = _ensure_legacy_result(
                workspace,
                source_spectrum_id=source_id,
                variant=variant,
                legacy_data=spectrum.processed_data,
                config=config,
                processing_history=list(spectrum.processing_history),
                warning_messages=list(spectrum.metadata.warning_messages),
            )
            result_id = result.processing_result_id

    return SourceProcessingMigration(
        source_spectrum_id=source_id,
        processing_variant_id=variant.processing_variant_id,
        processing_result_id=result_id,
        setting_status=variant.setting_status.value,
        variant_action=variant_action,
        result_action=result_action,
        legacy_processed_file=legacy_processed_file,
        note=note,
    )


def _record_payload(
    *,
    manifest: dict[str, Any],
    started_at: str,
    completed_at: str,
    backup_export: WorkspacePackageExportResult,
    backup_sha256: str,
    sources: list[SourceProcessingMigration],
) -> dict[str, Any]:
    return {
        "schema_version": PROCESSING_FOUNDATION_MIGRATION_SCHEMA_VERSION,
        "migration_id": PROCESSING_FOUNDATION_MIGRATION_ID,
        "status": "completed",
        "application_version": APP_VERSION,
        "legacy_result_software_version": LEGACY_RESULT_SOFTWARE_VERSION,
        "workspace_id": str(manifest["workspace_id"]),
        "workspace_schema_version": manifest["schema_version"],
        "started_at": started_at,
        "completed_at": completed_at,
        "backup": {
            "package_file_name": backup_export.package_path.name,
            "package_id": backup_export.info.package_id,
            "sha256": backup_sha256,
        },
        "summary": {
            "source_count": len(sources),
            "variants_created": sum(
                source.variant_action == "created" for source in sources
            ),
            "variants_reused": sum(
                source.variant_action in {"reused", "updated"} for source in sources
            ),
            "results_created": sum(
                source.result_action == "created" for source in sources
            ),
            "results_reused": sum(
                source.result_action == "reused" for source in sources
            ),
            "unresolved_legacy_results": sum(
                source.result_action == "unresolved" for source in sources
            ),
        },
        "sources": [source.to_dict() for source in sources],
    }


def _validate_completed_record(
    workspace: Path,
    payload: dict[str, Any],
) -> tuple[SourceProcessingMigration, ...]:
    if payload.get("schema_version") != PROCESSING_FOUNDATION_MIGRATION_SCHEMA_VERSION:
        raise WorkspaceMigrationValidationError("完成的遷移紀錄版本不相容。")
    if payload.get("migration_id") != PROCESSING_FOUNDATION_MIGRATION_ID:
        raise WorkspaceMigrationValidationError("完成的遷移紀錄識別碼不相容。")
    if payload.get("status") != "completed":
        raise WorkspaceMigrationValidationError("完成的遷移紀錄狀態不正確。")

    manifest = load_workspace(workspace)
    if payload.get("workspace_id") != manifest.get("workspace_id"):
        raise WorkspaceMigrationValidationError("遷移紀錄的 workspace_id 不一致。")

    source_values = payload.get("sources")
    if not isinstance(source_values, list):
        raise WorkspaceMigrationValidationError("遷移紀錄缺少來源清單。")
    sources = tuple(
        SourceProcessingMigration.from_dict(dict(value))
        for value in source_values
        if isinstance(value, dict)
    )
    if len(sources) != len(source_values):
        raise WorkspaceMigrationValidationError("遷移紀錄來源格式不正確。")

    manifest_source_ids = set(manifest["spectra"])
    recorded_source_ids = {source.source_spectrum_id for source in sources}
    if recorded_source_ids != manifest_source_ids:
        raise WorkspaceMigrationValidationError(
            "遷移完成後工作區來源集合已改變；需要重新建立遷移基準。"
        )

    for source in sources:
        variant = get_processing_variant(workspace, source.processing_variant_id)
        if variant.source_spectrum_id != source.source_spectrum_id:
            raise WorkspaceMigrationValidationError(
                f"處理分支來源不一致：{source.processing_variant_id}"
            )
        if not variant.is_primary:
            raise WorkspaceMigrationValidationError(
                f"遷移分支不再是主要分支：{source.processing_variant_id}"
            )
        if source.processing_result_id is not None:
            result = get_processing_result(workspace, source.processing_result_id)
            if result.processing_variant_id != source.processing_variant_id:
                raise WorkspaceMigrationValidationError(
                    f"正式結果 lineage 不一致：{source.processing_result_id}"
                )
            load_processing_result_data(workspace, source.processing_result_id)
    return sources


def _report_from_record(
    workspace: Path,
    payload: dict[str, Any],
    *,
    backup_root: str | Path | None,
    recovered_incomplete_attempt: bool,
) -> ProcessingFoundationMigrationReport:
    sources = _validate_completed_record(workspace, payload)
    summary = payload.get("summary", {})
    backup = payload.get("backup", {})
    backup_path: Path | None = None
    file_name = backup.get("package_file_name") if isinstance(backup, dict) else None
    if isinstance(file_name, str) and file_name:
        candidate = _backup_root(backup_root) / file_name
        if candidate.is_file():
            backup_path = candidate
    return ProcessingFoundationMigrationReport(
        workspace_path=workspace,
        workspace_id=str(payload["workspace_id"]),
        migration_id=PROCESSING_FOUNDATION_MIGRATION_ID,
        already_migrated=True,
        recovered_incomplete_attempt=recovered_incomplete_attempt,
        backup_package_path=backup_path,
        backup_sha256=(
            str(backup.get("sha256"))
            if isinstance(backup, dict) and backup.get("sha256") is not None
            else None
        ),
        started_at=str(payload["started_at"]),
        completed_at=str(payload["completed_at"]),
        source_count=int(summary.get("source_count", len(sources))),
        variants_created=int(summary.get("variants_created", 0)),
        variants_reused=int(summary.get("variants_reused", 0)),
        results_created=int(summary.get("results_created", 0)),
        results_reused=int(summary.get("results_reused", 0)),
        unresolved_legacy_results=int(
            summary.get("unresolved_legacy_results", 0)
        ),
        sources=sources,
    )


def migrate_legacy_workspace_processing(
    workspace_path: str | Path,
    *,
    backup_root: str | Path | None = None,
) -> ProcessingFoundationMigrationReport:
    """Migrate one v0.3-style workspace into the v0.4 processing data layer.

    The current legacy source metadata and ``processed_file`` entries are kept
    unchanged for compatibility. The operation first exports and validates a
    complete workspace package, then creates independent primary variants and
    formal result copies. A caught or previously interrupted attempt is rolled
    back to the processing-artifact state that existed before migration.
    """

    workspace = Path(workspace_path).expanduser().resolve()
    manifest = load_workspace(workspace)

    completed_path = _completed_record_path(workspace)
    recovered = False
    if completed_path.exists():
        if _journal_path(workspace).exists():
            _cleanup_transaction_files(workspace)
        payload = _read_json_object(completed_path, "完成的遷移紀錄")
        return _report_from_record(
            workspace,
            payload,
            backup_root=backup_root,
            recovered_incomplete_attempt=False,
        )

    if _journal_path(workspace).exists():
        recovered = recover_incomplete_processing_foundation_migration(workspace)

    started_at = _utc_now_iso()
    backup_export, backup_sha256 = _create_verified_backup(
        workspace,
        backup_root=backup_root,
    )
    _prepare_journal(
        workspace,
        backup_package=backup_export.package_path,
        backup_sha256=backup_sha256,
        started_at=started_at,
    )

    try:
        entries = list_workspace_spectra(workspace)
        settings = get_setting_records(workspace, entries)
        sources = [
            _source_migration(
                workspace,
                entry,
                settings[str(entry["spectrum_id"])],
            )
            for entry in entries
        ]
        completed_at = _utc_now_iso()
        record = _record_payload(
            manifest=manifest,
            started_at=started_at,
            completed_at=completed_at,
            backup_export=backup_export,
            backup_sha256=backup_sha256,
            sources=sources,
        )
        _write_json_atomic(completed_path, record)
    except Exception as exc:
        try:
            recover_incomplete_processing_foundation_migration(workspace)
        except Exception as rollback_exc:
            raise WorkspaceMigrationError(
                "工作區遷移失敗，且自動復原也失敗；請保留備份 ZIP 並停止操作。",
                backup_package_path=backup_export.package_path,
            ) from rollback_exc

        if isinstance(exc, WorkspaceMigrationError):
            exc.backup_package_path = backup_export.package_path
            raise
        raise WorkspaceMigrationError(
            f"工作區遷移失敗，已還原新資料層：{exc}",
            backup_package_path=backup_export.package_path,
        ) from exc

    _cleanup_transaction_files(workspace)
    payload = _read_json_object(completed_path, "完成的遷移紀錄")
    sources = _validate_completed_record(workspace, payload)
    summary = payload["summary"]
    return ProcessingFoundationMigrationReport(
        workspace_path=workspace,
        workspace_id=str(manifest["workspace_id"]),
        migration_id=PROCESSING_FOUNDATION_MIGRATION_ID,
        already_migrated=False,
        recovered_incomplete_attempt=recovered,
        backup_package_path=backup_export.package_path,
        backup_sha256=backup_sha256,
        started_at=started_at,
        completed_at=str(payload["completed_at"]),
        source_count=int(summary["source_count"]),
        variants_created=int(summary["variants_created"]),
        variants_reused=int(summary["variants_reused"]),
        results_created=int(summary["results_created"]),
        results_reused=int(summary["results_reused"]),
        unresolved_legacy_results=int(summary["unresolved_legacy_results"]),
        sources=sources,
    )
