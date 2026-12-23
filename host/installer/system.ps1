<#
.SYNOPSIS
    The system-wide part of the UltraDisplay setup: the Virtual Display Driver, its settings folder and
    the Windows Firewall rules. The setup program runs it as administrator, hidden; its output goes to
    setup.log in the install folder.

.DESCRIPTION
    -Install
      - Installs the bundled Virtual Display Driver (driver\ next to the app) unless one is already
        installed: trusts its publisher (SignPath Foundation) for driver installs, so Windows doesn't
        ask, creates the Root\MttVDD device and installs the driver on it. A virtual monitor appears.
      - Creates C:\VirtualDisplayDriver\vdd_settings.xml if missing, and lets local users edit it, so
        the host can add the tablet's resolution without running as administrator.
      - Allows the host through Windows Firewall on private networks: TCP 8790 (video, app download),
        UDP 8791 (discovery), and the bundled pythonw.exe and python.exe.
    -Uninstall
      - Removes the firewall rules, and the driver, but only if -Install installed it.
#>
param(
    [switch]$Install,
    [switch]$Uninstall,
    [string]$AppDir = (Split-Path $PSScriptRoot -Parent),
    [int]$Port = 8790
)

$ErrorActionPreference = 'Stop'
# Started from PowerShell 7 (e.g. the setup was run from a pwsh window), Windows PowerShell inherits its
# module path and loads PowerShell 7's modules, which fail here. Use Windows PowerShell's own.
$env:PSModulePath = "$env:ProgramFiles\WindowsPowerShell\Modules;$env:SystemRoot\System32\WindowsPowerShell\v1.0\Modules"
$FirewallGroup = 'UltraDisplay'
$HardwareId = 'Root\MttVDD'
$VddDir = 'C:\VirtualDisplayDriver'
$StateKey = 'HKLM:\SOFTWARE\UltraDisplay'

# A fresh log per install (the setup program reads it); uninstalling adds to it.
try { Start-Transcript -Path (Join-Path $AppDir 'setup.log') -Append:$Uninstall | Out-Null } catch { }

function Step($text) { Write-Host "== $text" }

# --------------------------------------------------------------------------- driver installation API

# Creating a root-enumerated device needs SetupAPI; it's what devcon/nefcon do ("devcon install").
Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

public static class UltraDisplayDriverSetup {
    [StructLayout(LayoutKind.Sequential)]
    struct SP_DEVINFO_DATA { public uint cbSize; public Guid ClassGuid; public uint DevInst; public IntPtr Reserved; }

    [DllImport("setupapi.dll", SetLastError = true)]
    static extern IntPtr SetupDiCreateDeviceInfoList(ref Guid classGuid, IntPtr hwndParent);
    [DllImport("setupapi.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool SetupDiCreateDeviceInfoW(IntPtr set, string deviceName, ref Guid classGuid,
        string description, IntPtr hwndParent, uint flags, ref SP_DEVINFO_DATA data);
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern bool SetupDiSetDeviceRegistryPropertyW(IntPtr set, ref SP_DEVINFO_DATA data, uint property,
        byte[] buffer, uint size);
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern bool SetupDiCallClassInstaller(uint function, IntPtr set, ref SP_DEVINFO_DATA data);
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern bool SetupDiDestroyDeviceInfoList(IntPtr set);
    [DllImport("newdev.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool UpdateDriverForPlugAndPlayDevicesW(IntPtr hwndParent, string hardwareId, string infPath,
        uint flags, out bool rebootRequired);

    const uint DICD_GENERATE_ID = 1, SPDRP_HARDWAREID = 1, DIF_REGISTERDEVICE = 0x19, DIF_REMOVE = 5;
    const uint INSTALLFLAG_FORCE = 1;

    // Creates a device node with the hardware id and installs the INF's driver on it.
    // Returns true if Windows wants a restart.
    public static bool Install(string infPath, string hardwareId, string className, Guid classGuid) {
        IntPtr set = SetupDiCreateDeviceInfoList(ref classGuid, IntPtr.Zero);
        if (set == new IntPtr(-1)) throw new Win32Exception(Marshal.GetLastWin32Error(), "SetupDiCreateDeviceInfoList");
        try {
            var data = new SP_DEVINFO_DATA();
            data.cbSize = (uint)Marshal.SizeOf(typeof(SP_DEVINFO_DATA));
            if (!SetupDiCreateDeviceInfoW(set, className, ref classGuid, null, IntPtr.Zero, DICD_GENERATE_ID, ref data))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "SetupDiCreateDeviceInfo");
            byte[] ids = Encoding.Unicode.GetBytes(hardwareId + "\0\0");
            if (!SetupDiSetDeviceRegistryPropertyW(set, ref data, SPDRP_HARDWAREID, ids, (uint)ids.Length))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "SetupDiSetDeviceRegistryProperty");
            if (!SetupDiCallClassInstaller(DIF_REGISTERDEVICE, set, ref data))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "DIF_REGISTERDEVICE");
            bool reboot;
            if (!UpdateDriverForPlugAndPlayDevicesW(IntPtr.Zero, hardwareId, infPath, INSTALLFLAG_FORCE, out reboot)) {
                int error = Marshal.GetLastWin32Error();
                SetupDiCallClassInstaller(DIF_REMOVE, set, ref data);  // don't leave a driverless device behind
                throw new Win32Exception(error, "UpdateDriverForPlugAndPlayDevices");
            }
            return reboot;
        } finally {
            SetupDiDestroyDeviceInfoList(set);
        }
    }
}
'@

function Get-VddDevices {
    @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
        Where-Object { $_.HardwareID -contains $HardwareId -or $_.HardwareID -contains 'MttVDD' })
}

function Install-Driver {
    $driverDir = Join-Path $AppDir 'driver'
    $inf = Join-Path $driverDir 'MttVDD.inf'
    $cat = Join-Path $driverDir 'MttVDD.cat'

    Step 'Virtual Display Driver settings'
    New-Item -ItemType Directory -Force -Path $VddDir | Out-Null
    $settings = Join-Path $VddDir 'vdd_settings.xml'
    if (-not (Test-Path $settings)) {
        Copy-Item (Join-Path $driverDir 'vdd_settings.xml') $settings
        Write-Host "Created $settings"
    }
    # Local users (S-1-5-32-545) may edit it: the host adds the tablet's resolution there.
    & icacls $VddDir /grant '*S-1-5-32-545:(OI)(CI)M' /T /Q | Out-Host
    $vddKey = 'HKLM:\SOFTWARE\MikeTheTech\VirtualDisplayDriver'
    if (-not (Get-ItemProperty -Path $vddKey -Name VDDPATH -ErrorAction SilentlyContinue)) {
        New-Item -Path $vddKey -Force | Out-Null
        New-ItemProperty -Path $vddKey -Name VDDPATH -Value $VddDir -PropertyType String -Force | Out-Null
    }

    Step 'Virtual Display Driver'
    $existing = Get-VddDevices
    if ($existing.Count -gt 0) {
        Write-Host "Already installed ($($existing[0].FriendlyName), $($existing[0].Status)); leaving it as it is."
        return
    }

    # Trust the driver's publisher for driver installs, so Windows installs it without asking.
    $signature = Get-AuthenticodeSignature -FilePath $cat
    if ($signature.Status -ne 'Valid') { throw "The driver's signature isn't valid: $($signature.StatusMessage)" }
    $cert = $signature.SignerCertificate
    Write-Host "Driver signed by: $($cert.Subject)"
    $store = New-Object Security.Cryptography.X509Certificates.X509Store('TrustedPublisher', 'LocalMachine')
    $store.Open('ReadWrite')
    $addedCert = -not ($store.Certificates | Where-Object { $_.Thumbprint -eq $cert.Thumbprint })
    if ($addedCert) { $store.Add($cert) }
    $store.Close()

    $displayClass = [Guid]'4d36e968-e325-11ce-bfc1-08002be10318'
    $reboot = [UltraDisplayDriverSetup]::Install($inf, $HardwareId, 'Display', $displayClass)
    New-Item -Path $StateKey -Force | Out-Null
    New-ItemProperty -Path $StateKey -Name InstalledDriver -Value 1 -PropertyType DWord -Force | Out-Null
    if ($addedCert) {
        New-ItemProperty -Path $StateKey -Name TrustedPublisher -Value $cert.Thumbprint -PropertyType String -Force | Out-Null
    }
    Write-Host 'Installed the Virtual Display Driver.'
    if ($reboot) { Write-Host 'Windows asks for a restart to finish installing it.' }
    Get-VddDevices | Format-Table -AutoSize Status, FriendlyName, InstanceId | Out-String | Write-Host
}

function Uninstall-Driver {
    $state = Get-ItemProperty -Path $StateKey -ErrorAction SilentlyContinue
    if (-not $state -or $state.InstalledDriver -ne 1) {
        Write-Host 'The Virtual Display Driver was there before UltraDisplay; leaving it installed.'
        return
    }
    Step 'Removing the Virtual Display Driver'
    foreach ($device in @(Get-PnpDevice -ErrorAction SilentlyContinue |
            Where-Object { $_.HardwareID -contains $HardwareId })) {
        & pnputil /remove-device $device.InstanceId | Out-Host
    }
    # Driver packages are named oemNN.inf once installed; find ours by its original name.
    $packages = Get-WindowsDriver -Online -ErrorAction SilentlyContinue |
        Where-Object { $_.OriginalFileName -like '*\mttvdd.inf' }
    foreach ($package in $packages) {
        & pnputil /delete-driver $package.Driver /uninstall /force | Out-Host
    }
    if ($state.TrustedPublisher) {
        $store = New-Object Security.Cryptography.X509Certificates.X509Store('TrustedPublisher', 'LocalMachine')
        $store.Open('ReadWrite')
        $store.Certificates | Where-Object { $_.Thumbprint -eq $state.TrustedPublisher } | ForEach-Object { $store.Remove($_) }
        $store.Close()
    }
    Remove-Item -Path $StateKey -Recurse -Force -ErrorAction SilentlyContinue
}

# --------------------------------------------------------------------------- firewall

function Set-FirewallRules {
    Step 'Windows Firewall'
    Get-NetFirewallRule -Group $FirewallGroup -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName 'UltraDisplay (video and app download, TCP)' -Group $FirewallGroup `
        -Direction Inbound -Protocol TCP -LocalPort $Port -Profile Private, Domain -Action Allow | Out-Null
    New-NetFirewallRule -DisplayName 'UltraDisplay (finding the PC, UDP)' -Group $FirewallGroup `
        -Direction Inbound -Protocol UDP -LocalPort ($Port + 1) -Profile Private, Domain -Action Allow | Out-Null
    # Allow the bundled Python itself too: otherwise Windows may ask on first start, and clicking Cancel
    # there adds a rule that blocks it. pythonw.exe runs it in the tray, python.exe in a console.
    New-NetFirewallRule -DisplayName 'UltraDisplay (host program)' -Group $FirewallGroup -Direction Inbound `
        -Program (Join-Path $AppDir 'python\pythonw.exe') -Profile Private, Domain -Action Allow | Out-Null
    New-NetFirewallRule -DisplayName 'UltraDisplay (host program, console)' -Group $FirewallGroup -Direction Inbound `
        -Program (Join-Path $AppDir 'python\python.exe') -Profile Private, Domain -Action Allow | Out-Null
    Write-Host "Allowed TCP $Port and UDP $($Port + 1) on private networks."
}

# =========================================================================== main

$failed = $false
try {
    if ($Install) {
        Set-FirewallRules
        try {
            Install-Driver
        } catch {
            # The host still works without it (it mirrors the main screen), so don't fail the whole setup.
            Write-Host "Couldn't install the Virtual Display Driver: $($_.Exception.Message)"
            $failed = $true
        }
    } elseif ($Uninstall) {
        Get-NetFirewallRule -Group $FirewallGroup -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        Uninstall-Driver
    } else {
        Write-Host 'Pass -Install or -Uninstall.'
        $failed = $true
    }
} catch {
    Write-Host "Error: $($_.Exception.Message)"
    $failed = $true
}
try { Stop-Transcript | Out-Null } catch { }
if ($failed) { exit 1 }
exit 0
