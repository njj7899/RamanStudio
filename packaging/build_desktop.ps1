$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$py = if ($env:RAMAN_BUILD_PYTHON) { (Resolve-Path $env:RAMAN_BUILD_PYTHON).Path } else { (Resolve-Path '.venv/Scripts/python.exe').Path }
$stage = Join-Path 'build/desktop' (Get-Date -Format 'yyyyMMdd-HHmmss-fff')
New-Item -ItemType Directory -Path $stage | Out-Null
$icon = (Resolve-Path 'assets/RamanStudio.ico').Path
$licenseFile = (Resolve-Path 'LICENSE').Path
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$helper = Join-Path (Resolve-Path $stage).Path 'Updater.exe'
& $compiler /nologo /target:winexe /platform:x64 /reference:System.Windows.Forms.dll ("/out:" + $helper) (Join-Path $PSScriptRoot "Updater.cs")
if ($LASTEXITCODE) { throw "Updater compile failed" }
& $py -m PyInstaller --add-binary ($helper + ":.") --onedir --windowed --name RamanStudio --icon $icon --add-data ($icon + ":assets") --add-data ($licenseFile + ":.") --hidden-import matplotlib.backends.backend_svg --hidden-import matplotlib.backends.backend_pdf --hidden-import PIL.TiffImagePlugin --noupx --specpath $stage --workpath "$stage/work" --distpath "$stage/dist" --hidden-import openpyxl --hidden-import matplotlib.backends.backend_agg --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQml raman_desktop.py
if ($LASTEXITCODE) { throw "PyInstaller exit $LASTEXITCODE" }
Write-Output "$stage/dist/RamanStudio"


