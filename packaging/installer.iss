; Makes the setup program with Inno Setup. Run packaging\build.py, not this file.
#define Name "Congenial Doodle"

[Setup]
; Never change this: it's how a new version finds the one to replace.
AppId={{6F0B7C1E-3A57-4D0C-9E0B-8D2C64F1A9D3}
AppName={#Name}
AppVersion={#Version}
AppVerName={#Name} {#Version}
AppPublisher=zusamstone
AppPublisherURL=https://github.com/zusamstone/congenial-doodle
; Installs for this person only, so Windows doesn't ask for an administrator.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#Name}
DisableProgramGroupPage=yes
DisableDirPage=auto
AppMutex=CongenialDoodleIsRunning
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
VersionInfoVersion={#Version}
VersionInfoDescription={#Name} Setup
VersionInfoProductName={#Name}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#Name}.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=Congenial-Doodle-Setup

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"

[InstallDelete]
; Files of an older version could clash with the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\{#Name}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\{#Name}.exe"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\{#Name}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#Name}.exe"; Description: "{cm:LaunchProgram,{#Name}}"; Flags: nowait postinstall skipifsilent

; Chats and models stay in %LOCALAPPDATA%\Congenial Doodle after an uninstall.
