"""Non-destructive normalization helpers for Raman spectrum comparison."""

from __future__ import annotations

import numpy as np


NORMALIZATION_NONE = "none"
NORMALIZATION_MAXIMUM = "maximum"
NORMALIZATION_GLOBAL_MAXIMUM = "global_maximum"
NORMALIZATION_RANGE_MAXIMUM = "range_maximum"
NORMALIZATION_RANGE_MAXIMUM_GLOBAL = "range_maximum_global"
SUPPORTED_NORMALIZATION_METHODS = {
    NORMALIZATION_NONE,
    NORMALIZATION_MAXIMUM,
    NORMALIZATION_GLOBAL_MAXIMUM,
    NORMALIZATION_RANGE_MAXIMUM,
    NORMALIZATION_RANGE_MAXIMUM_GLOBAL,
}


def normalization_uses_range(method: str) -> bool:
    return method in {
        NORMALIZATION_RANGE_MAXIMUM,
        NORMALIZATION_RANGE_MAXIMUM_GLOBAL,
    }


def normalization_uses_shared_global_compression(method: str) -> bool:
    return method in {
        NORMALIZATION_GLOBAL_MAXIMUM,
        NORMALIZATION_RANGE_MAXIMUM_GLOBAL,
    }


def _validate_arrays(
    x: np.ndarray,
    y: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    x_values = np.asarray(x, dtype=float)
    y_values = np.asarray(y, dtype=float)

    if x_values.ndim != 1 or y_values.ndim != 1:
        raise ValueError("X 與 Y 必須是一維資料。")
    if x_values.size != y_values.size:
        raise ValueError("X 與 Y 的資料長度不一致。")
    if x_values.size == 0:
        raise ValueError("光譜資料是空的。")

    return x_values, y_values


def normalization_divisor(
    x: np.ndarray,
    y: np.ndarray,
    method: str,
    x_min: float | None = None,
    x_max: float | None = None,
) -> float:
    """Return the first-stage divisor used for one normalization operation.

    Shared-global modes use a first-stage divisor of 1 unless range alignment is
    requested. Their shared second-stage compression is applied only after all
    selected curves are available in the overlay renderer/exporter.
    """

    x_values, y_values = _validate_arrays(x, y)

    if method not in SUPPORTED_NORMALIZATION_METHODS:
        raise ValueError(f"不支援的歸一化方式：{method}")

    if method in {NORMALIZATION_NONE, NORMALIZATION_GLOBAL_MAXIMUM}:
        return 1.0

    finite_mask = np.isfinite(y_values)

    if normalization_uses_range(method):
        if x_min is None or x_max is None:
            raise ValueError("指定區間歸一化需要 X 最小值與最大值。")
        if float(x_min) >= float(x_max):
            raise ValueError("歸一化區間的最小值必須小於最大值。")
        finite_mask &= x_values >= float(x_min)
        finite_mask &= x_values <= float(x_max)

    selected = y_values[finite_mask]
    if selected.size == 0:
        raise ValueError("歸一化範圍內沒有有效資料。")

    divisor = float(np.nanmax(selected))
    if not np.isfinite(divisor) or divisor <= 0:
        raise ValueError("歸一化基準必須是大於 0 的有限值。")

    return divisor


def normalize_spectrum(
    x: np.ndarray,
    y: np.ndarray,
    method: str = NORMALIZATION_NONE,
    x_min: float | None = None,
    x_max: float | None = None,
) -> tuple[np.ndarray, float]:
    """Normalize one curve and return its first-stage result and divisor."""

    x_values, y_values = _validate_arrays(x, y)
    divisor = normalization_divisor(
        x_values,
        y_values,
        method,
        x_min=x_min,
        x_max=x_max,
    )
    return y_values / divisor, divisor
