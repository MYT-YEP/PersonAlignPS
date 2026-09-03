$ErrorActionPreference = 'Stop'
$Directory = Join-Path $PSScriptRoot 'models'
$Model = Join-Path $Directory 'pose_landmarker_full.task'
$Expected = '5134A3AAD27A58B93DA0088D431F366DA362B44E3CCFBE3462B3827A839011B1'
New-Item -ItemType Directory -Path $Directory -Force | Out-Null
if (-not (Test-Path -LiteralPath $Model)) {
    $Download = "$Model.download"
    Invoke-WebRequest -Uri 'https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_full/float16/1/pose_landmarker_full.task' -OutFile $Download
    if ((Get-FileHash -LiteralPath $Download -Algorithm SHA256).Hash -ne $Expected) {
        throw 'Model checksum mismatch. The incomplete file was not installed.'
    }
    Move-Item -LiteralPath $Download -Destination $Model
}
if ((Get-FileHash -LiteralPath $Model -Algorithm SHA256).Hash -ne $Expected) {
    throw 'Model checksum mismatch. Restore the official version 1 model.'
}
Get-FileHash -LiteralPath $Model -Algorithm SHA256
