from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core.raman_config import ReaderConfig
from core.readers import (
    SpectrumReadError,
    load_spectrum,
    parse_header_params,
    scan_folder,
)


def test_parse_header_params() -> None:
    text = (
        "Exposure Time (secs): 2.5\n"
        "Number of Accumulations: 10\n"
    )

    assert parse_header_params(text) == (2.5, 10)


def test_load_text_spectrum_sorts_x_axis(tmp_path: Path) -> None:
    path = tmp_path / "sample.txt"
    path.write_text(
        "Exposure Time (secs): 2\n"
        "Number of Accumulations: 3\n"
        "300 30\n"
        "100 10\n"
        "200 20\n",
        encoding="utf-8",
    )

    spectrum = load_spectrum(path)

    assert np.allclose(spectrum.x_raw, [100.0, 200.0, 300.0])
    assert np.allclose(spectrum.y_raw, [10.0, 20.0, 30.0])
    assert spectrum.metadata.exposure_s == 2.0
    assert spectrum.metadata.accumulations == 3
    assert any("排序" in message for message in spectrum.metadata.warning_messages)


def test_missing_metadata_uses_reader_defaults(tmp_path: Path) -> None:
    path = tmp_path / "sample.csv"
    path.write_text(
        "Raman,Intensity\n100,1\n200,2\n",
        encoding="utf-8",
    )

    spectrum = load_spectrum(
        path,
        ReaderConfig(default_exposure_s=5.0, default_accumulations=4),
    )

    assert spectrum.metadata.exposure_s == 5.0
    assert spectrum.metadata.accumulations == 4
    assert len(spectrum.metadata.warning_messages) == 2


def test_duplicate_x_values_are_averaged(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.asc"
    path.write_text(
        "100 1\n100 3\n200 4\n",
        encoding="utf-8",
    )

    spectrum = load_spectrum(path)

    assert np.allclose(spectrum.x_raw, [100.0, 200.0])
    assert np.allclose(spectrum.y_raw, [2.0, 4.0])
    assert any("重複" in message for message in spectrum.metadata.warning_messages)


def test_load_excel_spectrum(tmp_path: Path) -> None:
    path = tmp_path / "sample.xlsx"
    pd.DataFrame(
        [
            ["Raman", "Intensity"],
            [100.0, 1.0],
            [200.0, 2.0],
        ]
    ).to_excel(path, index=False, header=False)

    spectrum = load_spectrum(path)

    assert np.allclose(spectrum.x_raw, [100.0, 200.0])
    assert np.allclose(spectrum.y_raw, [1.0, 2.0])


def test_scan_folder_can_include_subfolders(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("100 1\n200 2\n", encoding="utf-8")
    (tmp_path / "ignored.doc").write_text("ignored", encoding="utf-8")

    subfolder = tmp_path / "subfolder"
    subfolder.mkdir()
    (subfolder / "b.csv").write_text("100,1\n200,2\n", encoding="utf-8")

    shallow = scan_folder(tmp_path, include_subfolders=False)
    recursive = scan_folder(tmp_path, include_subfolders=True)

    assert [result.file_name for result in shallow] == ["a.txt"]
    assert {result.file_name for result in recursive} == {"a.txt", "b.csv"}


def test_invalid_text_file_raises_readable_error(tmp_path: Path) -> None:
    path = tmp_path / "invalid.txt"
    path.write_text("this file contains no spectrum", encoding="utf-8")

    with pytest.raises(SpectrumReadError, match="兩欄數值"):
        load_spectrum(path)
