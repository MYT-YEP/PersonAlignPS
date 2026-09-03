param([string]$Python)
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$InnoCompiler = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"

if (-not (Test-Path -LiteralPath $InnoCompiler)) {
    throw "Inno Setup compiler not found: $InnoCompiler"
}

& (Join-Path $PSScriptRoot "build_service.ps1") -Python $Python
if ($LASTEXITCODE -ne 0) {
    throw "Service build failed."
}

& (Join-Path $ProjectRoot 'scripts\package.ps1')
& $InnoCompiler /Qp (Join-Path $PSScriptRoot "PersonAlignPS.iss")
if ($LASTEXITCODE -ne 0) {
    throw "Installer build failed."
}

$Installer = Join-Path $PSScriptRoot "output\PersonAlignPS-2.0.0-Setup.exe"
if (-not (Test-Path -LiteralPath $Installer)) {
    throw "Installer output was not created."
}

$Hash = Get-FileHash -LiteralPath $Installer -Algorithm SHA256
Write-Host ""
Write-Host "Installer ready: $Installer" -ForegroundColor Green
Write-Host "SHA256: $($Hash.Hash)" -ForegroundColor Green
