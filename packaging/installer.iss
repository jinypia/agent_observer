; Inno Setup script for Agent Observer.
;
; Per-user install by design: no administrator rights required, which matters on
; locked-down corporate machines. Installs under %LOCALAPPDATA%\Programs,
; registers a proper uninstaller (visible in Settings > Apps), and optionally
; starts with Windows -- which is the point of a tray app.
;
; Build:  ISCC.exe packaging\installer.iss
; Expects the PyInstaller output in dist\AgentObserver\ (see build.ps1).

#define AppName "Agent Observer"
; build.ps1 passes /DAppVersion=<observer/version.py> so the installer can never
; disagree with what the app reports about itself. The fallback below applies
; only when compiling this script by hand.
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppPublisher "jinypia"
#define AppURL "https://github.com/jinypia/agent_observer"
#define AppExeName "AgentObserver.exe"
#define CliExeName "agent-observer-cli.exe"

[Setup]
; Stable AppId: lets a new version upgrade in place instead of installing a
; second copy alongside the first.
AppId={{640C4735-3183-4D74-9062-11D9241EB4F9}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#AppVersion}

; --- no-admin, per-user installation ---
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayName={#AppName} {#AppVersion}
UninstallDisplayIcon={app}\{#AppExeName}

; --- output ---
OutputDir=..\dist\installer
OutputBaseFilename=AgentObserver-{#AppVersion}-setup
SetupIconFile=..\assets\app.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; MIT -- short enough that showing it costs the user nothing.
LicenseFile=..\LICENSE

; The app holds a single-instance lock and a tray icon, so a running copy must
; be closed before its files are replaced.
CloseApplications=yes
CloseApplicationsFilter=*.exe
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; \
    GroupDescription: "Additional shortcuts:"
Name: "startupicon"; \
    Description: "Start {#AppName} when I sign in (it lives in the taskbar strip \
and the notification area)"; \
    GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "..\dist\AgentObserver\*"; DestDir: "{app}"; \
    Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\USER_MANUAL.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autoprograms}\{#AppName} user manual"; Filename: "{app}\USER_MANUAL.md"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; \
    Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExeName}"; \
    Tasks: startupicon

[Run]
Filename: "{app}\{#AppExeName}"; \
    Description: "Launch {#AppName} now"; \
    Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Written at runtime, not by the installer: the parsed-session index and the
; settings file. Both are regenerable -- the index rebuilds in a few seconds and
; the settings fall back to defaults -- so the app leaves nothing behind.
Type: files; Name: "{localappdata}\agent_observer\index.db"
Type: files; Name: "{localappdata}\agent_observer\index.db-wal"
Type: files; Name: "{localappdata}\agent_observer\index.db-shm"
Type: files; Name: "{localappdata}\agent_observer\config.json"
Type: dirifempty; Name: "{localappdata}\agent_observer"

; NOTE: nothing here touches ~\.claude or ~\.codex. The app only ever reads
; those, and an uninstaller must never delete the user's agent history.
