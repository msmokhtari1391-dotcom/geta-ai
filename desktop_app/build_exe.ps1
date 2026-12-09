# Build Geta Native Windows App (.exe) and optional Inno Setup installer
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "1/3 Checking Geta app icon & cloud relay..." -ForegroundColor Cyan
if (-not (Test-Path "assets\geta.ico")) {
    python icon_gen.py
}
python build_relay_asset.py
if ($LASTEXITCODE -ne 0) {
    throw "build_relay_asset.py failed"
}

Write-Host "2/3 Building single-file native Geta.exe with PyInstaller..." -ForegroundColor Cyan
python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "Geta" `
    --icon "assets\geta.ico" `
    --paths ".." `
    --add-data "assets;assets" `
    --add-data "..\geta_core;geta_core" `
    --hidden-import "geta_core" `
    --hidden-import "PyQt6.sip" `
    --hidden-import "PyQt6.QtMultimedia" `
    --collect-all "PyQt6.QtMultimedia" `
    --hidden-import "numpy" `
    --hidden-import "cv2" `
    --collect-all "mediapipe" `
    --hidden-import "webview.platforms.edgechromium" `
    --collect-all "webview" `
    --collect-all "pythonnet" `
    --collect-all "clr_loader" `
    main_desktop.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

$ExePath = Join-Path $Root "dist\Geta.exe"
if (-not (Test-Path $ExePath)) {
    throw "PyInstaller build failed: $ExePath not found."
}
Write-Host "Built standalone single-file exe: $ExePath" -ForegroundColor Green

Write-Host "3/3 Building self-contained GetaSetup.exe installer..." -ForegroundColor Cyan
python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "GetaSetup" `
    --icon "assets\geta.ico" `
    --add-data "assets\geta.ico;assets" `
    --add-data "assets\geta_logo.png;assets" `
    --add-data "assets\MicrosoftEdgeWebview2Setup.exe;assets" `
    --add-data "dist\Geta.exe;payload" `
    --hidden-import "PyQt6.sip" `
    --workpath "build_setup" `
    installer_app.py

if ($LASTEXITCODE -ne 0) {
    throw "Installer build failed with exit code $LASTEXITCODE"
}
Write-Host "Self-contained Installer ready at: $Root\dist\GetaSetup.exe" -ForegroundColor Green
