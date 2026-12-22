"""Core data models used across the Raman Tool.

This module contains data containers only.  Reading files, processing spectra,
plotting, and exporting are implemented in their own modules.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np
import pandas as pd


class ProcessingStatus(str, Enum):
    """Processing state of a spectrum in the current workspace."""

    RAW = "raw"
    PROCESSED = "processed"
    WARNING = "warning"
    FAILED = "failed"


@dataclass(slots=True)
class FileScanResult:
    """Basic information discovered while scanning a folder."""

    path: str
    file_name: str
    extension: str
    size_bytes: int
    status: str = "ready"
    message: str = ""

    @property
    def is_ready(self) -> bool:
        return self.status == "ready"


@dataclass(slots=True)
class SpectrumMetadata:
    """Metadata and status information for one Raman spectrum."""

    spectrum_id: str
    display_name: str
    source_path: str
    batch_name: str = ""

    exposure_s: float | None = None
    accumulations: int | None = None
    intensity_unit: str = "counts"

    point_count: int = 0
    x_min: float | None = None
    x_max: float | None = None

    processing_status: ProcessingStatus = ProcessingStatus.RAW
    warning_messages: list[str] = field(default_factory=list)

    def add_warning(self, message: str) -> None:
        """Add a warning once and update the processing status."""

        if message and message not in self.warning_messages:
            self.warning_messages.append(message)
        if self.processing_status is not ProcessingStatus.FAILED:
            self.processing_status = ProcessingStatus.WARNING

    def mark_failed(self, message: str) -> None:
        """Mark this spectrum as failed and preserve the error message."""

        if message and message not in self.warning_messages:
            self.warning_messages.append(message)
        self.processing_status = ProcessingStatus.FAILED

    def to_summary_dict(self) -> dict[str, Any]:
        """Return a lightweight dictionary suitable for UI tables."""

        return {
            "spectrum_id": self.spectrum_id,
            "display_name": self.display_name,
            "batch_name": self.batch_name,
            "point_count": self.point_count,
            "x_min": self.x_min,
            "x_max": self.x_max,
            "status": self.processing_status.value,
            "warning_count": len(self.warning_messages),
        }


@dataclass(slots=True)
class Spectrum:
    """One Raman spectrum and its optional processed result."""

    metadata: SpectrumMetadata
    x_raw: np.ndarray
    y_raw: np.ndarray

    processed_data: pd.DataFrame | None = None
    x_shift_cm: float = 0.0
    processing_history: list[str] = field(default_factory=list)
    processing_config: dict[str, Any] | None = None
    source_bytes: bytes | None = field(default=None, repr=False)
    import_options: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.x_raw = np.asarray(self.x_raw, dtype=float)
        self.y_raw = np.asarray(self.y_raw, dtype=float)

        if self.x_raw.ndim != 1 or self.y_raw.ndim != 1:
            raise ValueError("x_raw and y_raw must be one-dimensional arrays.")
        if self.x_raw.size != self.y_raw.size:
            raise ValueError("x_raw and y_raw must contain the same number of points.")

        self.metadata.point_count = int(self.x_raw.size)
        if self.x_raw.size:
            finite_x = self.x_raw[np.isfinite(self.x_raw)]
            if finite_x.size:
                self.metadata.x_min = float(np.min(finite_x))
                self.metadata.x_max = float(np.max(finite_x))

    @property
    def is_processed(self) -> bool:
        return self.processed_data is not None and not self.processed_data.empty

    def add_history(self, operation: str) -> None:
        """Append a processing operation without duplicating adjacent entries."""

        if operation and (not self.processing_history or self.processing_history[-1] != operation):
            self.processing_history.append(operation)

    def get_x(self, aligned: bool = True) -> np.ndarray:
        """Return raw or manually shifted Raman-shift values."""

        if aligned:
            return self.x_raw + float(self.x_shift_cm)
        return self.x_raw.copy()
