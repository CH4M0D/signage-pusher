; Inno Setup script for Signage Pusher. Built by build.py (needs Inno Setup 6):
;   ISCC /DAppVersion=0.2.0 installer\SignagePusher.iss
;
; The app folder (dist\SignagePusher) already carries everything it needs to run:
; Python and Qt, the Microsoft C++ runtime, adb (platform-tools), scrcpy (live view)
; and SignagePlayer.apk. FFmpeg (ffprobe, for the optional video format check) is
; offered as a download through winget.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Signage Pusher"
#define AppExe "SignagePusher.exe"
#define Root ".."

[Setup]
AppId={{0A8E4D85-7D53-4FF3-9A39-AFD0D235509A}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Signage Pusher
AppPublisherURL=https://github.com/CH4M0D/signage-pusher
AppSupportURL=https://github.com/CH4M0D/signage-pusher/issues
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Installs for the current user without admin rights; the user can choose "all users" instead.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#Root}\dist
OutputBaseFilename=SignagePusher-Setup-{#AppVersion}
SetupIconFile={#Root}\build_pyinstaller\SignagePusher.ico
WizardSmallImageFile={#Root}\build_pyinstaller\wizard-small.bmp
WizardImageFile={#Root}\build_pyinstaller\wizard-large.bmp
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "ffmpeg"; Description: "Install &FFmpeg to check video formats when adding files (downloads about 100 MB with winget)"; GroupDescription: "Optional tools:"; Check: WingetAvailable and not FfprobeInstalled

[Files]
Source: "{#Root}\dist\SignagePusher\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{code:WingetPath}"; Parameters: "install --id Gyan.FFmpeg -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity"; StatusMsg: "Installing FFmpeg with winget (this can take a few minutes)..."; Flags: runhidden waituntilterminated; Tasks: ffmpeg
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Stop the bundled adb server so its files can be removed.
Filename: "{app}\platform-tools\adb.exe"; Parameters: "kill-server"; Flags: runhidden waituntilterminated skipifdoesntexist; RunOnceId: "StopAdb"

[Code]
function WingetPath(Param: String): String;
begin
  Result := ExpandConstant('{localappdata}\Microsoft\WindowsApps\winget.exe');
end;

function WingetAvailable: Boolean;
begin
  Result := FileExists(WingetPath(''));
end;

function FfprobeInstalled: Boolean;
var
  Code: Integer;
begin
  Result := Exec(ExpandConstant('{cmd}'), '/c where ffprobe >nul 2>nul', '', SW_HIDE, ewWaitUntilTerminated, Code)
            and (Code = 0);
  if not Result then
    Result := FileExists(ExpandConstant('{localappdata}\Microsoft\WinGet\Links\ffprobe.exe'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{localappdata}\SignagePusher');
    if DirExists(Data) and not UninstallSilent then
      if MsgBox('Also delete your screen list, settings and logs?' + #13#10 + #13#10 + Data,
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;
