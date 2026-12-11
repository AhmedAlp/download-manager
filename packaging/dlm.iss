; Inno Setup script for DLM. Built by .github/workflows/build.yml
#define AppVersion GetEnv("DLM_VERSION")
#if AppVersion == ""
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{6E3F2A41-7C1B-4D57-9B8E-2F0C5D9A1E77}
AppName=DLM Download Manager
AppVersion={#AppVersion}
AppPublisher=DLM
DefaultDirName={autopf}\DLM
DefaultGroupName=DLM
UninstallDisplayIcon={app}\DLM.exe
OutputDir=..\dist
OutputBaseFilename=DLM-Setup-{#AppVersion}
SetupIconFile=dlm.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "autostart"; Description: "Start DLM when Windows starts"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "..\dist\DLM\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\dist\extension-chromium\*"; DestDir: "{app}\extension\chromium"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\dist\dlm-firefox.xpi"; DestDir: "{app}\extension"; Flags: ignoreversion
Source: "..\extension\README.md"; DestDir: "{app}\extension"; DestName: "How to install the browser extension.txt"; Flags: ignoreversion

[Icons]
Name: "{group}\DLM Download Manager"; Filename: "{app}\DLM.exe"
Name: "{group}\Browser extension folder"; Filename: "{app}\extension"
Name: "{group}\Uninstall DLM"; Filename: "{uninstallexe}"
Name: "{autodesktop}\DLM Download Manager"; Filename: "{app}\DLM.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "DLM"; ValueData: """{app}\DLM.exe"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\DLM.exe"; Description: "Start DLM now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "taskkill.exe"; Parameters: "/IM DLM.exe /F"; Flags: runhidden; RunOnceId: "KillDLM"
