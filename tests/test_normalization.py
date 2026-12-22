import numpy as np
import pytest

from core.normalization import (
    NORMALIZATION_MAXIMUM,
    NORMALIZATION_NONE,
    NORMALIZATION_RANGE_MAXIMUM,
    NORMALIZATION_RANGE_MAXIMUM_GLOBAL,
    normalize_spectrum,
)


def test_no_normalization_returns_copy_and_divisor_one() -> None:
    x = np.array([100.0, 200.0, 300.0])
    y = np.array([1.0, 2.0, 4.0])

    normalized, divisor = normalize_spectrum(
        x,
        y,
        method=NORMALIZATION_NONE,
    )

    assert np.allclose(normalized, y)
    assert divisor == 1.0


def test_maximum_normalization() -> None:
    x = np.array([100.0, 200.0, 300.0])
    y = np.array([1.0, 2.0, 4.0])

    normalized, divisor = normalize_spectrum(
        x,
        y,
        method=NORMALIZATION_MAXIMUM,
    )

    assert divisor == 4.0
    assert np.allclose(normalized, [0.25, 0.5, 1.0])


def test_range_maximum_normalization() -> None:
    x = np.array([100.0, 200.0, 300.0, 400.0])
    y = np.array([2.0, 5.0, 10.0, 20.0])

    normalized, divisor = normalize_spectrum(
        x,
        y,
        method=NORMALIZATION_RANGE_MAXIMUM,
        x_min=100.0,
        x_max=300.0,
    )

    assert divisor == 10.0
    assert np.allclose(normalized, [0.2, 0.5, 1.0, 2.0])


def test_range_global_mode_keeps_same_first_stage_result() -> None:
    x = np.array([100.0, 200.0, 300.0, 400.0])
    y = np.array([2.0, 5.0, 10.0, 20.0])

    normalized, divisor = normalize_spectrum(
        x,
        y,
        method=NORMALIZATION_RANGE_MAXIMUM_GLOBAL,
        x_min=100.0,
        x_max=300.0,
    )

    assert divisor == 10.0
    assert np.allclose(normalized, [0.2, 0.5, 1.0, 2.0])


def test_range_without_data_raises_readable_error() -> None:
    with pytest.raises(ValueError, match="沒有有效資料"):
        normalize_spectrum(
            np.array([100.0, 200.0]),
            np.array([1.0, 2.0]),
            method=NORMALIZATION_RANGE_MAXIMUM,
            x_min=300.0,
            x_max=400.0,
        )


def test_zero_maximum_is_rejected() -> None:
    with pytest.raises(ValueError, match="大於 0"):
        normalize_spectrum(
            np.array([100.0, 200.0]),
            np.array([0.0, 0.0]),
            method=NORMALIZATION_MAXIMUM,
        )
