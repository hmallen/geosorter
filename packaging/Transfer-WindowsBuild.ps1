#requires -Version 7.4
# The public repository may expose any uploaded file. Only ciphertext leaves the runner.
[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('Seal','Open','QA','Signed')][string]$Mode)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($env:GITHUB_REPOSITORY -cne 'hmallen/geosorter' -or
    $env:GITHUB_EVENT_NAME -cne 'workflow_dispatch' -or
    $env:GITHUB_REF -cne 'refs/heads/main' -or $env:GITHUB_REF_PROTECTED -cne 'true') {
    throw 'Transfers require a manual run on protected main.'
}
if (($Mode -in 'Seal','Open') -and ($env:WINDOWS_HANDOFF_KEY -notmatch '^[a-fA-F0-9]{64}$' -or
    !$env:GITHUB_RUN_ID -or !$env:GITHUB_SHA)) { throw 'Missing handoff settings.' }
$root = Split-Path $PSScriptRoot -Parent
$zip = Join-Path $env:RUNNER_TEMP "candidate-$Mode.zip"
$handoff = Join-Path $env:RUNNER_TEMP 'unsigned.aes'
if ($Mode -eq 'QA') {
    $kits = @(Get-ChildItem -LiteralPath "$root/output/desktop-qa" -Filter '*.zip' -File)
    if ($kits.Count -ne 1) { throw 'Expected a single QA kit.' }
    $zip = $kits[0].FullName
} elseif ($Mode -ne 'Open') {
    [IO.Compression.ZipFile]::CreateFromDirectory("$root/output/releases", $zip, 'NoCompression', $false)
}

if ($Mode -in 'QA','Signed') {
    # Only the maintainer's Windows account can open the final delivery.
    $cert = [Security.Cryptography.X509Certificates.X509Certificate2]::new(
        [Convert]::FromBase64String($env:WINDOWS_KIT_RECIPIENT))
    if ($cert.HasPrivateKey -or $cert.NotBefore -gt (Get-Date) -or $cert.NotAfter -le (Get-Date)) {
        throw 'Check the public transfer certificate.'
    }
    $pem = Join-Path $env:RUNNER_TEMP 'recipient.pem'
    $cert.ExportCertificatePem() | Set-Content -LiteralPath $pem -Encoding ascii
    $openssl = (Get-Item -LiteralPath "$env:ProgramFiles/Git/usr/bin/openssl.exe").FullName
    $output = Join-Path $env:RUNNER_TEMP "GeoSorter-$($Mode.ToLowerInvariant()).cms"
    Write-Output ("$Mode transfer ZIP SHA256 " + (Get-FileHash -LiteralPath $zip).Hash)
    & $openssl cms -encrypt -binary -aes-256-gcm -in $zip -outform DER -out $output -recip $pem
    if ($LASTEXITCODE) { throw 'Transfer encryption failed' }
    return
}

# The isolated signing job needs the exact unsigned build. Authenticate the
# run and revision as well as the archive before extracting any bytes.
$context = [Text.Encoding]::UTF8.GetBytes("geosorter-v1/$env:GITHUB_RUN_ID/$env:GITHUB_SHA")
$aes = [Security.Cryptography.AesGcm]::new([Convert]::FromHexString($env:WINDOWS_HANDOFF_KEY),16)
$tag = [byte[]]::new(16)
try {
    if ($Mode -eq 'Seal') {
        $nonce = [Security.Cryptography.RandomNumberGenerator]::GetBytes(12)
        $plain = [IO.File]::ReadAllBytes($zip)
        $cipher = [byte[]]::new($plain.Length)
        $aes.Encrypt($nonce, $plain, $cipher, $tag, $context)
        $stream = [IO.File]::Open($handoff, 'CreateNew', 'Write')
        try {
            $stream.Write($nonce, 0, 12)
            $stream.Write($tag, 0, 16)
            $stream.Write($cipher, 0, $cipher.Length)
        } finally { $stream.Dispose() }
    } else {
        $stream = [IO.File]::OpenRead($handoff)
        try {
            $nonce = [byte[]]::new(12)
            $stream.ReadExactly($nonce, 0, 12)
            $stream.ReadExactly($tag, 0, 16)
            $cipher = [byte[]]::new($stream.Length - 28)
            $stream.ReadExactly($cipher, 0, $cipher.Length)
        } finally { $stream.Dispose() }
        $plain = [byte[]]::new($cipher.Length)
        $aes.Decrypt($nonce, $cipher, $tag, $plain, $context)
        [IO.File]::WriteAllBytes($zip, $plain)
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, "$root/output/release-build/unsigned")
    }
} finally { $aes.Dispose() }
