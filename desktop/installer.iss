#ifndef BundleDir
  #error BundleDir is required
#endif
#ifndef AppVersion
  #define AppVersion "1.2.0"
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif
[Setup]
AppId={{9D8DF6C1-51D0-4514-9491-78A4A6C75B19}
AppName=Doc-Ver
AppVersion={#AppVersion}
AppPublisher=Doc-Ver
DefaultDirName={localappdata}\Programs\Doc-Ver
DefaultGroupName=Doc-Ver
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=Doc-Ver-Setup
SetupIconFile={#SourcePath}docver.ico
UninstallDisplayIcon={app}\Doc-Ver.exe
WizardStyle=modern
DisableWelcomePage=no
DisableDirPage=no
DisableProgramGroupPage=yes
DisableReadyPage=no
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
AppMutex=DocVerDesktop

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
Name: "startmenu"; Description: "Create a Start Menu shortcut"; Flags: checkedonce

[Files]
; Defense in depth for onedir builds; the spec and driver also check onefile payloads.
Source: "{#BundleDir}\*"; DestDir: "{app}"; Excludes: "icuuc.dll,icuuc74.dll,icudt74.dll,icuin74.dll,libgcc_s_seh-1.dll,libstdc++-6.dll"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userdesktop}\Doc-Ver"; Filename: "{app}\Doc-Ver.exe"; Tasks: desktopicon
Name: "{userprograms}\Doc-Ver\Doc-Ver"; Filename: "{app}\Doc-Ver.exe"; Tasks: startmenu
Name: "{userprograms}\Doc-Ver\Uninstall Doc-Ver"; Filename: "{uninstallexe}"; Tasks: startmenu

[Registry]
Root: HKCU; Subkey: "Software\Classes\docver"; ValueType: string; ValueData: "URL:Doc-Ver"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\docver"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\docver\shell\open\command"; ValueType: string; ValueData: """{app}\Doc-Ver.exe"" ""%1"""

[Run]
Filename: "{app}\Doc-Ver.exe"; Description: "Launch Doc-Ver"; Flags: nowait postinstall skipifsilent

; No data-folder or repository deletion, including during uninstallation.
