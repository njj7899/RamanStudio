"""Minimal persistent personal defaults for the Raman Data Tool."""

from __future__ import annotations

import json
import shutil
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from core import app_paths
from core.raman_config import RamanConfig

_SCHEMA_VERSION = 1
_CONFIG_SECTIONS = ("processing", "peaks", "plot")
_PROCESSING_SECTIONS = ("processing", "peaks")
_UI_DEFAULTS: dict[str, dict[str, Any]] = {
    "processing_batch": {
        "show_batch_previews": False,
    },
    "overlay_plot": {
        "normalization_method": "none",
        "show_legend": True,
    },
    "overlay_normalization": {
        "range_step": 0.1,
        "x_min": None,
        "x_max": None,
    },
    "single_plot": {
        "title_suffix": "",
        "output_name_suffix": "_單數據圖",
        "normalization_method": "none",
        "normalization_range_step": 0.1,
        "normalization_x_min": None,
        "normalization_x_max": None,
        "use_x_range": False,
        "x_min": None,
        "x_max": None,
        "use_y_range": False,
        "y_min": None,
        "y_max": None,
        "figure_width": 11.0,
        "figure_height": 6.0,
        "curve_defaults": {
            "counts_per_s": False,
            "smoothed": False,
            "background": False,
            "corrected": True,
        },
        "show_peak_markers": False,
        "show_peak_labels": False,
    },
    "segment_plot": {
        "x_min": None,
        "x_max": None,
        "y_mode": "auto",
        "manual_y_min": None,
        "manual_y_max": None,
        "title_suffix": "",
        "output_name_suffix": "_區段圖",
    },
    "single_segment": {
        "x_min": None,
        "x_max": None,
        "y_mode": "auto",
        "manual_y_min": None,
        "manual_y_max": None,
    },
    "overlay_segment": {
        "x_min": None,
        "x_max": None,
        "y_mode": "auto",
        "manual_y_min": None,
        "manual_y_max": None,
    },
}


def _preferences_target(path: str | Path | None) -> Path:
    if path is None:
        return app_paths.preferences_file()
    return Path(path).expanduser().resolve()


def _read_preferences(path: Path) -> tuple[dict[str, Any], str | None]:
    if not path.exists():
        return {}, None

    try:
        with path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError):
        return {}, "個人預設設定檔無法讀取，這次已改用程式內建值。"

    if not isinstance(payload, dict):
        return {}, "個人預設設定檔格式不正確，這次已改用程式內建值。"
    return payload, None


def _write_preferences(payload: Mapping[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = dict(payload)
    data["schema_version"] = _SCHEMA_VERSION
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
    temporary.replace(path)


def _known_only(values: Any, template: Any) -> Any:
    if isinstance(template, Mapping):
        if not isinstance(values, Mapping):
            return {}
        return {
            key: _known_only(values[key], template_value)
            for key, template_value in template.items()
            if key in values
        }
    return deepcopy(values)


def _deep_merge(base: Mapping[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(dict(base))
    for key, value in overrides.items():
        if (
            key in result
            and isinstance(result[key], Mapping)
            and isinstance(value, Mapping)
        ):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def effective_raman_config(
    path: str | Path | None = None,
) -> tuple[RamanConfig, str | None]:
    """Return built-in config overlaid with known saved defaults."""

    target = _preferences_target(path)
    built_in = RamanConfig()
    merged = built_in.to_dict()
    payload, warning = _read_preferences(target)

    for section_name in _CONFIG_SECTIONS:
        saved_section = payload.get(section_name)
        if not isinstance(saved_section, dict):
            continue
        known_fields = merged[section_name]
        known_fields.update(
            {
                key: value
                for key, value in saved_section.items()
                if key in known_fields
            }
        )

    try:
        return RamanConfig.from_dict(merged), warning
    except (TypeError, ValueError):
        return (
            built_in,
            "個人預設包含無效參數，這次已改用程式內建值。",
        )


def save_raman_sections(
    config: RamanConfig,
    sections: tuple[str, ...] | list[str],
    path: str | Path | None = None,
) -> None:
    """Save selected RamanConfig sections without changing other defaults."""

    config.validate_or_raise()
    target = _preferences_target(path)
    payload, _ = _read_preferences(target)
    config_data = config.to_dict()

    for section_name in sections:
        if section_name not in _CONFIG_SECTIONS:
            raise KeyError(f"Unknown RamanConfig section: {section_name}")
        payload[section_name] = config_data[section_name]

    _write_preferences(payload, target)


def save_processing_defaults(
    config: RamanConfig,
    path: str | Path | None = None,
) -> None:
    """Save the processing card's processing and peak settings."""

    save_raman_sections(config, _PROCESSING_SECTIONS, path)


def get_ui_defaults(
    section: str,
    path: str | Path | None = None,
) -> dict[str, Any]:
    """Return built-in UI defaults overlaid with known saved fields."""

    if section not in _UI_DEFAULTS:
        raise KeyError(f"Unknown UI defaults section: {section}")

    built_in = deepcopy(_UI_DEFAULTS[section])
    payload, _ = _read_preferences(_preferences_target(path))
    ui_defaults = payload.get("ui_defaults", {})
    saved_values = (
        ui_defaults.get(section, {})
        if isinstance(ui_defaults, dict)
        else {}
    )
    return _deep_merge(built_in, _known_only(saved_values, built_in))


def save_ui_defaults(
    section: str,
    values: Mapping[str, Any],
    path: str | Path | None = None,
) -> None:
    """Save known fields for one UI section."""

    if section not in _UI_DEFAULTS:
        raise KeyError(f"Unknown UI defaults section: {section}")

    target = _preferences_target(path)
    payload, _ = _read_preferences(target)
    ui_defaults = payload.setdefault("ui_defaults", {})
    if not isinstance(ui_defaults, dict):
        ui_defaults = {}
        payload["ui_defaults"] = ui_defaults

    current = ui_defaults.get(section, {})
    if not isinstance(current, dict):
        current = {}
    ui_defaults[section] = _deep_merge(
        current,
        _known_only(values, _UI_DEFAULTS[section]),
    )
    _write_preferences(payload, target)


def reset_all_user_preferences(
    path: str | Path | None = None,
) -> bool:
    """Delete all personal defaults and report whether a file was removed."""

    target = _preferences_target(path)
    if not target.exists():
        return False
    target.unlink()
    return True


def validate_user_preferences_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize a portable personal-preferences payload.

    Unknown fields are ignored so one component cannot inject arbitrary settings.
    Known Raman configuration values are validated through ``RamanConfig``.
    """

    if not isinstance(payload, Mapping):
        raise ValueError("個人預設內容必須是 JSON 物件。")
    if payload.get("schema_version") != _SCHEMA_VERSION:
        raise ValueError("個人預設 Schema 版本不相容。")

    built_in = RamanConfig().to_dict()
    merged = deepcopy(built_in)
    normalized: dict[str, Any] = {"schema_version": _SCHEMA_VERSION}

    for section_name in _CONFIG_SECTIONS:
        if section_name not in payload:
            continue
        saved_section = payload[section_name]
        if not isinstance(saved_section, Mapping):
            raise ValueError(f"個人預設區段格式錯誤：{section_name}")
        known = {
            key: deepcopy(value)
            for key, value in saved_section.items()
            if key in built_in[section_name]
        }
        merged[section_name].update(known)
        normalized[section_name] = known

    config = RamanConfig.from_dict(merged)
    config.validate_or_raise()

    if "ui_defaults" in payload:
        ui_payload = payload["ui_defaults"]
        if not isinstance(ui_payload, Mapping):
            raise ValueError("個人預設的 ui_defaults 格式錯誤。")
        normalized_ui: dict[str, Any] = {}
        for section_name, template in _UI_DEFAULTS.items():
            if section_name not in ui_payload:
                continue
            section_values = ui_payload[section_name]
            if not isinstance(section_values, Mapping):
                raise ValueError(f"個人介面預設區段格式錯誤：{section_name}")
            normalized_ui[section_name] = _known_only(section_values, template)
        if normalized_ui:
            normalized["ui_defaults"] = normalized_ui

    return normalized


def read_user_preferences_payload(
    path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Read a strict, normalized payload for packaging; return ``None`` if absent."""

    target = _preferences_target(path)
    if not target.exists():
        return None
    try:
        with target.open("r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"個人預設設定檔無法讀取：{target}") from exc
    if not isinstance(payload, Mapping):
        raise ValueError("個人預設設定檔格式不正確。")
    return validate_user_preferences_payload(payload)


def replace_user_preferences_payload(
    payload: Mapping[str, Any],
    path: str | Path | None = None,
) -> None:
    """Atomically replace personal preferences with a validated payload."""

    normalized = validate_user_preferences_payload(payload)
    _write_preferences(normalized, _preferences_target(path))


def backup_user_preferences(
    backup_root: str | Path,
    path: str | Path | None = None,
) -> Path | None:
    """Copy the current preferences file into a timestamped backup location."""

    source = _preferences_target(path)
    if not source.exists():
        return None
    root = Path(backup_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = root / (
        f"user_defaults-before-package-import-{stamp}-{uuid.uuid4().hex[:8]}.tmp"
    )
    shutil.copy2(source, backup)
    return backup
