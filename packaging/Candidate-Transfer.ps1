#requires -Version 7.4
# The maintainer's Windows account holds this transport key. It cannot sign software.
[CmdletBinding(DefaultParameterSetName='Open')]
param(
    [Parameter(Mandatory, ParameterSetName='New')][switch]$NewRecipient,
    [Parameter(Mandatory, ParameterSetName='Open')][string]$EncryptedFile,
    [Parameter(Mandatory, ParameterSetName='Open')][string]$OutputZip,
    [Parameter(Mandatory, ParameterSetName='Open')][ValidatePattern('^[A-Fa-f0-9]{40}$')][string]$RecipientId
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'GeoSorterBuild'
$scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
if ($NewRecipient) {
    [void][IO.Directory]::CreateDirectory($root)
    $key = [Security.Cryptography.RSA]::Create(3072)
    try {
        $request = [Security.Cryptography.X509Certificates.CertificateRequest]::new(
            'CN=GeoSorter candidate transfer', $key, [Security.Cryptography.HashAlgorithmName]::SHA256,
            [Security.Cryptography.RSASignaturePadding]::Pkcs1)
        $cert = $request.CreateSelfSigned([DateTimeOffset]::UtcNow.AddMinutes(-5), [DateTimeOffset]::UtcNow.AddYears(1))
        $file = Join-Path $root ($cert.Thumbprint + '.pk8.dpapi')
        [IO.File]::WriteAllBytes($file, [Security.Cryptography.ProtectedData]::Protect($key.ExportPkcs8PrivateKey(), $null, $scope))
        [pscustomobject]@{ RecipientId = $cert.Thumbprint; PublicCertificate = [Convert]::ToBase64String($cert.RawData) }
    } finally { $key.Dispose() }
    return
}

$openssl = (Get-Item -LiteralPath "$env:ProgramFiles/Git/usr/bin/openssl.exe").FullName
$inputFile = (Get-Item -LiteralPath $EncryptedFile).FullName
$target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputZip)
if (Test-Path -LiteralPath $target) { throw 'Use a fresh output path.' }
$file = Join-Path $root ($RecipientId + '.pk8.dpapi')
$pem = Join-Path $root ([guid]::NewGuid().ToString('N') + '.pem')
$partial = $target + '.' + [guid]::NewGuid().ToString('N')
$key = [Security.Cryptography.RSA]::Create()
try {
    $read = 0
    $key.ImportPkcs8PrivateKey([Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($file), $null, $scope), [ref]$read)
    # OpenSSL needs a key file. Give it a password-encrypted one and keep the password off the command line.
    $pass = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(36))
    $pbe = [Security.Cryptography.PbeParameters]::new([Security.Cryptography.PbeEncryptionAlgorithm]::Aes256Cbc,
        [Security.Cryptography.HashAlgorithmName]::SHA256, 100000)
    $key.ExportEncryptedPkcs8PrivateKeyPem($pass, $pbe) | Set-Content -LiteralPath $pem -Encoding ascii
    $env:GEOSORTER_TRANSFER_PASSWORD = $pass
    & $openssl cms -decrypt -binary -inform DER -in $inputFile -inkey $pem -passin env:GEOSORTER_TRANSFER_PASSWORD -out $partial
    if ($LASTEXITCODE) { throw 'Failed to decrypt and authenticate the candidate.' }
    [IO.File]::Move($partial, $target)
} finally {
    $env:GEOSORTER_TRANSFER_PASSWORD = $null
    $key.Dispose()
    foreach ($path in $pem,$partial) {
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
    }
}
