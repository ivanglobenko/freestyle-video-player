; Per-user offline install. Library/settings live outside {app} and survive removal.
#ifndef AppVersion
  #error AppVersion is required
#endif
#ifndef BundleDir
  #error BundleDir is required
#endif
#ifndef VariantSuffix
  #define VariantSuffix ""
#endif
#ifndef OutputDir
  #error OutputDir is required
#endif
[Setup]
AppId={{70511E45-A64A-4807-9B4E-A4D313844B9F}
AppName=Freestyle Video Player
AppVersion={#AppVersion}
LicenseFile=..\..\LICENSE
DefaultDirName={localappdata}\Programs\FreestyleVideoPlayer
DefaultGroupName=Freestyle Video Player
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.19041
OutputDir={#OutputDir}
OutputBaseFilename=FreestyleVideoPlayer-{#AppVersion}-windows-x64{#VariantSuffix}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\icons\freestyle-icon.ico
UninstallDisplayIcon={app}\FreestyleVideoPlayer.exe
CloseApplications=yes
CloseApplicationsFilter=FreestyleVideoPlayer.exe
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Freestyle Video Player"; Filename: "{app}\FreestyleVideoPlayer.exe"; IconFilename: "{app}\FreestyleVideoPlayer.exe"
Name: "{autodesktop}\Freestyle Video Player"; Filename: "{app}\FreestyleVideoPlayer.exe"; IconFilename: "{app}\FreestyleVideoPlayer.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\FreestyleVideoPlayer.exe"; Description: "{cm:LaunchProgram,Freestyle Video Player}"; Flags: nowait postinstall skipifsilent
