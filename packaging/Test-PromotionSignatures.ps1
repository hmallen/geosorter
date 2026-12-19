#requires -Version 7.2
# Verify only. The caller has already matched the whole set against the
# reviewed checksum file, including the manifest with the publisher digest.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Installer,
    [Parameter(Mandatory)][string]$Application,
    [Parameter(Mandatory)][string]$PublisherHash,
    [Parameter(Mandatory)][string]$Version
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
foreach ($path in $Installer, $Application) {
    $file = Get-Item -LiteralPath $path
    $info = $file.VersionInfo
    if ($info.ProductName.Trim() -cne 'GeoSorter' -or $info.ProductVersion.Trim() -cne $Version) {
        throw "Unexpected product or version on $($file.Name)"
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $file.FullName
    if ($signature.Status -ne 'Valid' -or -not $signature.TimeStamperCertificate) {
        throw "Missing valid timestamped signature on $($file.Name)"
    }
    $subject = [Text.Encoding]::UTF8.GetBytes($signature.SignerCertificate.Subject)
    $hash = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($subject))
    if ($hash -ne $PublisherHash) { throw "Unexpected publisher on $($file.Name)" }
    Write-Output "Verified timestamped publisher signature on $($file.Name)"
}
