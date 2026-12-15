#requires -Version 5.1
# Run only in the extracted kit. No installation, execution of app binaries or approval.
[CmdletBinding()]
param(
    [ValidateSet('Verify','Prepare','Rehearse','CheckApp','CheckImport','CheckUndo','CheckUninstalled')]
    [string]$Phase = 'Verify',
    [ValidateSet('Installer','Zip','Upgrade')]
    [string]$Case = 'Installer',
    [string]$AppDir = (Join-Path $env:LOCALAPPDATA 'Programs\GeoSorter')
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Read-JsonFile([string]$Path) {
    return (Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json)
}
function Get-Digest([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Assert-Digest([string]$Path, [string]$Expected) {
    if ($Expected -notmatch '^[a-f0-9]{64}$' -or (Get-Digest $Path) -ne $Expected) {
        throw ('Checksum mismatch for ' + [IO.Path]::GetFileName($Path))
    }
}
function Assert-Publisher([string]$Path, [string]$Expected) {
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or -not $signature.TimeStamperCertificate) {
        throw ('Expected a valid timestamped signature on ' + [IO.Path]::GetFileName($Path))
    }
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $subject = [Text.Encoding]::UTF8.GetBytes($signature.SignerCertificate.Subject)
        $actual = [BitConverter]::ToString($hash.ComputeHash($subject)).Replace('-', '')
        if ($actual -ne $Expected) { throw 'Unexpected signing publisher' }
    } finally { $hash.Dispose() }
    Write-Output ('Verified signature, timestamp and publisher on ' + [IO.Path]::GetFileName($Path))
}
function Get-KitPath([string]$Base, [string]$Name) {
    if ($Name -match '(^|/)\.\.?(/|$)|[:\\]' -or [IO.Path]::IsPathRooted($Name)) {
        throw 'Invalid relative file path'
    }
    return (Join-Path $Base $Name)
}
function Get-FileList([string]$Dir) {
    return (Get-ChildItem -LiteralPath $Dir -File -Force -Recurse)
}

$kit = Read-JsonFile (Join-Path $PSScriptRoot 'kit.json')
$entries = @($kit.hashes.PSObject.Properties)
foreach ($entry in $entries) {
    Assert-Digest (Get-KitPath $PSScriptRoot $entry.Name) $entry.Value
}
$candidate = Join-Path $PSScriptRoot 'candidate'
$media = @($entries | Where-Object { $_.Name -like 'media/*' })
if ($media.Count -ne 5 -or @(Get-FileList (Join-Path $PSScriptRoot 'media')).Count -ne 5) {
    throw 'Expected exactly five original test files'
}
$manifest = Read-JsonFile (Join-Path $candidate 'release-manifest.json')
$expectedKind = if ($manifest.working_tree_dirty -eq $false) { 'candidate' } else { 'rehearsal' }
if ($manifest.git_commit -ne $kit.git_commit -or $manifest.version -ne $kit.version -or $kit.kind -ne $expectedKind) {
    throw 'Candidate identity mismatch'
}
$expectedNames = @($entries | Where-Object { $_.Name -like 'candidate/*' })
if (@(Get-FileList $candidate).Count -ne $expectedNames.Count) {
    throw 'Unexpected files in candidate folder'
}
$record = Read-JsonFile (Join-Path $candidate 'acceptance-template.json')
foreach ($item in $record.candidate_sha256.PSObject.Properties) {
    if ($kit.hashes.('candidate/' + $item.Name) -ne $item.Value) { throw 'Incorrect candidate checksums' }
}
if ($kit.source -ne $record.ffmpeg_build_materials.file) { throw 'Wrong source archive' }
$signed = $manifest.PSObject.Properties.Name -contains 'authenticode'
if ($signed) {
    $installer = "GeoSorter-$($kit.version)-windows-x64-Setup.exe"
    Assert-Publisher (Get-KitPath $candidate $installer) $manifest.authenticode.publisher_sha256
} else {
    Write-Output 'Unsigned candidate. This kit cannot verify a signed release.'
}
Write-Output ("GeoSorter {0} | {1} | {2}" -f $kit.version, $kit.kind, $kit.git_commit)
Write-Output ("App ZIP SHA-256 " + $kit.hashes.('candidate/' + $kit.app_zip))
Write-Output ("Checked {0} kit files. Manual acceptance remains pending." -f $entries.Count)
if ($Phase -eq 'Verify') { return }

$run = Join-Path $PSScriptRoot "runs\$Case"
$inbox = Join-Path $run ('Inbox ' + [char]0xfc)
$library = Join-Path $run ('Library ' + [char]0xfc)
if ($Phase -eq 'Prepare' -or $Phase -eq 'Rehearse') {
    if (Test-Path -LiteralPath $run) { throw 'Existing test run. Use a fresh extraction.' }
    if ($Phase -eq 'Prepare') {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem
        if ($os.ProductType -ne 1 -or [int]$os.BuildNumber -lt 22000 -or
            [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() -ne 'X64') {
            throw 'Use a Windows 11 x64 test system.'
        }
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $account = [Security.Principal.WindowsPrincipal]::new($identity)
        if ($account.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            throw 'Use a non-elevated standard test account.'
        }
        foreach ($name in 'python','python3','py','node','exiftool','ffmpeg','ffprobe','geosorter') {
            $found = @(Get-Command -CommandType Application -Name "$name.exe" -All -ErrorAction SilentlyContinue |
                Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\python*.exe' })
            if ($found.Count) { throw "$name found on PATH. Use a clean snapshot." }
        }
        foreach ($path in $AppDir, "$env:LOCALAPPDATA\geosorter", "$env:APPDATA\geosorter") {
            if (Test-Path -LiteralPath $path) { throw 'Existing GeoSorter data. Use a clean snapshot.' }
        }
        if (Get-Process -Name GeoSorter -ErrorAction SilentlyContinue) { throw 'GeoSorter is running.' }
        Write-Output ("Windows build " + $os.BuildNumber + ". Confirm cleanliness manually.")
    } else {
        Write-Output 'Rehearsal only. Skipped machine checks.'
    }
    [void](New-Item -ItemType Directory -Path $run)
    [void](New-Item -ItemType Directory -Path $inbox)
    [void](New-Item -ItemType Directory -Path $library)
    foreach ($entry in $media) {
        $target = Join-Path $inbox ([IO.Path]::GetFileName($entry.Name))
        [IO.File]::Copy((Get-KitPath $PSScriptRoot $entry.Name), $target, $false)
        Assert-Digest $target $entry.Value
    }
    Write-Output ("Staged five files under runs\$Case. Select the inbox and library there.")
    return
}

if ($Phase -eq 'CheckApp') {
    if (-not (Test-Path -LiteralPath (Join-Path $AppDir 'GeoSorter.exe') -PathType Leaf)) {
        throw 'Missing GeoSorter.exe. For ZIP use -AppDir with its extracted folder.'
    }
    Assert-Digest (Join-Path $AppDir 'release-manifest.json') $kit.hashes.'candidate/release-manifest.json'
    if ($signed) {
        $application = Join-Path $AppDir 'GeoSorter.exe'
        Assert-Digest $application $manifest.authenticode.app_sha256
        Assert-Publisher $application $manifest.authenticode.publisher_sha256
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead((Get-KitPath $candidate $kit.source))
    try {
        $reader = [IO.StreamReader]::new($archive.GetEntry('inventory.json').Open())
        try { $inventory = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    } finally { $archive.Dispose() }
    $tools = (Get-Item -LiteralPath (Join-Path $AppDir '_internal\tools\ffmpeg')).FullName
    $runtime = @($inventory.binary_files.PSObject.Properties)
    foreach ($item in $runtime) {
        Assert-Digest (Get-KitPath $tools $item.Name) $item.Value
    }
    foreach ($file in Get-FileList $tools) {
        $rel = $file.FullName.Substring($tools.Length + 1).Replace('\','/')
        if ($runtime.Name -contains $rel) { continue }
        if ($Case -eq 'Upgrade' -and $rel -match '^(doc/[^/]+\.(html|css)|presets/[^/]+\.ffpreset)$') { continue }
        throw "Unexpected FFmpeg file after installation or extraction: $rel"
    }
    Write-Output ("Manifest and {0} FFmpeg files match the source package." -f $runtime.Count)
    return
}

if ($Phase -eq 'CheckUninstalled') {
    if ($Case -eq 'Zip') { throw 'ZIP extraction does not install the application.' }
    if (Test-Path -LiteralPath (Join-Path $AppDir 'GeoSorter.exe')) { throw 'Application still present.' }
    if (-not (Test-Path -LiteralPath "$env:LOCALAPPDATA\geosorter")) { throw 'Missing user data folder.' }
}
$restore = $Phase -eq 'CheckUndo'
$incoming = @(Get-FileList $inbox)
$cache = (Join-Path $library '.geosorter-cache') + '\'
$organized = @(Get-FileList $library | Where-Object {
    $_.Extension -in '.MP4','.SRT','.JPG' -and
    -not $_.FullName.StartsWith($cache, [StringComparison]::OrdinalIgnoreCase)
})
if ($restore) {
    if ($organized.Count -or $incoming.Count -ne 5) { throw 'Undo left misplaced files.' }
    foreach ($entry in $media) {
        Assert-Digest (Join-Path $inbox ([IO.Path]::GetFileName($entry.Name))) $entry.Value
    }
    Write-Output 'Undo restored all five original filenames and contents.'
} else {
    if ($incoming.Count -or $organized.Count -ne 5) { throw 'Expected five organized files and an empty inbox.' }
    foreach ($entry in $media) {
        $suffix = [IO.Path]::GetFileName($entry.Name)
        $found = @($organized | Where-Object { $_.Name.EndsWith($suffix, [StringComparison]::OrdinalIgnoreCase) })
        if ($found.Count -ne 1) { throw "Missing or duplicate organized file: $suffix" }
        Assert-Digest $found[0].FullName $entry.Value
    }
    foreach ($video in $organized | Where-Object { $_.Extension -eq '.MP4' }) {
        if (-not (Test-Path -LiteralPath ([IO.Path]::ChangeExtension($video.FullName, 'SRT')))) {
            throw 'A video is missing its matching SRT file.'
        }
    }
    Write-Output 'Five unchanged files in library, sidecars paired and inbox empty.'
}
