; The Windows installer. Built by build.py, which passes in the version.
; Installs for the current person only, so it never asks for an administrator. Data is kept in
; %LOCALAPPDATA%\Wealthwright, which installing, updating and uninstalling leave alone.

[Setup]
AppId={{6E0B4C1B-3C1D-4C7E-9B57-2A7C4F0D9E31}
AppName=Wealthwright
AppVersion={#Version}
AppVerName=Wealthwright {#Version}
DefaultDirName={localappdata}\Programs\Wealthwright
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=Wealthwright-Setup-{#Version}
SetupIconFile=..\dist\Wealthwright\wealthwright.ico
UninstallDisplayIcon={app}\wealthwright.ico
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=no
; Wealthwright starts its own installer to update itself; never two at once.
SetupMutex=WealthwrightSetup

[Tasks]
Name: desktop; Description: "Put a shortcut on the desktop"

[InstallDelete]
; An update replaces the whole program, so files a new version dropped don't linger.
Type: files; Name: "{app}\*.py"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\static"
Type: filesandordirs; Name: "{app}\cards"
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "..\dist\Wealthwright\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Wealthwright"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\wealthwright.ico"
Name: "{autoprograms}\Wealthwright demo"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app.py"" --demo"; WorkingDir: "{app}"; IconFilename: "{app}\wealthwright.ico"; Comment: "A made-up household, to look around or show someone"
Name: "{autodesktop}\Wealthwright"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\wealthwright.ico"; Tasks: desktop

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; Description: "Open Wealthwright"; Flags: postinstall nowait skipifsilent
; Started by Wealthwright to update itself (updates.py): /UPDATE=1 opens it again with no new tab, 2 with one, 0 not at all.
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app.py"" --no-browser --updated"; WorkingDir: "{app}"; Flags: nowait; Check: UpdateOpens('1')
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app.py"" --updated"; WorkingDir: "{app}"; Flags: nowait; Check: UpdateOpens('2')

[UninstallRun]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app.py"" --remove"; WorkingDir: "{app}"; RunOnceId: "Remove"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\python"

[Code]
function UpdateOpens(How: String): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|none}') = How;
end;

// Close the running copy first, so an update can replace its files.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  // Started by Wealthwright itself: give it a moment to finish closing.
  if ExpandConstant('{param:UPDATE|none}') <> 'none' then
    Sleep(3000);
  if FileExists(ExpandConstant('{app}\python\pythonw.exe')) then
    Exec(ExpandConstant('{app}\python\pythonw.exe'), '"' + ExpandConstant('{app}\app.py') + '" --quit', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    MsgBox('Wealthwright is removed. Your data is still in ' + ExpandConstant('{localappdata}\Wealthwright') + '. Delete that folder if you no longer want it.', mbInformation, MB_OK);
end;
