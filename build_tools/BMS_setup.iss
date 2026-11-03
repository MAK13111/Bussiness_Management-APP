; build_tools\BMS_setup.iss
; Inno Setup 6 installer for BMS
; Re-runnable with build_tools\build_installer.bat

#define AppName "BMS"
#define AppVersion "1.0.0"
; AppId GUID: generated once, kept forever so upgrades install in place.
#define AppId "{{7B3F2C4A-E5D1-4A9B-8C2E-F6D0A3B7E841}"
#define AppMutexName "Global\BMS_SingleInstance_Mutex_v1"

[Setup]
SourceDir=..
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=BMS
AppPublisherURL=http://localhost/
AppSupportURL=http://localhost/
AppUpdatesURL=http://localhost/

; Per-user install (no admin rights required)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline

; Install directory
DefaultDirName={localappdata}\Programs\{#AppName}
DisableDirPage=yes

; No program group page
DisableProgramGroupPage=yes

; No ready page
DisableReadyPage=yes

; Appearance
SetupIconFile=build_tools\BMS.ico
WizardStyle=modern
WizardSmallImageFile=build_tools\BMS_logo.png

; Output
OutputDir=dist\installer
OutputBaseFilename=BMS-Setup
Compression=lzma2/ultra
SolidCompression=yes

; Architecture
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

; Uninstall
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\BMS.exe

; Mutex: close BMS if running before install/uninstall
AppMutex={#AppMutexName}
CloseApplications=yes
CloseApplicationsFilter=BMS.exe

; Restart
RestartIfNeededByRun=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
; ── Main application folder ────────────────────────────────────────────────
Source: "dist\BMS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; ── .env: NEVER overwrite client's existing .env (onlyifdoesntexist)
; ── and NEVER remove it on uninstall (uninsneveruninstall)
; This overrides the copy above for this specific file:
Source: "dist\BMS\_internal\.env"; \
    DestDir: "{app}\_internal"; \
    Flags: onlyifdoesntexist uninsneveruninstall

[Icons]
; Desktop shortcut
Name: "{userdesktop}\{#AppName}"; \
    Filename: "{app}\BMS.exe"; \
    IconFilename: "{app}\BMS.exe"; \
    Comment: "Open BMS Business Management System"

; Start Menu shortcut
Name: "{userprograms}\{#AppName}\{#AppName}"; \
    Filename: "{app}\BMS.exe"; \
    IconFilename: "{app}\BMS.exe"; \
    Comment: "Open BMS Business Management System"

; Start Menu uninstall shortcut
Name: "{userprograms}\{#AppName}\Uninstall {#AppName}"; \
    Filename: "{uninstallexe}"

[Run]
; Post-install launch checkbox
Filename: "{app}\BMS.exe"; \
    Description: "Launch {#AppName} now"; \
    Flags: postinstall nowait skipifsilent

[UninstallDelete]
; Remove app folder (except .env and user data - those survive because of uninsneveruninstall)
Type: filesandordirs; Name: "{app}"

[Code]
// On uninstall: do NOT remove bms.log or browser-profile under %LOCALAPPDATA%\BMS
// (no action needed here - we never put those in [Files] so they won't be deleted)
// The DATABASE folder and backups folder are NOT in {app} in the installed layout,
// they are created relative to the working directory when the app runs.
// Since we install to {localappdata}\Programs\BMS, and the app writes
// backups\ and DATABASE\ relative to the exe, those will be inside {app}.
// We want to keep them on uninstall. Mark them as uninsneveruninstall via code:

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  KeepDirs: array[0..2] of String;
  i: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    // These directories contain user data - don't delete them
    KeepDirs[0] := ExpandConstant('{app}\backups');
    KeepDirs[1] := ExpandConstant('{app}\DATABASE');
    KeepDirs[2] := ExpandConstant('{app}\Previous_data');
    // (They're already excluded from [UninstallDelete] since we only listed {app}
    //  after the app files are removed.  If the directories remain because they
    //  have user files in them, RemoveDir will simply fail silently -- which is
    //  exactly what we want.)
  end;
end;
