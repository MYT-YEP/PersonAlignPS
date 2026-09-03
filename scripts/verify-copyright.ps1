$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RecordPath = Join-Path $ProjectRoot "plugin\copyright.dat"
$KeyPath = Join-Path $ProjectRoot "copyright-private.key"
$VersionPath = Join-Path $ProjectRoot "VERSION"

if (-not (Test-Path -LiteralPath $KeyPath)) {
    throw "Private copyright key is missing. Verification is only available in the owner source directory."
}

$record = Get-Content -LiteralPath $RecordPath -Raw | ConvertFrom-Json
$keyLines = Get-Content -LiteralPath $KeyPath
if ($keyLines.Count -lt 2 -or $keyLines[0] -ne "DQ-COPYRIGHT-PRIVATE-KEY-1") {
    throw "Invalid copyright private key format."
}

$keys = [Convert]::FromBase64String($keyLines[1])
if ($keys.Length -ne 64) {
    throw "Invalid copyright private key length."
}

$iv = [Convert]::FromBase64String($record.iv)
$ciphertext = [Convert]::FromBase64String($record.ciphertext)
$signedData = New-Object byte[] ($iv.Length + $ciphertext.Length)
[Array]::Copy($iv, 0, $signedData, 0, $iv.Length)
[Array]::Copy($ciphertext, 0, $signedData, $iv.Length, $ciphertext.Length)

$hmac = [Security.Cryptography.HMACSHA256]::new($keys[32..63])
try {
    $expectedHmac = $hmac.ComputeHash($signedData)
}
finally {
    $hmac.Dispose()
}
$storedHmac = [Convert]::FromBase64String($record.hmac)
$difference = $expectedHmac.Length -bxor $storedHmac.Length
$compareLength = [Math]::Min($expectedHmac.Length, $storedHmac.Length)
for ($index = 0; $index -lt $compareLength; $index++) {
    $difference = $difference -bor ($expectedHmac[$index] -bxor $storedHmac[$index])
}
if ($difference -ne 0) {
    throw "Copyright record integrity verification failed."
}

$aes = [Security.Cryptography.Aes]::Create()
try {
    $aes.Mode = [Security.Cryptography.CipherMode]::CBC
    $aes.Padding = [Security.Cryptography.PaddingMode]::PKCS7
    $aes.Key = $keys[0..31]
    $aes.IV = $iv
    $decryptor = $aes.CreateDecryptor()
    try {
        $plaintextBytes = $decryptor.TransformFinalBlock(
            $ciphertext,
            0,
            $ciphertext.Length
        )
    }
    finally {
        $decryptor.Dispose()
    }
}
finally {
    $aes.Dispose()
}

$copyright = [Text.Encoding]::UTF8.GetString($plaintextBytes) | ConvertFrom-Json
$version = (Get-Content -LiteralPath $VersionPath -Raw).Trim()
$expectedOwner = [Text.Encoding]::UTF8.GetString(
    [Convert]::FromBase64String("6bqm6Iq957OW55qE576f5Z+6")
)
if (
    $copyright.owner -ne $expectedOwner -or
    $copyright.creator -ne $expectedOwner -or
    $copyright.version -ne $version
) {
    throw "Copyright owner or version does not match the project metadata."
}

Write-Host "Copyright record verified." -ForegroundColor Green
$copyright | ConvertTo-Json
