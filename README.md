<img src="assets/RamanStudio.png" width="96" alt="RamanStudio">

# RamanStudio · v0.2.0

Developed by **Lin Shi-pei** · [繁體中文使用說明｜安裝與更新](docs/使用說明.md) · [更新紀錄](CHANGELOG.md)

Windows desktop workspace for Raman spectroscopy. Import spectra, inspect processing stages, compare traces, annotate peaks and export figures. The current validation scope is the originating laboratory's instruments and synthetic samples. Compatibility with other instruments is unverified.

[Download Windows x64](https://github.com/njj7899/RamanStudio/releases/download/v0.2.0/RamanStudio-v0.2.0-Windows-x64.zip) · [SHA-256](https://github.com/njj7899/RamanStudio/releases/download/v0.2.0/RamanStudio-v0.2.0-Windows-x64.zip.sha256)

![Two synthetic Raman spectra after baseline subtraction](docs/workspace.png)

## Try the workflow

Extract the Windows archive into a fresh folder. Open RamanStudio.exe and drag samples/S0.asc and S1.asc into the sample tree. Select a sample, configure processing, save a preset and apply it to checked samples. For intensity differences, open 製圖 → 標註 → 量測強度差 ΔY. See [繁體中文使用說明](docs/使用說明.md).

Range normalization divides each spectrum by its own interval maximum. Shared compression is a separate mode. Cropping uses raw X, while normalization uses the displayed X including horizontal shifts. The default intensity difference is the absolute difference of two selected intensities before vertical display offsets. Signed differences in either order are available. Manual positions use linear interpolation without extrapolation. Independently normalized results describe relative intensity, not detector counts.

## Updates and privacy

Choose 設定 → 立即檢查更新 or 工具 → 檢查更新 to check GitHub Releases. Startup checks are optional and off by default. Windows v0.1.1 and later ask before downloading, checking the GitHub asset SHA-256 and package manifest, replacing the portable application and restarting. Use a writable local folder. Close other copies first. The old program files remain under .RamanStudio-update-*/backup for recovery. A failed startup triggers a rollback attempt. v0.1.0 users must manually download and extract the latest ZIP once. Project archives can embed original files and metadata.

## Development on Windows

Use Python 3.11 in a clean virtual environment. Run these commands from the repository root in PowerShell.

~~~powershell
py -3.11 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-desktop.txt -r requirements-m1-build.txt
.venv/Scripts/python.exe -m pytest tests_desktop tests_m1 tests_m2 tests_m3 tests/test_normalization.py tests/test_readers.py
.venv/Scripts/python.exe raman_desktop.py
~~~

The Windows build entry point is packaging/build_desktop.ps1. Include notices, samples and the guide alongside the built executable. The executable has no fitting interface. Workspaces containing fitting artifacts are unsupported. Keep an original backup.

## License

Copyright © 2026 Lin Shi-pei. RamanStudio is licensed under the [GNU General Public License version 3 only](LICENSE) (GPL-3.0-only). Third-party components retain their own licenses. See [notices](notices/).

## Reporting issues

Do not attach research projects, private instrument headers or identifying paths to public issues.
