#requires -Version 7.2
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Application', 'Installer')][string]$Target,
    [Parameter(Mandatory)][ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($env:GITHUB_REPOSITORY -cne 'hmallen/geosorter' -or
    $env:GITHUB_EVENT_NAME -cne 'workflow_dispatch' -or
    $env:GITHUB_REF -cne 'refs/heads/main' -or
    $env:GITHUB_REF_PROTECTED -cne 'true') {
    throw 'Signing is restricted to the GeoSorter candidate workflow.'
}
foreach ($name in 'AZURE_CLIENT_ID','AZURE_TENANT_ID','WINDOWS_SIGNING_CERT_SUBJECT',
    'AZURE_ARTIFACT_SIGNING_ACCOUNT_NAME','AZURE_ARTIFACT_SIGNING_CERTIFICATE_PROFILE_NAME',
    'RUNNER_TEMP','ACTIONS_ID_TOKEN_REQUEST_TOKEN','ACTIONS_ID_TOKEN_REQUEST_URL') {
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name))) {
        throw "Missing signing setting $name"
    }
}
if ($env:AZURE_ARTIFACT_SIGNING_ENDPOINT -cne 'https://eus.codesigning.azure.net/') {
    throw 'Unexpected signing endpoint.'
}
$uri = [uri]$env:ACTIONS_ID_TOKEN_REQUEST_URL
if ($uri.Scheme -cne 'https' -or $uri.Host -notlike '*.actions.githubusercontent.com' -or
    -not $uri.IsDefaultPort -or $uri.UserInfo) {
    throw 'Unexpected GitHub OIDC endpoint.'
}

# Accept exactly the two GeoSorter outputs. Never enumerate or sign bundled tools.
$relative = if ($Target -eq 'Application') {
    'output/release-build/signing/GeoSorter/GeoSorter.exe'
} else {
    "output/releases/GeoSorter-$Version-windows-x64-Setup.exe"
}
$file = Get-Item -LiteralPath (Join-Path (Split-Path $PSScriptRoot -Parent) $relative)
$info = $file.VersionInfo
if ($file.LinkType -or $info.ProductName.Trim() -cne 'GeoSorter' -or
    $info.ProductVersion.Trim() -cne $Version -or
    ($Target -eq 'Application' -and ($info.FileVersion -cne $Version -or $info.OriginalFilename -cne 'GeoSorter.exe')) -or
    (Get-AuthenticodeSignature -LiteralPath $file.FullName).Status -ne 'NotSigned') {
    throw "Unexpected unsigned input for $Target"
}

$tools = @{}
$packages = Get-Content -Raw -LiteralPath "$PSScriptRoot/windows-signing-tools.json" | ConvertFrom-Json
foreach ($package in $packages) {
    $id = $package.id.ToLowerInvariant()
    $base = "$id.$($package.version)"
    $archive = Join-Path $env:RUNNER_TEMP "$base.zip"
    if (-not (Test-Path -LiteralPath $archive)) {
        Invoke-WebRequest -Uri "https://api.nuget.org/v3-flatcontainer/$id/$($package.version)/$base.nupkg" -OutFile $archive
    }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -cne $package.sha256) {
        throw "Unexpected signing package hash for $id"
    }
    $folder = Join-Path $env:RUNNER_TEMP "$base-$Target"
    Expand-Archive -LiteralPath $archive -DestinationPath $folder
    $tool = Join-Path $folder $package.path
    $auth = Get-AuthenticodeSignature -LiteralPath $tool
    if ($auth.Status -ne 'Valid' -or $auth.SignerCertificate.GetNameInfo('SimpleName', $false) -cne 'Microsoft Corporation') {
        throw "Invalid Microsoft signature on $id"
    }
    $tools[$package.tool] = $tool
}

# Use a fresh federated assertion for each file. This process has no fallback login.
$token = Join-Path $env:RUNNER_TEMP ([guid]::NewGuid().ToString('N'))
$metadata = "$token.json"
try {
    @{
        Endpoint = $env:AZURE_ARTIFACT_SIGNING_ENDPOINT
        CodeSigningAccountName = $env:AZURE_ARTIFACT_SIGNING_ACCOUNT_NAME
        CertificateProfileName = $env:AZURE_ARTIFACT_SIGNING_CERTIFICATE_PROFILE_NAME
        ExcludeCredentials = @('EnvironmentCredential','ManagedIdentityCredential','SharedTokenCacheCredential',
            'VisualStudioCredential','VisualStudioCodeCredential','AzureCliCredential','AzurePowerShellCredential',
            'AzureDeveloperCliCredential','InteractiveBrowserCredential')
    } | ConvertTo-Json | Set-Content -LiteralPath $metadata -Encoding utf8
    $separator = if ($uri.Query) { '&' } else { '?' }
    $url = $uri.AbsoluteUri + $separator + 'audience=' + [uri]::EscapeDataString('api://AzureADTokenExchange')
    $headers = @{Authorization = "Bearer $env:ACTIONS_ID_TOKEN_REQUEST_TOKEN"}
    $assertion = (Invoke-RestMethod -Uri $url -Headers $headers -MaximumRedirection 0 -TimeoutSec 30).value
    if ([string]::IsNullOrWhiteSpace($assertion)) { throw 'Missing GitHub OIDC assertion.' }
    [IO.File]::WriteAllText($token, $assertion)
    $env:AZURE_AUTHORITY_HOST = 'https://login.microsoftonline.com/'
    $env:AZURE_FEDERATED_TOKEN_FILE = $token
    $env:ACTIONS_ID_TOKEN_REQUEST_TOKEN = $null
    & $tools.SignTool sign /q /fd SHA256 /tr 'http://timestamp.acs.microsoft.com' /td SHA256 `
        /dlib $tools.Dlib /dmdf $metadata $file.FullName
    if ($LASTEXITCODE) { throw "Signing $Target failed ($LASTEXITCODE)" }
} finally {
    foreach ($path in $token,$metadata) {
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
    }
}
& $tools.SignTool verify /pa /tw /q $file.FullName
if ($LASTEXITCODE) { throw "SignTool verification failed for $Target" }
$signature = Get-AuthenticodeSignature -LiteralPath $file.FullName
if ($signature.Status -ne 'Valid' -or -not $signature.TimeStamperCertificate -or
    $signature.SignerCertificate.Subject -cne $env:WINDOWS_SIGNING_CERT_SUBJECT) {
    throw "Untrusted signature, missing timestamp or wrong publisher on $Target"
}
Write-Output ("Verified {0} SHA256 {1}" -f $file.Name, (Get-FileHash -LiteralPath $file.FullName).Hash)
