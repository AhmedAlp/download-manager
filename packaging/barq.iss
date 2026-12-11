; Inno Setup script for Barq. Built by .github/workflows/build.yml
#define AppVersion GetEnv("DLM_VERSION")
#if AppVersion == ""
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{6E3F2A41-7C1B-4D57-9B8E-2F0C5D9A1E77}
AppName=Barq Download Manager
AppVersion={#AppVersion}
AppPublisher=Barq
DefaultDirName={autopf}\Barq
DefaultGroupName=Barq
UninstallDisplayIcon={app}\Barq.exe
OutputDir=..\dist
OutputBaseFilename=Barq-Setup-{#AppVersion}
SetupIconFile=barq.ico
WizardImageFile=wizard-large.bmp
WizardSmallImageFile=wizard-small.bmp
AppPublisherURL=https://github.com/AhmedAlp/download-manager
VersionInfoProductName=Barq Download Manager
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline dialog
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "autostart"; Description: "Start Barq when Windows starts"; GroupDescription: "Startup:"; Flags: unchecked
Name: "torrents"; Description: "Open magnet links and .torrent files with Barq"; GroupDescription: "Torrents:"

[Files]
Source: "..\dist\Barq\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\dist\extension-chromium\*"; DestDir: "{app}\extension\chromium"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\dist\barq-firefox.xpi"; DestDir: "{app}\extension"; Flags: ignoreversion
Source: "..\extension\README.md"; DestDir: "{app}\extension"; DestName: "How to install the browser extension.txt"; Flags: ignoreversion

[Icons]
Name: "{group}\Barq Download Manager"; Filename: "{app}\Barq.exe"
Name: "{group}\Browser extension folder"; Filename: "{app}\extension"
Name: "{group}\Uninstall Barq"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Barq Download Manager"; Filename: "{app}\Barq.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\magnet"; ValueType: string; ValueName: ""; ValueData: "URL:Magnet link"; Flags: uninsdeletekey; Tasks: torrents
Root: HKCU; Subkey: "Software\Classes\magnet"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""; Tasks: torrents
Root: HKCU; Subkey: "Software\Classes\magnet\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\Barq.exe,0"; Tasks: torrents
Root: HKCU; Subkey: "Software\Classes\magnet\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Barq.exe"" ""%1"""; Tasks: torrents
Root: HKCU; Subkey: "Software\Classes\.torrent"; ValueType: string; ValueName: ""; ValueData: "Barq.torrent"; Flags: uninsdeletevalue; Tasks: torrents
Root: HKCU; Subkey: "Software\Classes\Barq.torrent"; ValueType: string; ValueName: ""; ValueData: "Torrent file"; Flags: uninsdeletekey; Tasks: torrents
Root: HKCU; Subkey: "Software\Classes\Barq.torrent\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\Barq.exe,0"; Tasks: torrents
Root: HKCU; Subkey: "Software\Classes\Barq.torrent\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Barq.exe"" ""%1"""; Tasks: torrents
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Barq"; ValueData: """{app}\Barq.exe"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\Barq.exe"; Description: "Start Barq now"; Flags: nowait postinstall skipifsilent
; Updates from inside Barq run silently: start Barq again when they finish.
Filename: "{app}\Barq.exe"; Flags: nowait; Check: WizardSilent

[Code]
// Barq starts this installer and then quits. Wait until Barq.exe is really closed (it can take a
// few seconds to pause downloads and save), otherwise Windows keeps the old files in place.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Exe: String;
  I: Integer;
  F: TFileStream;
begin
  Result := '';
  Exe := ExpandConstant('{app}\Barq.exe');
  for I := 1 to 120 do
  begin
    if not FileExists(Exe) then
      Exit;
    try
      F := TFileStream.Create(Exe, fmOpenReadWrite or fmShareExclusive);
      F.Free;
      Exit;
    except
      Log('Barq.exe is still in use, waiting...');
      Sleep(500);
    end;
  end;
end;
; After a silent self-update, start Barq again.
Filename: "{app}\Barq.exe"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "taskkill.exe"; Parameters: "/IM Barq.exe /F"; Flags: runhidden; RunOnceId: "KillBarq"
