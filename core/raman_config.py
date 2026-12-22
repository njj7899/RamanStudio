"""Configuration models for Raman data processing."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class ReaderConfig:
    """Defaults used when acquisition metadata cannot be read from a file."""

    default_exposure_s: float = 2.0
    default_accumulations: int = 20
    allowed_extensions: tuple[str, ...] = (".txt", ".asc", ".csv", ".xlsx")

    def __post_init__(self) -> None:
        self.allowed_extensions = tuple(
            extension.lower() if extension.startswith(".") else f".{extension.lower()}"
            for extension in self.allowed_extensions
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.default_exposure_s <= 0:
            errors.append("default_exposure_s must be greater than 0.")
        if self.default_accumulations < 1:
            errors.append("default_accumulations must be at least 1.")
        if not self.allowed_extensions:
            errors.append("allowed_extensions cannot be empty.")
        return errors


@dataclass(slots=True)
class ProcessingConfig:
    """Numerical preprocessing settings.

    ``moving_average`` remains a supported legacy alias for ``simple`` so old
    workspaces reproduce the same result. New configurations should use
    ``simple``, ``savgol``, or ``percentile_savgol``.
    """

    x_min: float | None = None
    x_max: float | None = None

    normalize_by_time: bool = True

    smoothing_enabled: bool = True
    smoothing_method: str = "simple"
    smoothing_window_mode: str = "ratio"
    smoothing_window_ratio: float = 0.01
    smoothing_window_points: int = 11
    savgol_polynomial_order: int = 2
    percentile_window_points: int = 5
    percentile_value: float = 50.0
    smoothing_effective_points: int | None = None
    percentile_effective_points: int | None = None

    baseline_enabled: bool = True
    baseline_method: str = "asls"
    baseline_lambda: float = 1e7
    baseline_p: float = 1e-3
    baseline_diff_order: int = 2
    baseline_max_iter: int = 50
    baseline_tol: float = 1e-3

    clip_negative_corrected: bool = True

    def validate(self) -> list[str]:
        errors: list[str] = []

        if self.x_min is not None and self.x_max is not None and self.x_min >= self.x_max:
            errors.append("x_min must be smaller than x_max.")

        supported_methods = {
            "moving_average",
            "simple",
            "savgol",
            "percentile_savgol",
        }
        if self.smoothing_method not in supported_methods:
            errors.append(f"Unsupported smoothing method: {self.smoothing_method}")

        method = "simple" if self.smoothing_method == "moving_average" else self.smoothing_method
        if method == "simple":
            if not 0 < self.smoothing_window_ratio <= 1:
                errors.append("smoothing_window_ratio must be between 0 and 1.")
        elif method in {"savgol", "percentile_savgol"}:
            if self.smoothing_window_mode not in {"ratio", "points"}:
                errors.append(
                    f"Unsupported smoothing window mode: {self.smoothing_window_mode}"
                )
            if self.smoothing_window_mode == "ratio":
                if not 0 < self.smoothing_window_ratio <= 1:
                    errors.append("smoothing_window_ratio must be between 0 and 1.")
            elif self.smoothing_window_mode == "points":
                if self.smoothing_window_points < 3:
                    errors.append("smoothing_window_points must be at least 3.")
                if self.smoothing_window_points % 2 == 0:
                    errors.append("smoothing_window_points must be odd.")
                if self.smoothing_window_points <= self.savgol_polynomial_order:
                    errors.append(
                        "smoothing_window_points must be greater than savgol_polynomial_order."
                    )
            if self.savgol_polynomial_order < 0:
                errors.append("savgol_polynomial_order cannot be negative.")

        if method == "percentile_savgol":
            if self.percentile_window_points < 3:
                errors.append("percentile_window_points must be at least 3.")
            if self.percentile_window_points % 2 == 0:
                errors.append("percentile_window_points must be odd.")
            if not 0 <= self.percentile_value <= 100:
                errors.append("percentile_value must be between 0 and 100.")

        if (
            self.smoothing_effective_points is not None
            and self.smoothing_effective_points < 3
        ):
            errors.append("smoothing_effective_points must be at least 3 when set.")
        if (
            self.percentile_effective_points is not None
            and self.percentile_effective_points < 3
        ):
            errors.append("percentile_effective_points must be at least 3 when set.")

        if self.baseline_method not in {"none", "asls", "airpls"}:
            errors.append(f"Unsupported baseline method: {self.baseline_method}")
        if self.baseline_lambda <= 0:
            errors.append("baseline_lambda must be greater than 0.")
        if not 0 < self.baseline_p < 1:
            errors.append("baseline_p must be between 0 and 1.")
        if self.baseline_diff_order < 1:
            errors.append("baseline_diff_order must be at least 1.")
        if self.baseline_max_iter < 1:
            errors.append("baseline_max_iter must be at least 1.")
        if self.baseline_tol <= 0:
            errors.append("baseline_tol must be greater than 0.")

        return errors


@dataclass(slots=True)
class PeakConfig:
    """Peak-detection settings used after baseline correction."""

    enabled: bool = True
    max_label_peaks: int = 8
    prominence_fraction: float = 5e-4
    height_fraction: float = 1e-2
    minimum_distance_cm: float = 20.0

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.max_label_peaks < 1:
            errors.append("max_label_peaks must be at least 1.")
        if self.prominence_fraction < 0:
            errors.append("prominence_fraction cannot be negative.")
        if self.height_fraction < 0:
            errors.append("height_fraction cannot be negative.")
        if self.minimum_distance_cm <= 0:
            errors.append("minimum_distance_cm must be greater than 0.")
        return errors


@dataclass(slots=True)
class PlotConfig:
    """Display and export settings for plots."""

    laser_wavelength_nm: float = 633.0
    x_min: float | None = None
    x_max: float | None = None
    line_width: float = 1.2
    show_legend: bool = True
    show_grid: bool = True
    save_figure: bool = True
    dpi: int = 180
    zoom_ranges: list[tuple[float, float]] = field(
        default_factory=lambda: [(100.0, 400.0), (500.0, 1000.0)]
    )

    def __post_init__(self) -> None:
        self.zoom_ranges = [
            (float(start), float(end))
            for start, end in self.zoom_ranges
        ]

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.laser_wavelength_nm <= 0:
            errors.append("laser_wavelength_nm must be greater than 0.")
        if self.x_min is not None and self.x_max is not None and self.x_min >= self.x_max:
            errors.append("plot x_min must be smaller than plot x_max.")
        if self.line_width <= 0:
            errors.append("line_width must be greater than 0.")
        if self.dpi < 72:
            errors.append("dpi must be at least 72.")

        for index, value in enumerate(self.zoom_ranges):
            if len(value) != 2 or float(value[0]) >= float(value[1]):
                errors.append(f"zoom_ranges[{index}] must be an increasing pair.")
        return errors


@dataclass(slots=True)
class RamanConfig:
    """Top-level configuration shared by single-file and batch processing."""

    reader: ReaderConfig = field(default_factory=ReaderConfig)
    processing: ProcessingConfig = field(default_factory=ProcessingConfig)
    peaks: PeakConfig = field(default_factory=PeakConfig)
    plot: PlotConfig = field(default_factory=PlotConfig)

    def validate(self) -> list[str]:
        """Return all configuration errors without stopping at the first one."""

        errors: list[str] = []
        errors.extend(f"reader: {message}" for message in self.reader.validate())
        errors.extend(f"processing: {message}" for message in self.processing.validate())
        errors.extend(f"peaks: {message}" for message in self.peaks.validate())
        errors.extend(f"plot: {message}" for message in self.plot.validate())
        return errors

    def validate_or_raise(self) -> None:
        errors = self.validate()
        if errors:
            raise ValueError("Invalid Raman configuration:\n- " + "\n- ".join(errors))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RamanConfig":
        """Create a configuration from a nested dictionary."""

        config = cls(
            reader=ReaderConfig(**data.get("reader", {})),
            processing=ProcessingConfig(**data.get("processing", {})),
            peaks=PeakConfig(**data.get("peaks", {})),
            plot=PlotConfig(**data.get("plot", {})),
        )
        config.validate_or_raise()
        return config

    def to_json(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as file:
            json.dump(self.to_dict(), file, ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, path: str | Path) -> "RamanConfig":
        with Path(path).open("r", encoding="utf-8") as file:
            data = json.load(file)
        return cls.from_dict(data)
