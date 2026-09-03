param(
    [switch]$SkipClean
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$Icon = Join-Path $PSScriptRoot "assets\person-align.ico"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Build environment not found: $Python"
}

& $Python (Join-Path $PSScriptRoot "create_icon.py")
if ($LASTEXITCODE -ne 0) {
    throw "Could not generate the installer icon."
}

$Arguments = @(
    "--noconfirm",
    "--onedir",
    "--console",
    "--name", "PersonAlignService",
    "--icon", $Icon,
    "--paths", (Join-Path $ProjectRoot "service"),
    "--collect-all", "mediapipe",
    "--distpath", (Join-Path $PSScriptRoot "dist"),
    "--workpath", (Join-Path $PSScriptRoot "build"),
    "--specpath", $PSScriptRoot,
    (Join-Path $PSScriptRoot "service_launcher.py")
)
if (-not $SkipClean) {
    $Arguments = @("--clean") + $Arguments
}

& $Python -m PyInstaller @Arguments
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}
