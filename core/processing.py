"""Numerical Raman spectrum processing functions."""

from __future__ import annotations

import numpy as np
import pandas as pd
from pybaselines import Baseline
from scipy.ndimage import percentile_filter
from scipy.signal import find_peaks, savgol_filter

from .models import ProcessingStatus, Spectrum
from .raman_config import PeakConfig, ProcessingConfig, RamanConfig


def median_spacing(x: np.ndarray) -> float:
    values = np.asarray(x, dtype=float)
    differences = np.diff(values)
    if differences.size == 0:
        return 1.0
    return float(np.median(np.abs(differences)))


def crop_spectrum(
    x: np.ndarray,
    y: np.ndarray,
    x_min: float | None,
    x_max: float | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Crop a spectrum without modifying the original arrays."""

    x_values = np.asarray(x, dtype=float)
    y_values = np.asarray(y, dtype=float)
    mask = np.ones(x_values.shape, dtype=bool)

    if x_min is not None:
        mask &= x_values >= float(x_min)
    if x_max is not None:
        mask &= x_values <= float(x_max)

    if not np.any(mask):
        raise ValueError("指定的 Raman shift 範圍內沒有資料。")

    return x_values[mask], y_values[mask]


def normalize_by_acquisition_time(
    y: np.ndarray,
    exposure_s: float,
    accumulations: int,
) -> np.ndarray:
    """Convert raw counts to counts per second."""

    if exposure_s <= 0:
        raise ValueError("曝光時間必須大於 0 秒。")
    if accumulations < 1:
        raise ValueError("累積次數必須至少為 1。")

    total_time_s = float(exposure_s) * int(accumulations)
    return np.asarray(y, dtype=float) / total_time_s


def smooth_spectrum(
    y: np.ndarray,
    window_ratio: float,
) -> np.ndarray:
    """Apply the moving-average smoothing used by the original tool."""

    values = np.asarray(y, dtype=float)
    if values.size < 3:
        return values.copy()

    window = max(3, int(values.size * float(window_ratio)))
    window = min(window, values.size)

    smoothed = pd.Series(values).rolling(
        window=window,
        center=True,
        min_periods=1,
    ).mean()
    return smoothed.to_numpy(dtype=float)


def _smallest_valid_savgol_window(polynomial_order: int) -> int:
    value = max(3, int(polynomial_order) + 1)
    if value % 2 == 0:
        value += 1
    return value


def resolve_savgol_window(
    point_count: int,
    config: ProcessingConfig,
) -> int:
    """Return the effective odd S-G window for one spectrum."""

    count = int(point_count)
    if count < 3:
        raise ValueError("Savitzky–Golay 平滑至少需要 3 個資料點。")

    if config.smoothing_window_mode == "ratio":
        requested = max(1, int(count * float(config.smoothing_window_ratio)))
    elif config.smoothing_window_mode == "points":
        requested = int(config.smoothing_window_points)
        if requested > count:
            raise ValueError(
                f"S-G 視窗 {requested} 點超過目前資料長度 {count} 點。"
            )
    else:
        raise ValueError(
            f"不支援的平滑視窗設定方式：{config.smoothing_window_mode}"
        )

    minimum = _smallest_valid_savgol_window(config.savgol_polynomial_order)
    window = max(requested, minimum)
    if window % 2 == 0:
        window += 1

    largest_odd = count if count % 2 == 1 else count - 1
    if config.smoothing_window_mode == "ratio" and window > largest_odd:
        window = largest_odd

    if window < minimum or window > count:
        raise ValueError(
            "目前資料長度無法形成大於多項式階數的有效奇數 S-G 視窗。"
        )
    return int(window)


def resolve_percentile_window(
    point_count: int,
    config: ProcessingConfig,
) -> int:
    """Validate and return the percentile-filter window."""

    count = int(point_count)
    window = int(config.percentile_window_points)
    if window > count:
        raise ValueError(
            f"Percentile 視窗 {window} 點超過目前資料長度 {count} 點。"
        )
    if window < 3 or window % 2 == 0:
        raise ValueError("Percentile 視窗必須是至少 3 點的奇數。")
    return window


def smoothing_effective_settings(
    point_count: int,
    config: ProcessingConfig,
) -> dict[str, int | float | str | None]:
    """Return effective smoothing parameters for display and traceability."""

    method = "simple" if config.smoothing_method == "moving_average" else config.smoothing_method
    result: dict[str, int | float | str | None] = {
        "method": method,
        "savgol_window_points": None,
        "percentile_window_points": None,
        "percentile_value": None,
    }
    if not config.smoothing_enabled:
        result["method"] = "none"
        return result
    if method in {"savgol", "percentile_savgol"}:
        result["savgol_window_points"] = resolve_savgol_window(
            point_count,
            config,
        )
    if method == "percentile_savgol":
        result["percentile_window_points"] = resolve_percentile_window(
            point_count,
            config,
        )
        result["percentile_value"] = float(config.percentile_value)
    return result


def apply_smoothing_pipeline(
    y: np.ndarray,
    config: ProcessingConfig,
) -> tuple[np.ndarray, np.ndarray, dict[str, int | float | str | None]]:
    """Return ``(despiked, smoothed, effective_settings)`` for one spectrum."""

    values = np.asarray(y, dtype=float)
    effective = smoothing_effective_settings(values.size, config)
    if not config.smoothing_enabled:
        return values.copy(), values.copy(), effective

    method = str(effective["method"])
    if method == "simple":
        despiked = values.copy()
        smoothed = smooth_spectrum(values, config.smoothing_window_ratio)
        return despiked, smoothed, effective

    if method == "savgol":
        despiked = values.copy()
    elif method == "percentile_savgol":
        percentile_window = int(effective["percentile_window_points"])
        despiked = percentile_filter(
            values,
            percentile=float(config.percentile_value),
            size=percentile_window,
            mode="nearest",
        ).astype(float)
    else:
        raise ValueError(f"不支援的平滑方法：{config.smoothing_method}")

    savgol_window = int(effective["savgol_window_points"])
    smoothed = savgol_filter(
        despiked,
        window_length=savgol_window,
        polyorder=int(config.savgol_polynomial_order),
        mode="interp",
    ).astype(float)
    return despiked, smoothed, effective


def calculate_baseline(
    x: np.ndarray,
    y: np.ndarray,
    config: ProcessingConfig,
) -> np.ndarray:
    """Calculate one selected baseline using pybaselines.

    AsLS and AirPLS deliberately share the same output column. Only the method
    selected for the current preview or batch run is executed.
    """

    values = np.asarray(y, dtype=float)
    if not config.baseline_enabled or config.baseline_method == "none":
        return np.zeros_like(values)

    fitter = Baseline(np.asarray(x, dtype=float))
    common_parameters = {
        "lam": float(config.baseline_lambda),
        "diff_order": int(config.baseline_diff_order),
        "max_iter": int(config.baseline_max_iter),
        "tol": float(config.baseline_tol),
    }

    if config.baseline_method == "asls":
        baseline, _ = fitter.asls(
            values,
            p=float(config.baseline_p),
            **common_parameters,
        )
    elif config.baseline_method == "airpls":
        baseline, _ = fitter.airpls(
            values,
            **common_parameters,
        )
    else:
        raise ValueError(f"不支援的基線方法：{config.baseline_method}")

    baseline_values = np.asarray(baseline, dtype=float)
    if not np.all(np.isfinite(baseline_values)):
        raise ValueError(
            f"{config.baseline_method.upper()} 產生了非有限基線值，"
            "請調整 lambda 或資料範圍。"
        )
    return baseline_values


def detect_peaks(
    x: np.ndarray,
    y: np.ndarray,
    config: PeakConfig,
) -> pd.DataFrame:
    """Detect and rank peaks after baseline correction."""

    columns = [
        "raman_shift_cm^-1",
        "intensity_counts_per_s",
        "prominence",
    ]
    if not config.enabled:
        return pd.DataFrame(columns=columns)

    x_values = np.asarray(x, dtype=float)
    y_values = np.asarray(y, dtype=float)
    if y_values.size == 0:
        return pd.DataFrame(columns=columns)

    y_max = float(np.nanmax(y_values))
    if not np.isfinite(y_max) or y_max <= 0:
        return pd.DataFrame(columns=columns)

    prominence = max(1e-12, float(config.prominence_fraction) * y_max)
    height = max(1e-12, float(config.height_fraction) * y_max)
    spacing = max(median_spacing(x_values), 1e-12)
    minimum_distance_points = max(
        1,
        int(float(config.minimum_distance_cm) / spacing),
    )

    peak_indices, properties = find_peaks(
        y_values,
        height=height,
        prominence=prominence,
        distance=minimum_distance_points,
    )

    if peak_indices.size > config.max_label_peaks:
        selected = np.argsort(properties["prominences"])[
            -config.max_label_peaks :
        ]
        peak_indices = peak_indices[selected]
        peak_prominences = properties["prominences"][selected]
    else:
        peak_prominences = properties.get(
            "prominences",
            np.zeros(peak_indices.size, dtype=float),
        )

    result = pd.DataFrame(
        {
            "raman_shift_cm^-1": np.round(x_values[peak_indices], 4),
            "intensity_counts_per_s": y_values[peak_indices],
            "prominence": peak_prominences,
        }
    )
    return result.sort_values("raman_shift_cm^-1").reset_index(drop=True)


def process_spectrum(
    spectrum: Spectrum,
    config: RamanConfig,
) -> Spectrum:
    """Run the shared preprocessing pipeline on one spectrum."""

    config.validate_or_raise()

    x_aligned = spectrum.get_x(aligned=True)
    x, counts = crop_spectrum(
        x_aligned,
        spectrum.y_raw,
        config.processing.x_min,
        config.processing.x_max,
    )

    exposure_s = spectrum.metadata.exposure_s
    accumulations = spectrum.metadata.accumulations
    if exposure_s is None or accumulations is None:
        raise ValueError("光譜缺少曝光時間或累積次數。")

    if config.processing.normalize_by_time:
        counts_per_s = normalize_by_acquisition_time(
            counts,
            exposure_s,
            accumulations,
        )
    else:
        counts_per_s = counts.copy()

    despiked, smoothed, effective = apply_smoothing_pipeline(
        counts_per_s,
        config.processing,
    )

    background = calculate_baseline(
        x,
        smoothed,
        config.processing,
    )

    corrected = smoothed - background
    if config.processing.clip_negative_corrected:
        corrected = np.clip(corrected, 0.0, None)

    spectrum.processed_data = pd.DataFrame(
        {
            "raman_shift_raw": x - float(spectrum.x_shift_cm),
            "raman_shift_aligned": x,
            "counts": counts,
            "counts_per_s": counts_per_s,
            "despiked": despiked,
            "smoothed": smoothed,
            "background": background,
            "corrected": corrected,
        }
    )

    operations = []
    if config.processing.x_min is not None or config.processing.x_max is not None:
        operations.append("crop")
    if config.processing.normalize_by_time:
        operations.append("time_normalization")
    if config.processing.smoothing_enabled:
        method = str(effective["method"])
        if method == "simple":
            operations.append("simple_smoothing")
        elif method == "savgol":
            operations.append("savgol_smoothing")
        elif method == "percentile_savgol":
            operations.extend(["percentile_despike", "savgol_smoothing"])
    if config.processing.baseline_enabled and config.processing.baseline_method != "none":
        operations.append(f"{config.processing.baseline_method}_baseline")
    if config.processing.clip_negative_corrected:
        operations.append("clip_negative_corrected")

    processing_config = config.to_dict()
    processing_config["processing"]["smoothing_effective_points"] = (
        effective.get("savgol_window_points")
    )
    processing_config["processing"]["percentile_effective_points"] = (
        effective.get("percentile_window_points")
    )
    spectrum.processing_history = operations
    spectrum.processing_config = processing_config
    spectrum.metadata.processing_status = (
        ProcessingStatus.WARNING
        if spectrum.metadata.warning_messages
        else ProcessingStatus.PROCESSED
    )
    return spectrum
