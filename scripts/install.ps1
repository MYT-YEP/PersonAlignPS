param(
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $ProjectRoot ".venv"
$Requirements = Join-Path $ProjectRoot "service\requirements.txt"

Write-Host ""
Write-Host "Person Align for Photoshop - Environment Setup" -ForegroundColor Cyan
Write-Host "Project: $ProjectRoot"
Write-Host ""

function Find-CompatiblePython {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($version in @("3.12", "3.11", "3.10")) {
            $pythonExitCode = 1
            try {
                $detectedPath = & $launcher.Source "-$version" -c "import sys; print(sys.executable)" 2>$null
                $pythonExitCode = $LASTEXITCODE
            }
            catch {
                $pythonExitCode = 1
            }
            if ($pythonExitCode -eq 0) {
                return @{
                    Command = $launcher.Source
                    Arguments = @("-$version")
                }
            }
        }
    }

    $knownPaths = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python310\python.exe"),
        "C:\Python312\python.exe",
        "C:\Python311\python.exe",
        "C:\Python310\python.exe"
    )
    foreach ($path in $knownPaths) {
        if (Test-Path -LiteralPath $path) {
            return @{
                Command = $path
                Arguments = @()
            }
        }
    }
    return $null
}

$Python = Find-CompatiblePython
if (-not $Python) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "Python 3.10-3.12 and winget were not found. Install Python 3.12 and retry."
    }

    Write-Host "Installing Python 3.12 with winget..." -ForegroundColor Yellow
    & $winget.Source install `
        --id Python.Python.3.12 `
        --exact `
        --scope user `
        --accept-package-agreements `
        --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3.12 installation failed. winget exit code: $LASTEXITCODE"
    }
    $Python = Find-CompatiblePython
    if (-not $Python) {
        throw "Python was installed but is not visible yet. Close this window and run the setup again."
    }
}

$PythonCommand = $Python.Command
$PythonArguments = $Python.Arguments
Write-Host "Python: $PythonCommand $($PythonArguments -join ' ')" -ForegroundColor Green

if (-not (Test-Path -LiteralPath $VenvDir)) {
    Write-Host "Creating the project virtual environment..."
    & $PythonCommand @PythonArguments -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create the Python virtual environment."
    }
}

$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
Write-Host "Updating Python packaging tools..."
& $VenvPython -m pip install --upgrade pip setuptools wheel
if ($LASTEXITCODE -ne 0) {
    throw "Could not update pip."
}

Write-Host "Installing MediaPipe and OpenCV. The first setup may take a few minutes..."
& $VenvPython -m pip install --requirement $Requirements
if ($LASTEXITCODE -ne 0) {
    throw "Dependency installation failed."
}

Write-Host "Validating the environment..."
& $VenvPython -c "import cv2, mediapipe, numpy; print('OpenCV', cv2.__version__); print('MediaPipe', mediapipe.__version__); print('NumPy', numpy.__version__)"
if ($LASTEXITCODE -ne 0) {
    throw "Dependency validation failed."
}

Write-Host "Preparing the MediaPipe pose model..."
& $VenvPython -c "import mediapipe as mp; pose=mp.solutions.pose.Pose(static_image_mode=True, model_complexity=2, enable_segmentation=True); pose.close(); print('Pose model ready')"
if ($LASTEXITCODE -ne 0) {
    throw "MediaPipe pose model setup failed."
}

Write-Host ""
Write-Host "Setup complete. Run the service launcher, then load the plugin in Photoshop." -ForegroundColor Green
& (Join-Path $ProjectRoot 'multiperson\install-model.ps1')
Write-Host ""
if (-not $NonInteractive) {
    Read-Host "Press Enter to close"
}
