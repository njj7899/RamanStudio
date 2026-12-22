"""Build Origin-friendly wide CSV tables from finalized display data."""

from __future__ import annotations

from collections import Counter
from typing import Iterable

import numpy as np
import pandas as pd


_SINGLE_OUTPUT_TYPES = {"single_plot", "single_plot_segment"}
_OVERLAY_OUTPUT_TYPES = {"overlay", "overlay_segment"}


def _unique_labels(labels: Iterable[str]) -> list[str]:
    """Return stable, human-readable labels without duplicate column names."""

    raw = [str(label).strip() or "曲線" for label in labels]
    totals = Counter(raw)
    seen: Counter[str] = Counter()
    result: list[str] = []
    for label in raw:
        seen[label] += 1
        if totals[label] == 1:
            result.append(label)
        else:
            result.append(f"{label} ({seen[label]})")
    return result


def _display_intensity_column(frame: pd.DataFrame) -> str:
    for column in ("displayed_intensity", "intensity", "normalized_intensity"):
        if column in frame.columns:
            return column
    raise KeyError("輸出資料缺少可供 Origin 繪圖的強度欄位。")


def _build_single_origin_frame(data: pd.DataFrame) -> pd.DataFrame:
    required = {"record_type", "curve", "raman_shift_cm^-1"}
    missing = required - set(data.columns)
    if missing:
        raise KeyError(f"單圖 Origin 輸出缺少欄位：{sorted(missing)}")

    curve_rows = data.loc[data["record_type"] == "curve"].copy()
    if curve_rows.empty:
        raise ValueError("單圖輸出沒有可供 Origin 使用的曲線資料。")

    intensity_column = _display_intensity_column(curve_rows)
    group_column = "curve_key" if "curve_key" in curve_rows.columns else "curve"
    groups = list(curve_rows.groupby(group_column, sort=False))
    reference_x = groups[0][1]["raman_shift_cm^-1"].to_numpy(dtype=float)

    result = pd.DataFrame({"Raman Shift (cm^-1)": reference_x})
    labels = _unique_labels(
        str(group["curve"].iloc[0])
        for _identity, group in groups
    )
    for label, (_identity, group) in zip(labels, groups):
        x_values = group["raman_shift_cm^-1"].to_numpy(dtype=float)
        if not np.array_equal(x_values, reference_x, equal_nan=True):
            raise ValueError("單圖所選曲線的 Raman shift 座標不一致。")
        result[label] = group[intensity_column].to_numpy(dtype=float)
    return result


def _overlay_groups(data: pd.DataFrame):
    required = {
        "sequence",
        "spectrum_id",
        "data_name",
        "curve",
        "raman_shift_displayed_cm^-1",
        "displayed_intensity",
    }
    missing = required - set(data.columns)
    if missing:
        raise KeyError(f"疊圖 Origin 輸出缺少欄位：{sorted(missing)}")
    return list(
        data.groupby(
            ["sequence", "spectrum_id", "data_name", "curve"],
            sort=False,
        )
    )


def _overlay_labels(groups) -> list[str]:
    curve_names = {str(identity[3]) for identity, _group in groups}
    labels = []
    for identity, _group in groups:
        _sequence, _spectrum_id, data_name, curve = identity
        label = str(data_name)
        if len(curve_names) > 1:
            label = f"{data_name}｜{curve}"
        labels.append(label)
    return _unique_labels(labels)


def _same_x_coordinates(groups) -> bool:
    reference = groups[0][1]["raman_shift_displayed_cm^-1"].to_numpy(dtype=float)
    for _identity, group in groups[1:]:
        values = group["raman_shift_displayed_cm^-1"].to_numpy(dtype=float)
        if not np.array_equal(values, reference, equal_nan=True):
            return False
    return True


def _build_overlay_origin_frame(data: pd.DataFrame) -> pd.DataFrame:
    groups = _overlay_groups(data)
    if not groups:
        raise ValueError("疊圖輸出沒有可供 Origin 使用的曲線資料。")
    labels = _overlay_labels(groups)

    if _same_x_coordinates(groups):
        reference_x = groups[0][1]["raman_shift_displayed_cm^-1"].to_numpy(
            dtype=float
        )
        result = pd.DataFrame({"Raman Shift (cm^-1)": reference_x})
        for label, (_identity, group) in zip(labels, groups):
            result[label] = group["displayed_intensity"].to_numpy(dtype=float)
        return result

    columns: dict[str, pd.Series] = {}
    for label, (_identity, group) in zip(labels, groups):
        columns[f"{label} X (cm^-1)"] = pd.Series(
            group["raman_shift_displayed_cm^-1"].to_numpy(dtype=float)
        )
        columns[f"{label} Y"] = pd.Series(
            group["displayed_intensity"].to_numpy(dtype=float)
        )
    return pd.DataFrame(columns)


def build_origin_export_frame(
    data: pd.DataFrame,
    output_type: str,
) -> pd.DataFrame:
    """Return an Origin-ready table using the exact values shown in the figure."""

    normalized_type = str(output_type).strip()
    if normalized_type in _SINGLE_OUTPUT_TYPES:
        return _build_single_origin_frame(data)
    if normalized_type in _OVERLAY_OUTPUT_TYPES:
        return _build_overlay_origin_frame(data)
    raise ValueError(f"此輸出類型尚未支援 Origin CSV：{output_type}")
