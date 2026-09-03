$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host "The environment is not installed. Run the setup launcher first." -ForegroundColor Yellow
    exit 1
}

Set-Location -LiteralPath $ProjectRoot
& $VenvPython -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $VenvPython -m unittest discover -s multiperson/tests -v
exit $LASTEXITCODE
