; Inno Setup script for Splitframe-Setup.exe. Don't run it directly: build.ps1 gathers the files
; (Python, FFmpeg, adb, the driver, the app) into a staging folder and then compiles this.
;   ISCC.exe /DAppVersion=0.1.2 /DNumericVersion=0.1.2.0 /DStageDir=...\stage /O...\out Splitframe.iss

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
; A new ID for the new name: Splitframe was called UltraDisplay (ID 8C1D7A52-...) before 0.5.1.
AppId={{8549BD37-F81B-4064-9087-632BC82DD19B}
AppName=Splitframe
AppVersion={#AppVersion}
AppVerName=Splitframe {#AppVersion}
AppPublisher=Splitframe
VersionInfoVersion={#NumericVersion}
DefaultDirName={autopf}\Splitframe
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 1809 or newer (indirect display drivers).
MinVersion=10.0.17763
OutputBaseFilename=Splitframe-Setup-{#AppVersion}
SetupIconFile=Splitframe.ico
UninstallDisplayIcon={app}\Splitframe.ico
UninstallDisplayName=Splitframe
Compression=lzma2/ultra64
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
; The host is stopped by StopHost below; Restart Manager can't close it cleanly.
CloseApplications=no

[Tasks]
Name: "autostart"; Description: "Start Splitframe when I sign in, so the tablet can always connect (recommended)"
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "Splitframe.ico"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; The Android app: put back by setups that have it inside, and gone with those that send tablets to Google Play.
Type: files; Name: "{app}\Splitframe.apk"
; Left behind by the old install.ps1 script (before the setup program existed).
Type: files; Name: "{userstartup}\UltraDisplay Host.lnk"
Type: files; Name: "{userprograms}\UltraDisplay Host.lnk"
Type: files; Name: "{localappdata}\UltraDisplay\UltraDisplay Host.cmd"
Type: files; Name: "{localappdata}\UltraDisplay\ultradisplay_host.py"
Type: files; Name: "{localappdata}\UltraDisplay\README.md"

[Icons]
; No console window: pythonw.exe runs Splitframe as an icon next to the clock. --show opens its status
; page (with the QR code); at sign-in it starts quietly. Splitframe.cmd still runs it in a console.
Name: "{autoprograms}\Splitframe"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\splitframe_host.py"" --tray --show"; WorkingDir: "{app}"; IconFilename: "{app}\Splitframe.ico"; Comment: "Use an Android tablet as a second monitor"; AppUserModelID: "Splitframe.Host"
Name: "{autodesktop}\Splitframe"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\splitframe_host.py"" --tray --show"; WorkingDir: "{app}"; IconFilename: "{app}\Splitframe.ico"; Tasks: desktopicon
Name: "{autostartup}\Splitframe"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\splitframe_host.py"" --tray"; WorkingDir: "{app}"; IconFilename: "{app}\Splitframe.ico"; Tasks: autostart

[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup\system.ps1"" -Install"; StatusMsg: "Adding the virtual monitor and firewall rules..."; Flags: runhidden waituntilterminated
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\splitframe_host.py"" --tray --show"; WorkingDir: "{app}"; Description: "Start Splitframe now"; Flags: postinstall nowait skipifsilent runasoriginaluser

[UninstallRun]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup\system.ps1"" -Uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "SplitframeSystem"

[UninstallDelete]
Type: files; Name: "{app}\setup.log"
; The log and options of the user who uninstalls (other users' copies stay; they're small).
Type: filesandordirs; Name: "{localappdata}\Splitframe"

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

const
  // Splitframe was called UltraDisplay before 0.5.1, with this setup ID.
  OldUninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8C1D7A52-5E3B-4C61-9A3E-2F7B6D0E9A11}_is1';

// Remove UltraDisplay (the old name) first, so the PC doesn't run both. Its options file is kept.
procedure RemoveUltraDisplay;
var
  Uninstaller, OldOptions, NewOptions: String;
  ResultCode, Waited: Integer;
begin
  if not RegQueryStringValue(HKLM64, OldUninstallKey, 'UninstallString', Uninstaller) then
    exit;
  Log('Removing UltraDisplay, Splitframe''s old name: ' + Uninstaller);
  OldOptions := ExpandConstant('{localappdata}\UltraDisplay\options.txt');
  NewOptions := ExpandConstant('{localappdata}\Splitframe\options.txt');
  if FileExists(OldOptions) and not FileExists(NewOptions) then
  begin
    ForceDirectories(ExtractFileDir(NewOptions));
    FileCopy(OldOptions, NewOptions, False);
  end;
  Exec(RemoveQuotes(Uninstaller), '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE,
    ewWaitUntilTerminated, ResultCode);
  // The uninstaller hands over to a copy of itself and returns early: wait until it has finished.
  Waited := 0;
  while RegKeyExists(HKLM64, OldUninstallKey) and (Waited < 180) do
  begin
    Sleep(1000);
    Waited := Waited + 1;
  end;
  Log('UltraDisplay removed after ' + IntToStr(Waited) + ' s.');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  RemoveUltraDisplay;
  StopHost;
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    StopHost;
    // Stopped with a tablet connected, it couldn't put back what closing the laptop's lid does.
    if FileExists(ExpandConstant('{localappdata}\Splitframe\lid.json')) then
      Exec(ExpandConstant('{app}\python\python.exe'), '"' + ExpandConstant('{app}\splitframe_power.py') +
        '" --put-back "' + ExpandConstant('{localappdata}\Splitframe') + '"', '', SW_HIDE,
        ewWaitUntilTerminated, ResultCode);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  SetupLog: AnsiString;
begin
  // Tell the user if the driver couldn't be installed: the app still works, but mirrors the main screen.
  if (CurStep = ssPostInstall) and LoadStringFromFile(ExpandConstant('{app}\setup.log'), SetupLog) then
    if Pos('Couldn''t install the Virtual Display Driver', SetupLog) > 0 then
      SuppressibleMsgBox('The virtual monitor (Virtual Display Driver) couldn''t be installed, so Splitframe ' +
        'will mirror your main screen instead of extending it.' + #13#10#13#10 +
        'Details are in ' + ExpandConstant('{app}\setup.log') + '.', mbInformation, MB_OK, IDOK);
end;
