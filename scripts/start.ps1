$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RuntimeRoot = $ProjectRoot

# MediaPipe 0.10.x cannot reliably open model resources from a path containing
# non-ASCII characters on Windows. Prefer the stable desktop runtime mirror.
if ($ProjectRoot -match "[^\x00-\x7F]") {
    $Desktop = [Environment]::GetFolderPath("Desktop")
    $DesktopRuntime = Join-Path $Desktop "DQ\PersonAlignPS"
    $CurrentVersion = (Get-Content -LiteralPath (Join-Path $ProjectRoot "VERSION") -Raw).Trim()
    $RuntimeVersionPath = Join-Path $DesktopRuntime "VERSION"
    $RuntimeVersion = if (Test-Path -LiteralPath $RuntimeVersionPath) {
        (Get-Content -LiteralPath $RuntimeVersionPath -Raw).Trim()
    }
    else {
        ""
    }
    if (
        $RuntimeVersion -eq $CurrentVersion -and
        (Test-Path -LiteralPath (Join-Path $DesktopRuntime ".venv\Scripts\python.exe")) -and
        (Test-Path -LiteralPath (Join-Path $DesktopRuntime "service\server.py"))
    ) {
        $RuntimeRoot = $DesktopRuntime
        Write-Host "Using MediaPipe runtime: $RuntimeRoot" -ForegroundColor Cyan
    }
    else {
        Write-Host ""
        Write-Host "MediaPipe cannot run reliably from a folder containing Chinese characters." -ForegroundColor Red
        Write-Host "Keep the runtime at: $DesktopRuntime" -ForegroundColor Yellow
        Write-Host "Make sure both folders use the same plugin version." -ForegroundColor Yellow
        Write-Host ""
        Read-Host "Press Enter to close"
        exit 1
    }
}

$VenvPython = Join-Path $RuntimeRoot ".venv\Scripts\python.exe"
$ServerScript = Join-Path $RuntimeRoot "service\server_unified.py"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host ""
    Write-Host "The environment is not installed. Run the setup launcher first." -ForegroundColor Yellow
    Write-Host ""
    Read-Host "Press Enter to close"
    exit 1
}

Set-Location -LiteralPath (Join-Path $RuntimeRoot "service")
& $VenvPython $ServerScript

if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "The service exited with code $LASTEXITCODE." -ForegroundColor Red
    Read-Host "Press Enter to close"
}
