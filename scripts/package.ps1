$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$OutputDir = Join-Path $ProjectRoot "release"
$Version = (Get-Content -LiteralPath (Join-Path $ProjectRoot "VERSION") -Raw).Trim()
$SourceArchive = Join-Path $OutputDir "PersonAlignPS-$Version-source.zip"
$ManualArchive = Join-Path $OutputDir "PersonAlignPS-$Version-manual.zip"
$CcxPackage = Join-Path $OutputDir "PersonAlignPS-$Version.ccx"
$CcxTemporaryZip = Join-Path $OutputDir "PersonAlignPS-$Version-ccx-temp.zip"
$ChecksumsFile = Join-Path $OutputDir "SHA256SUMS.txt"
$StagingName = "PersonAlignPS-package-" + [guid]::NewGuid().ToString("N")
$Staging = Join-Path $env:TEMP $StagingName

New-Item -ItemType Directory -Path $Staging | Out-Null
New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null

$items = @(
    "plugin",
    "service",
    "scripts",
    "tests",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    ".gitignore",
    ".gitattributes",
    "VERSION"
)

try {
    foreach ($item in $items) {
        Copy-Item -LiteralPath (Join-Path $ProjectRoot $item) -Destination $Staging -Recurse
    }
    $MultiStage = Join-Path $Staging 'multiperson'
    New-Item -ItemType Directory -Path $MultiStage | Out-Null
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'multiperson\.gitignore') -Destination $MultiStage
    foreach ($pattern in @('*.py', '*.json', '*.ps1', 'README.md')) {
        Get-ChildItem -LiteralPath (Join-Path $ProjectRoot 'multiperson') -File -Filter $pattern | Copy-Item -Destination $MultiStage
    }
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'multiperson\tests') -Destination $MultiStage -Recurse
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'docs') -Destination $Staging -Recurse
    $InstallerStage = Join-Path $Staging 'installer'
    New-Item -ItemType Directory -Path $InstallerStage | Out-Null
    foreach ($pattern in @('*.py', '*.ps1', '*.iss')) {
        Get-ChildItem -LiteralPath (Join-Path $ProjectRoot 'installer') -File -Filter $pattern | Copy-Item -Destination $InstallerStage
    }
    foreach ($dir in @('assets', 'lang')) {
        Copy-Item -LiteralPath (Join-Path $ProjectRoot "installer\$dir") -Destination $InstallerStage -Recurse
    }
    Get-ChildItem -LiteralPath $ProjectRoot -File -Filter "*.cmd" |
        Copy-Item -Destination $Staging

    Get-ChildItem -LiteralPath $Staging -Recurse -Directory -Filter "__pycache__" |
        ForEach-Object {
            if (-not $_.FullName.StartsWith($Staging + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Unsafe staging cleanup' }
            Remove-Item -LiteralPath $_.FullName -Recurse -Force
        }

    if (Test-Path -LiteralPath $SourceArchive) {
        Remove-Item -LiteralPath $SourceArchive -Force
    }
    Compress-Archive -Path (Join-Path $Staging "*") -DestinationPath $SourceArchive -CompressionLevel Optimal

    if (Test-Path -LiteralPath $ManualArchive) {
        Remove-Item -LiteralPath $ManualArchive -Force
    }
    $ManualFolder = Join-Path $Staging "PersonAlignPS-$Version"
    New-Item -ItemType Directory -Path $ManualFolder | Out-Null
    Copy-Item -Path (Join-Path $ProjectRoot "plugin\*") -Destination $ManualFolder -Recurse
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "README.md") -Destination $ManualFolder
    Compress-Archive -Path $ManualFolder -DestinationPath $ManualArchive -CompressionLevel Optimal
}
finally {
    if (Test-Path -LiteralPath $Staging) {
        $Resolved = (Resolve-Path -LiteralPath $Staging).Path
        $TempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
        if (-not $Resolved.StartsWith($TempRoot, [StringComparison]::OrdinalIgnoreCase) -or (Split-Path $Resolved -Leaf) -ne $StagingName) { throw 'Unsafe staging cleanup target' }
        Remove-Item -LiteralPath $Staging -Recurse -Force
    }
}

foreach ($path in @($CcxPackage, $CcxTemporaryZip, $ChecksumsFile)) {
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Force
    }
}

$PluginRoot = Join-Path $ProjectRoot "plugin"
Compress-Archive -Path (Join-Path $PluginRoot "*") -DestinationPath $CcxTemporaryZip -CompressionLevel Optimal
Move-Item -LiteralPath $CcxTemporaryZip -Destination $CcxPackage

Add-Type -AssemblyName System.IO.Compression.FileSystem
$CcxArchive = [System.IO.Compression.ZipFile]::OpenRead($CcxPackage)
try {
    $EntryNames = @($CcxArchive.Entries | ForEach-Object {
        $_.FullName.Replace("\", "/")
    })
    if ($EntryNames -notcontains "manifest.json") {
        throw "CCX validation failed: manifest.json is not at the package root."
    }
    if ($EntryNames -notcontains "copyright.dat") {
        throw "CCX validation failed: encrypted copyright record is missing."
    }
    if ($EntryNames -contains "plugin/manifest.json") {
        throw "CCX validation failed: the plugin folder was nested in the package."
    }
}
finally {
    $CcxArchive.Dispose()
}

$SourceHash = (Get-FileHash -LiteralPath $SourceArchive -Algorithm SHA256).Hash
$ManualHash = (Get-FileHash -LiteralPath $ManualArchive -Algorithm SHA256).Hash
$CcxHash = (Get-FileHash -LiteralPath $CcxPackage -Algorithm SHA256).Hash
$ChecksumLines = @(
    "$SourceHash  $([System.IO.Path]::GetFileName($SourceArchive))",
    "$ManualHash  $([System.IO.Path]::GetFileName($ManualArchive))",
    "$CcxHash  $([System.IO.Path]::GetFileName($CcxPackage))"
)
[System.IO.File]::WriteAllLines($ChecksumsFile, $ChecksumLines, [System.Text.Encoding]::ASCII)

Write-Host "Created: $SourceArchive" -ForegroundColor Green
Write-Host "Created: $ManualArchive" -ForegroundColor Green
Write-Host "Created: $CcxPackage" -ForegroundColor Green
Write-Host "Created: $ChecksumsFile" -ForegroundColor Green
