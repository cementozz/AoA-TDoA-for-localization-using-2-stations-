# Build rspduo_ring.dll locally for Windows.
# Uses the Zig C compiler from PyPI, so no Visual Studio is required:
#   python -m pip install ziglang
#   powershell -ExecutionPolicy Bypass -File native\build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
python -m ziglang cc -O2 -shared -target x86_64-windows-gnu -o rspduo_ring.dll rspduo_ring.c
Write-Host "built rspduo_ring.dll"

# Optional: verify the ctypes struct layout against the installed SDRplay headers
$inc = "C:\Program Files\SDRplay\API\inc"
if (Test-Path $inc) {
    python -m ziglang cc -O0 -target x86_64-windows-gnu -I"$inc" -o layout_check.exe layout_check.c
    .\layout_check.exe
}
