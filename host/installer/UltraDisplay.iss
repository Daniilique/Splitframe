; Inno Setup script for UltraDisplay-Setup.exe. Don't run it directly: build.ps1 gathers the files
; (Python, FFmpeg, adb, the driver, the app) into a staging folder and then compiles this.
;   ISCC.exe /DAppVersion=0.1.2 /DNumericVersion=0.1.2.0 /DStageDir=...\stage /O...\out UltraDisplay.iss

#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif
#ifndef NumericVersion
  #define NumericVersion "0.0.0.0"
#endif
#ifndef StageDir
  #define StageDir "stage"
#endif

[Setup]
AppId={{8C1D7A52-5E3B-4C61-9A3E-2F7B6D0E9A11}
AppName=UltraDisplay
AppVersion={#AppVersion}
AppVerName=UltraDisplay {#AppVersion}
AppPublisher=UltraDisplay
VersionInfoVersion={#NumericVersion}
DefaultDirName={autopf}\UltraDisplay
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 1809 or newer (indirect display drivers).
MinVersion=10.0.17763
OutputBaseFilename=UltraDisplay-Setup-{#AppVersion}
SetupIconFile=UltraDisplay.ico
UninstallDisplayIcon={app}\UltraDisplay.ico
UninstallDisplayName=UltraDisplay
Compression=lzma2/ultra64
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
; The host is stopped by StopHost below; Restart Manager can't close it cleanly.
CloseApplications=no

[Tasks]
Name: "autostart"; Description: "Start UltraDisplay when I sign in, so the tablet can always connect (recommended)"
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "UltraDisplay.ico"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; Left behind by the old install.ps1 script (before the setup program existed).
Type: files; Name: "{userstartup}\UltraDisplay Host.lnk"
Type: files; Name: "{userprograms}\UltraDisplay Host.lnk"
; Only its files: UltraDisplay now keeps its log and options in that folder.
Type: files; Name: "{localappdata}\UltraDisplay\UltraDisplay Host.cmd"
Type: files; Name: "{localappdata}\UltraDisplay\ultradisplay_host.py"
Type: files; Name: "{localappdata}\UltraDisplay\README.md"

[Icons]
; No console window: pythonw.exe runs UltraDisplay as an icon next to the clock. --show opens its status
; page (with the QR code); at sign-in it starts quietly. UltraDisplay.cmd still runs it in a console.
Name: "{autoprograms}\UltraDisplay"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\ultradisplay_host.py"" --tray --show"; WorkingDir: "{app}"; IconFilename: "{app}\UltraDisplay.ico"; Comment: "Use an Android tablet as a second monitor"; AppUserModelID: "UltraDisplay.Host"
Name: "{autodesktop}\UltraDisplay"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\ultradisplay_host.py"" --tray --show"; WorkingDir: "{app}"; IconFilename: "{app}\UltraDisplay.ico"; Tasks: desktopicon
Name: "{autostartup}\UltraDisplay"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\ultradisplay_host.py"" --tray"; WorkingDir: "{app}"; IconFilename: "{app}\UltraDisplay.ico"; Tasks: autostart

[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup\system.ps1"" -Install"; StatusMsg: "Adding the virtual monitor and firewall rules..."; Flags: runhidden waituntilterminated
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\ultradisplay_host.py"" --tray --show"; WorkingDir: "{app}"; Description: "Start UltraDisplay now"; Flags: postinstall nowait skipifsilent runasoriginaluser

[UninstallRun]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup\system.ps1"" -Uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "UltraDisplaySystem"

[UninstallDelete]
Type: files; Name: "{app}\setup.log"
; The log and options of the user who uninstalls (other users' copies stay; they're small).
Type: filesandordirs; Name: "{localappdata}\UltraDisplay"

[Code]
// Stop a running host (and its adb server) so their files can be replaced or removed.
procedure StopHost;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -ExecutionPolicy Bypass -Command "$env:PSModulePath = ''' + ExpandConstant('{sys}') + '\WindowsPowerShell\v1.0\Modules''; ' +
    'Get-Process python, pythonw, adb, ffmpeg -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.Path -like ''' + ExpandConstant('{app}') + '\*'' } | Stop-Process -Force"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopHost;
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopHost;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Log: AnsiString;
begin
  // Tell the user if the driver couldn't be installed: the app still works, but mirrors the main screen.
  if (CurStep = ssPostInstall) and LoadStringFromFile(ExpandConstant('{app}\setup.log'), Log) then
    if Pos('Couldn''t install the Virtual Display Driver', Log) > 0 then
      SuppressibleMsgBox('The virtual monitor (Virtual Display Driver) couldn''t be installed, so UltraDisplay ' +
        'will mirror your main screen instead of extending it.' + #13#10#13#10 +
        'Details are in ' + ExpandConstant('{app}\setup.log') + '.', mbInformation, MB_OK, IDOK);
end;
