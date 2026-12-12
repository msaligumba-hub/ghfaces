; GH Faces installer (built automatically by GitHub Actions)
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppName "GH Faces"
#define MyAppExe "GH Faces.exe"

[Setup]
AppId={{4E1B7C2A-9D35-4F0B-A6E2-3C8D51F7B904}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=Mark Saligumba
AppPublisherURL=https://github.com/msaligumba-hub/ghfaces
DefaultDirName={localappdata}\Programs\GH Faces
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=GHFaces-Setup-{#MyAppVersion}
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; old program files are replaced on update; your names and faces live elsewhere and are kept
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\GH Faces\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "Open GH Faces now"; Flags: postinstall nowait

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
