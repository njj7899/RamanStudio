"""Independent package component for personal Raman Tool preferences."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import app_paths
from .user_preferences import (
    backup_user_preferences,
    read_user_preferences_payload,
    replace_user_preferences_payload,
    validate_user_preferences_payload,
)

PREFERENCES_COMPONENT_TYPE = "raman_preferences"
PREFERENCES_COMPONENT_SCHEMA_VERSION = 1
PREFERENCES_COMPONENT_MANIFEST = "component_manifest.json"
PREFERENCES_PAYLOAD_FILE = "user_defaults.json"


class PreferencesPackageError(ValueError):
    """Raised when a packaged preferences component is invalid or cannot apply."""


@dataclass(frozen=True, slots=True)
class PreferencesComponentInfo:
    component_root: Path
    preferences_schema_version: int
    exported_at: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class PreferencesApplyResult:
    target_path: Path
    backup_path: Path | None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise PreferencesPackageError(f"{label} 無法讀取：{path}") from exc
    if not isinstance(payload, dict):
        raise PreferencesPackageError(f"{label} 必須是 JSON 物件：{path}")
    return payload


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)


def stage_preferences_component(
    component_root: str | Path,
    *,
    source_path: str | Path | None = None,
) -> PreferencesComponentInfo | None:
    """Create an independent preferences component, or return ``None`` if absent."""

    payload = read_user_preferences_payload(source_path)
    if payload is None:
        return None
    normalized = validate_user_preferences_payload(payload)

    root = Path(component_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=False)
    payload_path = root / PREFERENCES_PAYLOAD_FILE
    _write_json(payload_path, normalized)

    exported_at = _utc_now_iso()
    digest = _sha256(payload_path)
    size = payload_path.stat().st_size
    manifest = {
        "component_type": PREFERENCES_COMPONENT_TYPE,
        "component_schema_version": PREFERENCES_COMPONENT_SCHEMA_VERSION,
        "preferences_schema_version": normalized["schema_version"],
        "exported_at": exported_at,
        "payload_file": PREFERENCES_PAYLOAD_FILE,
        "file": {
            "path": PREFERENCES_PAYLOAD_FILE,
            "size_bytes": size,
            "sha256": digest,
        },
        "extensions": {},
    }
    _write_json(root / PREFERENCES_COMPONENT_MANIFEST, manifest)
    return PreferencesComponentInfo(
        component_root=root,
        preferences_schema_version=int(normalized["schema_version"]),
        exported_at=exported_at,
        size_bytes=size,
        sha256=digest,
    )


def validate_preferences_component(
    component_root: str | Path,
) -> PreferencesComponentInfo:
    """Validate the component manifest, payload hash, and preferences schema."""

    root = Path(component_root).expanduser().resolve()
    manifest = _read_json_object(
        root / PREFERENCES_COMPONENT_MANIFEST,
        "個人預設元件索引",
    )
    if manifest.get("component_type") != PREFERENCES_COMPONENT_TYPE:
        raise PreferencesPackageError("個人預設元件類型不正確。")
    if manifest.get("component_schema_version") != PREFERENCES_COMPONENT_SCHEMA_VERSION:
        raise PreferencesPackageError("個人預設元件版本不相容。")
    if manifest.get("payload_file") != PREFERENCES_PAYLOAD_FILE:
        raise PreferencesPackageError("個人預設元件的檔案位置不正確。")

    record = manifest.get("file")
    if not isinstance(record, dict) or record.get("path") != PREFERENCES_PAYLOAD_FILE:
        raise PreferencesPackageError("個人預設元件缺少有效檔案紀錄。")

    payload_path = root / PREFERENCES_PAYLOAD_FILE
    if not payload_path.is_file():
        raise PreferencesPackageError("個人預設元件缺少 user_defaults.json。")
    expected_size = record.get("size_bytes")
    expected_hash = record.get("sha256")
    if not isinstance(expected_size, int) or expected_size < 0:
        raise PreferencesPackageError("個人預設元件的檔案大小紀錄無效。")
    if not isinstance(expected_hash, str) or len(expected_hash) != 64:
        raise PreferencesPackageError("個人預設元件的 SHA-256 紀錄無效。")
    if payload_path.stat().st_size != expected_size:
        raise PreferencesPackageError("個人預設元件的檔案大小不符。")
    actual_hash = _sha256(payload_path)
    if actual_hash != expected_hash:
        raise PreferencesPackageError("個人預設元件的 SHA-256 驗證失敗。")

    payload = _read_json_object(payload_path, "個人預設內容")
    normalized = validate_user_preferences_payload(payload)
    schema_version = manifest.get("preferences_schema_version")
    if schema_version != normalized.get("schema_version"):
        raise PreferencesPackageError("個人預設 Schema 版本紀錄不一致。")

    exported_at = manifest.get("exported_at")
    if not isinstance(exported_at, str) or not exported_at:
        raise PreferencesPackageError("個人預設元件缺少匯出時間。")

    return PreferencesComponentInfo(
        component_root=root,
        preferences_schema_version=int(schema_version),
        exported_at=exported_at,
        size_bytes=expected_size,
        sha256=actual_hash,
    )


def apply_preferences_component(
    component_root: str | Path,
    *,
    target_path: str | Path | None = None,
    backup_root: str | Path | None = None,
) -> PreferencesApplyResult:
    """Apply a validated preferences component independently of workspace import."""

    info = validate_preferences_component(component_root)
    payload = _read_json_object(
        info.component_root / PREFERENCES_PAYLOAD_FILE,
        "個人預設內容",
    )
    target = (
        Path(target_path).expanduser().resolve()
        if target_path is not None
        else app_paths.preferences_file()
    )
    backup_directory = (
        Path(backup_root).expanduser().resolve()
        if backup_root is not None
        else app_paths.backups_root() / "preferences"
    )
    backup = backup_user_preferences(backup_directory, target)

    try:
        replace_user_preferences_payload(payload, target)
    except Exception as exc:
        try:
            if backup is not None and backup.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, target)
            else:
                target.unlink(missing_ok=True)
        except OSError:
            pass
        raise PreferencesPackageError("無法套用封裝中的個人預設，已嘗試恢復原設定。") from exc

    return PreferencesApplyResult(target_path=target, backup_path=backup)
