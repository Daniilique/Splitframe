<#
.SYNOPSIS
    Builds Splitframe-Setup-<version>.exe: the Windows host with everything it needs built in.

.DESCRIPTION
    Downloads (once, into a cache folder) and checks against pinned SHA-256 hashes:
      - Python (embeddable package, so nothing gets installed system-wide)
      - FFmpeg (gyan.dev "essentials" build: ddagrab, NVENC, AMF, QSV, MediaFoundation, x264)
      - adb (Android platform tools, for USB)
      - the Virtual Display Driver (signed driver package)
    stages them with the host, the Android app and the setup scripts, and compiles Splitframe.iss with
    Inno Setup (installed with Chocolatey if missing).

.EXAMPLE
    .\build.ps1 -Apk ..\..\android\app\build\outputs\apk\github\release\app-github-release.apk -Version 0.1.2 -VersionCode 102
#>
param(
    # The Android app to put inside, or "play": then it isn't inside, and tablets get it from Google Play.
    [Parameter(Mandatory = $true)][string]$Apk,
    [Parameter(Mandatory = $true)][string]$Version,
    [int]$VersionCode = 0,
    # Where this same APK is published (a release's GitHub download link). The PC's QR code then leads there,
    # over HTTPS, instead of to the PC's own unencrypted download. Leave it out for builds that aren't published.
    [string]$ReleaseUrl = '',
    [string]$OutDir = (Join-Path $PSScriptRoot '..\..\out'),
    [string]$CacheDir = (Join-Path $PSScriptRoot '..\..\.installer-cache')
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is very slow with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.IO.Compression.FileSystem

# Update a dependency: change its URL and hash together (Get-FileHash -Algorithm SHA256 on the download).
$Deps = @{
    python = @{
        Url    = 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip'
        Sha256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
    }
    ffmpeg = @{
        Url    = 'https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip'
        Sha256 = 'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd'
    }
    adb    = @{
        Url    = 'https://dl.google.com/android/repository/platform-tools_r37.0.4-win.zip'
        Sha256 = '03970b47fa3fa4115287c1ed1a47226bbee4d7af467abf42b31ddcdbac02722a'
    }
    driver = @{
        Url    = 'https://github.com/VirtualDrivers/Virtual-Display-Driver/releases/download/26.12.3/VirtualDisplayDriver-x64.Driver.Only.zip'
        Sha256 = '9238068c6288e05445381e7bfb111d71e1a554d44f5f9293d5156d181c83c066'
    }
}

function Get-Dependency($name) {
    $dep = $Deps[$name]
    New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null
    $file = Join-Path $CacheDir ("$name-" + [IO.Path]::GetFileName($dep.Url))
    if ((Test-Path $file) -and (Get-FileHash $file -Algorithm SHA256).Hash -ne $dep.Sha256) {
        Remove-Item $file
    }
    if (-not (Test-Path $file)) {
        Write-Host "Downloading $($dep.Url)"
        Invoke-WebRequest -Uri $dep.Url -OutFile "$file.part" -UseBasicParsing
        Move-Item "$file.part" $file -Force
    }
    $hash = (Get-FileHash $file -Algorithm SHA256).Hash
    if ($hash -ne $dep.Sha256) { throw "$name download doesn't match its pinned hash (got $hash)" }
    return $file
}

# Extract the zip entries whose path matches $pattern (a regex) into $dest: just the files, or with their
# folders if $keepTree is set.
function Expand-Entries($zipPath, $pattern, $dest, [switch]$keepTree) {
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    $zip = [IO.Compression.ZipFile]::OpenRead($zipPath)
    $count = 0
    try {
        foreach ($entry in $zip.Entries) {
            if ($entry.Name -eq '' -or $entry.FullName -notmatch $pattern) { continue }
            $target = if ($keepTree) { Join-Path $dest $entry.FullName } else { Join-Path $dest $entry.Name }
            New-Item -ItemType Directory -Force -Path (Split-Path $target -Parent) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
            $count++
        }
    } finally {
        $zip.Dispose()
    }
    if ($count -eq 0) { throw "Nothing matching '$pattern' in $zipPath" }
}

$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$stage = Join-Path ([IO.Path]::GetTempPath()) "Splitframe-stage-$PID"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path $stage, $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path

Write-Host "== Staging Splitframe $Version in $stage"
Expand-Entries (Get-Dependency python) '.' (Join-Path $stage 'python') -keepTree
Expand-Entries (Get-Dependency ffmpeg) '/bin/ffmpeg\.exe$' (Join-Path $stage 'bin')
Expand-Entries (Get-Dependency ffmpeg) '/(LICENSE|README\.txt)$' (Join-Path $stage 'licenses\ffmpeg')
Expand-Entries (Get-Dependency adb) '^platform-tools/(adb\.exe|AdbWinApi\.dll|AdbWinUsbApi\.dll)$' (Join-Path $stage 'bin')
Expand-Entries (Get-Dependency adb) '^platform-tools/NOTICE\.txt$' (Join-Path $stage 'licenses\adb')
Expand-Entries (Get-Dependency driver) '^(MttVDD\.(inf|cat|dll)|vdd_settings\.xml)$' (Join-Path $stage 'driver')

Copy-Item (Join-Path $root 'host\splitframe_host.py'), (Join-Path $root 'host\splitframe_security.py'), (Join-Path $root 'host\splitframe_power.py') $stage
Copy-Item -Recurse (Join-Path $root 'host\fonts') $stage
Copy-Item (Join-Path $PSScriptRoot 'Splitframe.cmd') $stage
Copy-Item (Join-Path $root 'README.md') $stage
Copy-Item (Join-Path $root 'LICENSE') (Join-Path $stage 'LICENSE.txt')
New-Item -ItemType Directory -Force -Path (Join-Path $stage 'licenses\virtual-display-driver') | Out-Null
Copy-Item (Join-Path $PSScriptRoot 'licenses\VirtualDisplayDriver-LICENSE.txt') (Join-Path $stage 'licenses\virtual-display-driver\LICENSE.txt')
New-Item -ItemType Directory -Force -Path (Join-Path $stage 'setup') | Out-Null
Copy-Item (Join-Path $PSScriptRoot 'system.ps1') (Join-Path $stage 'setup')
if ($Apk -ne 'play') { Copy-Item $Apk (Join-Path $stage 'Splitframe.apk') }
# The host's own version, for its log and status page.
Set-Content -Path (Join-Path $stage 'version.txt') -Value $Version -Encoding ASCII -NoNewline
# The host reads the app's version from this, to offer updates to tablets with an older app.
$appName = if ($Version -match '^\d+\.\d+\.\d+') { $Version } else { '' }
$appInfo = @{ versionCode = $VersionCode; versionName = $appName }
if ($Apk -eq 'play') {
    $appInfo = @{ playUrl = 'https://play.google.com/store/apps/details?id=dev.splitframe' }
} elseif ($ReleaseUrl) {
    if ($ReleaseUrl -notmatch '^https://github\.com/') { throw "ReleaseUrl must be a https://github.com/ link" }
    # The host checks its APK against this hash before pointing tablets at the link.
    $appInfo.releaseUrl = $ReleaseUrl
    $appInfo.sha256 = (Get-FileHash -Algorithm SHA256 $Apk).Hash.ToLower()
}
$appInfo | ConvertTo-Json | Set-Content -Path (Join-Path $stage 'app.json') -Encoding ASCII

# Quick checks of the staged files before packaging them.
$ffmpegExe = Join-Path $stage 'bin\ffmpeg.exe'
$filters = & $ffmpegExe -hide_banner -filters | Out-String
if ($filters -notmatch 'ddagrab') { throw 'The bundled FFmpeg has no ddagrab filter' }
& (Join-Path $stage 'python\python.exe') -c "import ctypes, html, http.server, json, shlex, secrets, socket, xml.etree.ElementTree; print('Python', __import__('sys').version)"
if ($LASTEXITCODE -ne 0) { throw 'The bundled Python is broken' }
if (-not (Test-Path (Join-Path $stage 'python\pythonw.exe'))) { throw 'The bundled Python has no pythonw.exe' }

# Inno Setup
$iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
if (-not (Test-Path $iscc)) {
    Write-Host '== Installing Inno Setup'
    & choco install innosetup --no-progress -y | Out-Host
    if (-not (Test-Path $iscc)) { throw "Inno Setup wasn't found at $iscc" }
}
$numeric = if ($Version -match '^(\d+)\.(\d+)\.(\d+)') { "$($Matches[1]).$($Matches[2]).$($Matches[3]).0" } else { '0.0.0.0' }

Write-Host "== Compiling the setup program"
& $iscc /Q "/DAppVersion=$Version" "/DNumericVersion=$numeric" "/DStageDir=$stage" "/O$OutDir" (Join-Path $PSScriptRoot 'Splitframe.iss')
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed (exit code $LASTEXITCODE)" }
Remove-Item $stage -Recurse -Force

$setup = Join-Path $OutDir "Splitframe-Setup-$Version.exe"
Write-Host ("Built {0} ({1:N1} MB)" -f $setup, ((Get-Item $setup).Length / 1MB))
