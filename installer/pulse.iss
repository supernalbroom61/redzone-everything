; Pulse Setup.exe: installs Pulse for this Windows user (no admin, no Python to install).
; Built by installer\build.ps1, which fills installer\build\app first.
#define AppVer GetEnv("PULSE_VERSION")
#if AppVer == ""
  #define AppVer "0.1"
#endif

[Setup]
AppId={{6B7C2F4E-5D1A-4C8E-9F3B-2A7E1D0C9B84}
AppName=Pulse
AppVersion={#AppVer}
AppPublisher=Pulse
DefaultDirName={localappdata}\Programs\Pulse
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=Pulse-Setup
SetupIconFile=pulse.ico
UninstallDisplayIcon={app}\pulse.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no

[Messages]
WelcomeLabel2=Pulse puts the best game on your TV and replays the big plays you missed.%n%nIt installs in about a minute, runs quietly in the background, and you control it from your phone.
FinishedLabel=Pulse is running. A page opens in your browser with a code to scan with your phone.%n%nIf Windows asks whether to allow Python on your network, tick Private networks and click Allow, so your phone can reach Pulse.

[Tasks]
Name: startup; Description: "Start Pulse when Windows starts (recommended)"

[Files]
Source: "build\app\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "launch.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "stop.ps1"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Pulse"; Filename: "powershell.exe"; Parameters: "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""{app}\launch.ps1"""; WorkingDir: "{app}"; IconFilename: "{app}\pulse.ico"; Comment: "Start Pulse and show the phone address"
Name: "{userprograms}\Stop Pulse"; Filename: "powershell.exe"; Parameters: "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""{app}\stop.ps1"""; WorkingDir: "{app}"; IconFilename: "{app}\pulse.ico"
Name: "{userstartup}\Pulse"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m redzone"; WorkingDir: "{app}"; IconFilename: "{app}\pulse.ico"; Tasks: startup

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""{app}\launch.ps1"""; Flags: runhidden nowait

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\stop.ps1"""; Flags: runhidden; RunOnceId: "StopPulse"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\redzone"

[Code]
// An update: stop the running Pulse first, so its files can be replaced. Your settings (the data folder) stay.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer;
begin
  if FileExists(ExpandConstant('{app}\stop.ps1')) then
    Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\stop.ps1') + '"',
         '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;
