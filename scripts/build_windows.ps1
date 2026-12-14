# Build "FL Multiplayer.exe" on your own Windows PC (PowerShell):
#   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
#   $env:FLM_SERVER="wss://example.com"; powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
# Needs Python 3.10+ from python.org (tick "Add python.exe to PATH").
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m venv .build-venv
& .\.build-venv\Scripts\Activate.ps1
pip install --quiet --upgrade pip
pip install --quiet pyinstaller websockets mido python-rtmidi certifi
if ($env:FLM_SERVER) { Set-Content -Path bridge\default_server.txt -Value $env:FLM_SERVER }
Write-Host "Server built in: $(Get-Content bridge\default_server.txt -ErrorAction SilentlyContinue)"
pyinstaller --noconfirm --windowed --name "FL Multiplayer" `
  --add-data "fl_scripts:fl_scripts" `
  --add-data "docs/first-time-setup.md:docs" `
  --add-data "bridge/default_server.txt:." `
  --hidden-import mido.backends.rtmidi --collect-submodules websockets --collect-all certifi `
  --paths bridge bridge/flm_app.py
Write-Host ""
Write-Host "Done: dist\FL Multiplayer\FL Multiplayer.exe"
