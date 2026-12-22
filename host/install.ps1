<#
.SYNOPSIS
    Installs the UltraDisplay host on this Windows PC.

.DESCRIPTION
    - Installs missing tools with winget: Python 3, FFmpeg (full build, for ddagrab), Android
      platform tools (adb, for USB).
    - Checks for the Virtual Display Driver and, if it's missing, downloads the official
      "Virtual Driver Control" app and opens it so you can click Install.
    - Copies the host to %LOCALAPPDATA%\UltraDisplay and creates a Start-menu shortcut
      (and, with -AutoStart, one that starts the host when you sign in).
    - Opens the host's ports in Windows Firewall for private networks.
    - Lets your user edit the driver's settings file, so the host can add resolutions without
      administrator rights.

    Run install.cmd (double-click) or:  powershell -ExecutionPolicy Bypass -File install.ps1
    Re-running it is safe: it updates the host and skips what's already set up.

.PARAMETER AutoStart
    Also start the host (minimized) when you sign in.

.PARAMETER SkipDependencies
    Don't install Python/FFmpeg/adb/driver; only (re)install the host itself.

.PARAMETER Uninstall
    Remove the host, its shortcuts and firewall rules. Python, FFmpeg, adb and the driver stay.
#>
[CmdletBinding()]
param(
    [switch]$AutoStart,
    [switch]$SkipDependencies,
    [switch]$Uninstall,
    # Set when the script re-launches itself as administrator, so per-user things (install folder,
    # shortcuts, driver-settings permission) go to the user who started it.
    [string]$ForUser,
    [string]$ForLocalAppData,
    [string]$ForStartMenu,
    [string]$ForStartup
)

$ErrorActionPreference = 'Stop'
$Port = 8790
$DiscoveryPort = 8791
$FirewallGroup = 'UltraDisplay'
$VddSettingsDir = 'C:\VirtualDisplayDriver'
$VddReleases = 'https://github.com/VirtualDrivers/Virtual-Display-Driver/releases/latest'
$VddControlZip = 'https://github.com/VirtualDrivers/Virtual-Display-Driver/releases/download/25.7.23/VDD.Control.25.7.23.zip'

function Write-Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }
function Write-Ok($text)   { Write-Host "    $text" -ForegroundColor Green }
function Write-Note($text) { Write-Host "    $text" -ForegroundColor Yellow }

# --------------------------------------------------------------------------- elevation

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
           ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host 'UltraDisplay needs administrator rights to install tools and open firewall ports.'
    Write-Host 'Windows will ask for permission...'
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"",
                 '-ForUser', "`"$([Security.Principal.WindowsIdentity]::GetCurrent().Name)`"",
                 '-ForLocalAppData', "`"$env:LOCALAPPDATA`"",
                 '-ForStartMenu', "`"$([Environment]::GetFolderPath('Programs'))`"",
                 '-ForStartup', "`"$([Environment]::GetFolderPath('Startup'))`"")
    if ($AutoStart) { $argList += '-AutoStart' }
    if ($SkipDependencies) { $argList += '-SkipDependencies' }
    if ($Uninstall) { $argList += '-Uninstall' }
    try {
        $p = Start-Process powershell.exe -Verb RunAs -ArgumentList $argList -Wait -PassThru
        exit $p.ExitCode
    } catch {
        Write-Host 'Administrator permission was declined; nothing was changed.' -ForegroundColor Red
        exit 1
    }
}

if (-not $ForUser) { $ForUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name }
if (-not $ForLocalAppData) { $ForLocalAppData = $env:LOCALAPPDATA }
if (-not $ForStartMenu) { $ForStartMenu = [Environment]::GetFolderPath('Programs') }
if (-not $ForStartup) { $ForStartup = [Environment]::GetFolderPath('Startup') }

$InstallDir = Join-Path $ForLocalAppData 'UltraDisplay'
$Launcher = Join-Path $InstallDir 'UltraDisplay Host.cmd'
$StartMenuLink = Join-Path $ForStartMenu 'UltraDisplay Host.lnk'
$StartupLink = Join-Path $ForStartup 'UltraDisplay Host.lnk'

function Finish($code) {
    Write-Host ''
    Read-Host 'Press Enter to close'
    exit $code
}

# --------------------------------------------------------------------------- uninstall

if ($Uninstall) {
    Write-Step 'Removing UltraDisplay host'
    Get-Process python, pythonw -ErrorAction SilentlyContinue | Where-Object {
        $_.Path -and (Get-CimInstance Win32_Process -Filter "ProcessId=$($_.Id)").CommandLine -match 'ultradisplay_host'
    } | Stop-Process -Force -ErrorAction SilentlyContinue
    foreach ($item in @($StartMenuLink, $StartupLink, $InstallDir)) {
        if (Test-Path $item) { Remove-Item $item -Recurse -Force; Write-Ok "Removed $item" }
    }
    Get-NetFirewallRule -Group $FirewallGroup -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Ok 'Removed firewall rules'
    Write-Note 'Python, FFmpeg, adb and the Virtual Display Driver were left installed.'
    Finish 0
}

# --------------------------------------------------------------------------- helpers

function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$machine;$user;$ForLocalAppData\Microsoft\WinGet\Links;$env:ProgramFiles\WinGet\Links"
}

function Install-WithWinget($id, $name) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Note "winget isn't available, so $name can't be installed automatically."
        Write-Note 'Install "App Installer" from the Microsoft Store, or install the tool yourself, then re-run.'
        return $false
    }
    Write-Host "    Installing $name with winget..."
    & winget install --id $id --exact --silent --accept-source-agreements --accept-package-agreements | Out-Host
    # winget returns non-zero for "already installed" too, so check the result by looking for the tool.
    Update-SessionPath
    return $true
}

# First existing file among candidates (wildcards allowed), or $null.
function Find-File($candidates) {
    foreach ($c in $candidates) {
        $hit = Get-ChildItem -Path $c -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    return $null
}

function Find-Command($name, $extraCandidates) {
    $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notmatch '\\WindowsApps\\' } | Select-Object -First 1
    if ($cmd) { return $cmd.Source }
    return Find-File $extraCandidates
}

# --------------------------------------------------------------------------- Python

function Find-Python {
    # The py launcher knows every installed version.
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $exe = & py -3 -c "import sys; print(sys.executable if sys.version_info >= (3, 8) else '')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $exe) { return $exe.Trim() }
    }
    $candidates = @(
        "$env:ProgramFiles\Python3*\python.exe",
        "$ForLocalAppData\Programs\Python\Python3*\python.exe")
    $exe = Find-Command 'python' $candidates   # skips the Microsoft Store "python" stub
    if ($exe) {
        & $exe -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { return $exe }
    }
    return $null
}

# --------------------------------------------------------------------------- FFmpeg / adb

function Find-FFmpeg {
    Find-Command 'ffmpeg' @(
        "$ForLocalAppData\Microsoft\WinGet\Links\ffmpeg.exe",
        "$env:ProgramFiles\WinGet\Links\ffmpeg.exe",
        "$ForLocalAppData\Microsoft\WinGet\Packages\Gyan.FFmpeg_*\*\bin\ffmpeg.exe",
        "$env:ProgramFiles\WinGet\Packages\Gyan.FFmpeg_*\*\bin\ffmpeg.exe")
}

function Test-FFmpegHasDdagrab($exe) {
    $filters = & $exe -hide_banner -filters 2>$null | Out-String
    return $filters -match '\bddagrab\b'
}

function Find-Adb {
    Find-Command 'adb' @(
        "$ForLocalAppData\Microsoft\WinGet\Links\adb.exe",
        "$env:ProgramFiles\WinGet\Links\adb.exe",
        "$ForLocalAppData\Microsoft\WinGet\Packages\Google.PlatformTools_*\platform-tools\adb.exe",
        "$env:ProgramFiles\WinGet\Packages\Google.PlatformTools_*\platform-tools\adb.exe",
        "$ForLocalAppData\Android\Sdk\platform-tools\adb.exe")
}

# --------------------------------------------------------------------------- driver

function Test-VirtualDisplayDriver {
    $devices = Get-PnpDevice -Class Display -ErrorAction SilentlyContinue |
        Where-Object { $_.FriendlyName -match 'Virtual Display' -or $_.HardwareID -match 'MttVDD' }
    return [bool]$devices -or (Test-Path (Join-Path $VddSettingsDir 'vdd_settings.xml'))
}

function Install-VirtualDisplayDriver {
    # The driver itself needs a one-time click in the project's own app (no documented silent install).
    $dest = Join-Path $env:TEMP 'UltraDisplay-VDD'
    try {
        New-Item -ItemType Directory -Force -Path $dest | Out-Null
        $zip = Join-Path $dest 'VDD.Control.zip'
        Write-Host '    Downloading the Virtual Driver Control app...'
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $VddControlZip -OutFile $zip -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath $dest -Force
        $exe = Find-File @("$dest\*.exe", "$dest\*\*.exe")
        if (-not $exe) { throw 'the download had no program in it' }
        Write-Note 'The Virtual Driver Control app will open. Click "Install" in it, wait until it says'
        Write-Note 'the driver is installed, then close it to continue here.'
        Start-Process -FilePath $exe -Wait
    } catch {
        Write-Note "Couldn't download the driver's app ($($_.Exception.Message))."
        Write-Note "Opening the download page instead: install the driver from there, then re-run this script."
        Start-Process $VddReleases
        Read-Host '    Press Enter once the driver is installed (or to skip)'
    }
}

# --------------------------------------------------------------------------- shortcuts

function New-Shortcut($path, $target, $workDir, $windowStyle) {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $target
    $lnk.WorkingDirectory = $workDir
    $lnk.WindowStyle = $windowStyle  # 1 = normal, 7 = minimized
    $lnk.Description = 'Stream a monitor to the UltraDisplay Android app'
    $lnk.IconLocation = "$env:SystemRoot\System32\imageres.dll,109"
    $lnk.Save()
}

# =========================================================================== main

Write-Host 'UltraDisplay host installer' -ForegroundColor White
Write-Host "Installing for $ForUser into $InstallDir"
$sourceScript = Join-Path $PSScriptRoot 'ultradisplay_host.py'
if (-not (Test-Path $sourceScript)) {
    Write-Host "ultradisplay_host.py wasn't found next to this script ($PSScriptRoot)." -ForegroundColor Red
    Finish 1
}
Update-SessionPath
$problems = @()

# --- Python
Write-Step 'Python 3'
$python = Find-Python
if (-not $python -and -not $SkipDependencies) {
    if (Install-WithWinget 'Python.Python.3.13' 'Python 3.13') { $python = Find-Python }
}
if ($python) { Write-Ok "Using $python" } else { $problems += 'Python 3.8 or newer is missing.' }

# --- FFmpeg
Write-Step 'FFmpeg (screen capture and video encoding)'
$ffmpeg = Find-FFmpeg
if ($ffmpeg -and -not (Test-FFmpegHasDdagrab $ffmpeg)) {
    Write-Note "$ffmpeg has no 'ddagrab' screen capture (it needs FFmpeg 6.0 or newer); installing a newer build."
    $ffmpeg = $null
}
if (-not $ffmpeg -and -not $SkipDependencies) {
    if (Install-WithWinget 'Gyan.FFmpeg' 'FFmpeg (full build)') {
        # Prefer the freshly installed build over an old one earlier on PATH.
        $ffmpeg = Find-File @(
            "$ForLocalAppData\Microsoft\WinGet\Packages\Gyan.FFmpeg_*\*\bin\ffmpeg.exe",
            "$env:ProgramFiles\WinGet\Packages\Gyan.FFmpeg_*\*\bin\ffmpeg.exe")
        if (-not $ffmpeg) { $ffmpeg = Find-FFmpeg }
    }
}
if ($ffmpeg -and (Test-FFmpegHasDdagrab $ffmpeg)) { Write-Ok "Using $ffmpeg" }
else { $problems += 'FFmpeg 6.0+ with ddagrab is missing.'; $ffmpeg = $null }

# --- adb
Write-Step 'adb (for USB connections)'
$adb = Find-Adb
if (-not $adb -and -not $SkipDependencies) {
    if (Install-WithWinget 'Google.PlatformTools' 'Android platform tools') { $adb = Find-Adb }
}
if ($adb) { Write-Ok "Using $adb" } else { Write-Note 'adb not found: USB connections won''t work (Wi-Fi still will).' }

# --- Virtual Display Driver
Write-Step 'Virtual Display Driver (the extra monitor)'
if (Test-VirtualDisplayDriver) {
    Write-Ok 'Installed'
} elseif (-not $SkipDependencies) {
    Install-VirtualDisplayDriver
    if (Test-VirtualDisplayDriver) { Write-Ok 'Installed' }
    else { Write-Note 'Not detected. Without it the host can only mirror an existing monitor (--output 0).' }
} else {
    Write-Note 'Not detected (skipped installing it).'
}
if (Test-Path $VddSettingsDir) {
    # Let the host add resolutions to the driver's settings without running as administrator.
    & icacls $VddSettingsDir /grant "${ForUser}:(OI)(CI)M" /T /Q | Out-Null
    if ($LASTEXITCODE -eq 0) { Write-Ok "$ForUser can now update the driver's resolutions" }
    else { Write-Note "Couldn't change permissions on $VddSettingsDir; resolution changes may need admin rights." }
}

# --- Host files and launcher
Write-Step 'UltraDisplay host'
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Copy-Item $sourceScript $InstallDir -Force
$readme = Join-Path (Split-Path $PSScriptRoot -Parent) 'README.md'
if (Test-Path $readme) { Copy-Item $readme $InstallDir -Force }
$pythonForLauncher = $python
if (-not $pythonForLauncher) { $pythonForLauncher = 'python' }
$ffmpegArg = ''
if ($ffmpeg) { $ffmpegArg = " --ffmpeg `"$ffmpeg`"" }
$adbArg = ''
if ($adb) { $adbArg = " --adb `"$adb`"" }
$launcherText = @"
@echo off
rem UltraDisplay host launcher (written by install.ps1). Add your own options after %*,
rem e.g.  --output 2  or  --bitrate 30M . Run with --help to see them all.
title UltraDisplay Host
cd /d "%~dp0"
"$pythonForLauncher" "%~dp0ultradisplay_host.py"$ffmpegArg$adbArg %*
if errorlevel 1 pause
"@
# cmd.exe reads batch files in the console's OEM code page, so write it in that (keeps non-ASCII paths intact).
$oem = [Text.Encoding]::GetEncoding([Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
[IO.File]::WriteAllText($Launcher, ($launcherText -replace "`r?`n", "`r`n"), $oem)
Write-Ok "Installed to $InstallDir"

New-Shortcut $StartMenuLink $Launcher $InstallDir 1
Write-Ok 'Start menu: "UltraDisplay Host"'
if ($AutoStart) {
    New-Shortcut $StartupLink $Launcher $InstallDir 7
    Write-Ok 'Starts automatically (minimized) when you sign in'
} elseif (Test-Path $StartupLink) {
    Remove-Item $StartupLink -Force
    Write-Ok 'Removed the sign-in shortcut (re-run with -AutoStart to keep it)'
}

# --- Firewall
Write-Step 'Windows Firewall'
Get-NetFirewallRule -Group $FirewallGroup -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName 'UltraDisplay host (video, TCP)' -Group $FirewallGroup -Direction Inbound `
    -Protocol TCP -LocalPort $Port -Profile Private -Action Allow | Out-Null
New-NetFirewallRule -DisplayName 'UltraDisplay host (discovery, UDP)' -Group $FirewallGroup -Direction Inbound `
    -Protocol UDP -LocalPort $DiscoveryPort -Profile Private -Action Allow | Out-Null
if ($python) {
    # Also allow Python itself: otherwise Windows may show its own firewall prompt, and clicking
    # Cancel there adds a *block* rule that overrides the port rules.
    New-NetFirewallRule -DisplayName 'UltraDisplay host (Python)' -Group $FirewallGroup -Direction Inbound `
        -Program $python -Profile Private -Action Allow | Out-Null
}
Write-Ok "Allowed TCP $Port and UDP $DiscoveryPort on private networks"
$public = Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { $_.NetworkCategory -eq 'Public' }
foreach ($n in $public) {
    Write-Note "Network '$($n.Name)' is set to Public, so Wi-Fi connections are blocked on it. If it's your"
    Write-Note 'home network, set it to Private in Settings > Network & internet > (your network).'
}

# --- Done
Write-Host ''
if ($problems.Count -gt 0) {
    Write-Host 'Finished, but some things need attention:' -ForegroundColor Yellow
    foreach ($p in $problems) { Write-Host "  - $p" -ForegroundColor Yellow }
    Write-Host 'Install them yourself (see README.md), then run this installer again.'
    Finish 1
}
Write-Host 'UltraDisplay host is installed.' -ForegroundColor Green
Write-Host 'Start it from the Start menu ("UltraDisplay Host"), then connect from the tablet app.'
Write-Host "To change options (e.g. --output), edit: $Launcher"
$answer = Read-Host 'Start the host now? [Y/n]'
if ($answer -notmatch '^[nN]') {
    # Start it as the signed-in user's shell would (not elevated) so it behaves like the shortcut.
    Start-Process explorer.exe -ArgumentList "`"$StartMenuLink`""
}
exit 0
