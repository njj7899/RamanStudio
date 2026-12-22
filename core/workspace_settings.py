"""Per-spectrum setting confirmation state for one workspace."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .raman_config import RamanConfig
from .workspace import (
    list_workspace_spectra,
    load_spectrum_from_workspace,
    load_workspace,
)

SETTING_COMPLETE = "complete"
SETTING_INCOMPLETE = "incomplete"
_VALID_STATUSES = {SETTING_COMPLETE, SETTING_INCOMPLETE}
_STATE_SCHEMA_VERSION = 1


def _state_path(workspace_path: str | Path) -> Path:
    return Path(workspace_path) / "metadata" / "setting_states.json"


def _read_state(workspace_path: str | Path) -> dict[str, Any]:
    path = _state_path(workspace_path)
    if not path.exists():
        return {"schema_version": _STATE_SCHEMA_VERSION, "spectra": {}}

    try:
        with path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError):
        return {"schema_version": _STATE_SCHEMA_VERSION, "spectra": {}}

    if not isinstance(payload, dict) or not isinstance(payload.get("spectra"), dict):
        return {"schema_version": _STATE_SCHEMA_VERSION, "spectra": {}}
    return payload


def _write_state(workspace_path: str | Path, payload: dict[str, Any]) -> None:
    path = _state_path(workspace_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(payload)
    payload["schema_version"] = _STATE_SCHEMA_VERSION
    payload.setdefault("spectra", {})
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
    temporary.replace(path)


def _normalized_config(config_data: dict[str, Any]) -> dict[str, Any]:
    """Normalize JSON-loaded lists and legacy aliases through RamanConfig."""

    return RamanConfig.from_dict(config_data).to_dict()


def _legacy_record(
    workspace_path: str | Path,
    entry: dict[str, Any],
) -> dict[str, Any]:
    """Infer state for workspaces created before setting states existed."""

    if entry.get("processed_file"):
        try:
            spectrum = load_spectrum_from_workspace(
                workspace_path,
                str(entry["spectrum_id"]),
            )
        except Exception:
            spectrum = None
        if spectrum is not None and isinstance(spectrum.processing_config, dict):
            try:
                normalized = _normalized_config(spectrum.processing_config)
            except (TypeError, ValueError):
                normalized = None
            if normalized is not None:
                return {
                    "status": SETTING_COMPLETE,
                    "confirmed_config": normalized,
                }

    return {
        "status": SETTING_INCOMPLETE,
        "confirmed_config": None,
    }


def get_setting_records(
    workspace_path: str | Path,
    entries: Iterable[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return normalized setting records for all requested spectra."""

    workspace_entries = list(entries) if entries is not None else list_workspace_spectra(
        workspace_path
    )
    stored_records = _read_state(workspace_path).get("spectra", {})
    result: dict[str, dict[str, Any]] = {}

    for entry in workspace_entries:
        spectrum_id = str(entry["spectrum_id"])
        stored = stored_records.get(spectrum_id)
        if isinstance(stored, dict) and stored.get("status") in _VALID_STATUSES:
            status = str(stored["status"])
            config_data = stored.get("confirmed_config")
            if status == SETTING_COMPLETE and isinstance(config_data, dict):
                try:
                    normalized = _normalized_config(config_data)
                except (TypeError, ValueError):
                    result[spectrum_id] = {
                        "status": SETTING_INCOMPLETE,
                        "confirmed_config": None,
                    }
                else:
                    result[spectrum_id] = {
                        "status": SETTING_COMPLETE,
                        "confirmed_config": normalized,
                    }
            else:
                result[spectrum_id] = {
                    "status": SETTING_INCOMPLETE,
                    "confirmed_config": None,
                }
            continue

        result[spectrum_id] = _legacy_record(workspace_path, entry)

    return result


def set_setting_complete(
    workspace_path: str | Path,
    spectrum_id: str,
    config: RamanConfig | dict[str, Any],
) -> None:
    """Confirm the processing configuration for one spectrum."""

    manifest = load_workspace(workspace_path)
    if spectrum_id not in manifest["spectra"]:
        raise KeyError(f"工作階段中找不到資料：{spectrum_id}")

    normalized = (
        config.to_dict()
        if isinstance(config, RamanConfig)
        else _normalized_config(config)
    )
    payload = _read_state(workspace_path)
    payload.setdefault("spectra", {})[spectrum_id] = {
        "status": SETTING_COMPLETE,
        "confirmed_config": normalized,
    }
    _write_state(workspace_path, payload)


def set_setting_incomplete(
    workspace_path: str | Path,
    spectrum_id: str,
) -> None:
    """Return one spectrum to the unconfirmed setting state."""

    manifest = load_workspace(workspace_path)
    if spectrum_id not in manifest["spectra"]:
        raise KeyError(f"工作階段中找不到資料：{spectrum_id}")

    payload = _read_state(workspace_path)
    payload.setdefault("spectra", {})[spectrum_id] = {
        "status": SETTING_INCOMPLETE,
        "confirmed_config": None,
    }
    _write_state(workspace_path, payload)


def _processing_group_payload(config_data: dict[str, Any]) -> dict[str, Any]:
    """Return canonical user-owned settings for the short display identifier.

    Formal processing records source-specific effective window sizes for
    reproducibility.  Those values describe one execution rather than a user
    setting, so they must not change the four-character setting-group code.
    """

    try:
        normalized = _normalized_config(config_data)
    except (TypeError, ValueError):
        normalized = config_data
    processing = dict(normalized.get("processing", {}))
    processing["smoothing_effective_points"] = None
    processing["percentile_effective_points"] = None
    return {
        "processing": processing,
        "peaks": normalized.get("peaks", {}),
    }


def processing_group_id(config_data: dict[str, Any] | None) -> str:
    """Return a compact identifier for equal user-owned processing settings."""

    if not isinstance(config_data, dict):
        return "—"
    serialized = json.dumps(
        _processing_group_payload(config_data),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha1(serialized).hexdigest()[:4].upper()


def _percent_label(ratio: Any) -> str:
    try:
        value = float(ratio) * 100.0
    except (TypeError, ValueError):
        return "?%"
    return f"{value:g}%"


def _savgol_window_label(processing: dict[str, Any]) -> str:
    effective = processing.get("smoothing_effective_points")
    if effective is not None:
        try:
            return str(int(effective))
        except (TypeError, ValueError):
            pass

    mode = str(processing.get("smoothing_window_mode", "ratio"))
    if mode == "points":
        try:
            return str(int(processing.get("smoothing_window_points", 0)))
        except (TypeError, ValueError):
            return "?"
    return _percent_label(processing.get("smoothing_window_ratio", 0.01))


def smoothing_summary(processing: dict[str, Any]) -> str:
    """Return a compact smoothing summary for narrow batch tables."""

    if not processing.get("smoothing_enabled"):
        return "未平滑"

    method = str(processing.get("smoothing_method", "simple")).strip().lower()
    if method in {"", "moving_average", "simple"}:
        return f"簡易 {_percent_label(processing.get('smoothing_window_ratio', 0.01))}"

    order = int(processing.get("savgol_polynomial_order", 2))
    savgol = f"S-G {_savgol_window_label(processing)}/{order}"
    if method == "savgol":
        return savgol

    if method == "percentile_savgol":
        percentile_value = float(processing.get("percentile_value", 50.0))
        percentile_window = processing.get("percentile_effective_points")
        if percentile_window is None:
            percentile_window = processing.get("percentile_window_points", 5)
        try:
            percentile_window_text = str(int(percentile_window))
        except (TypeError, ValueError):
            percentile_window_text = "?"
        return f"P{percentile_value:g}/{percentile_window_text}+{savgol}"

    return method or "平滑"


def processing_summary(config_data: dict[str, Any] | None) -> str:
    """Return a short table-friendly summary of basic processing choices."""

    if not isinstance(config_data, dict):
        return "尚未設定"

    processing = config_data.get("processing", {})
    x_min = processing.get("x_min")
    x_max = processing.get("x_max")
    if x_min is None and x_max is None:
        range_label = "全範圍"
    else:
        left = "起點" if x_min is None else f"{float(x_min):g}"
        right = "終點" if x_max is None else f"{float(x_max):g}"
        range_label = f"{left}–{right}"

    unit_label = "counts/s" if processing.get("normalize_by_time") else "counts"
    smooth_label = smoothing_summary(processing)
    if processing.get("baseline_enabled"):
        baseline_label = str(processing.get("baseline_method", "none")).upper()
    else:
        baseline_label = "無基線"
    clip_label = "歸零" if processing.get("clip_negative_corrected") else "保留負值"
    return "・".join(
        [range_label, unit_label, smooth_label, baseline_label, clip_label]
    )
