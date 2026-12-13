; Inno Setup 6 script for OMR Studio  (iscc installer.iss  ->  dist\OMRStudio-Setup.exe)
#define AppName "OMR Studio"
#define AppVersion "1.0.0"

[Setup]
AppId={{6C1E2C59-5B7A-4F7B-9B44-0D8E6A3C1F21}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=OMR Studio
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
OutputDir=dist
OutputBaseFilename=OMRStudio-Setup
SetupIconFile=assets\omrstudio.ico
UninstallDisplayIcon={app}\OMR Studio.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\OMR Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\OMR Studio.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\OMR Studio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\OMR Studio.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
