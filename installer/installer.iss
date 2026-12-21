; Inno Setup script for VaristorPro V3.1
; Compile with Inno Setup 6+: iscc installer\installer.iss
; Prerequisites: release\VaristorPro.exe and release\sounds\, release\docs\

#define MyAppName "VaristorPro 氧化锌压敏电阻 U1mA 智能测试系统"
#define MyAppVersion "3.1.0"
#define MyAppPublisher "VaristorPro"
#define MyAppExeName "VaristorPro.exe"

[Setup]
; Keep AppId stable across upgrades so Inno Setup automatically detects the previous install path.
AppId={{A7C2E9F1-4B58-4D2A-9C31-VARISTORPRO31}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\VaristorPro
DefaultGroupName={#MyAppName}
UsePreviousAppDir=yes
CloseApplications=yes
RestartApplications=yes
OutputDir=..\release\output
OutputBaseFilename=VaristorPro-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile=..\resources\app_icon.ico

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标:"

[Dirs]
; Create writable data dirs. Do NOT deploy calibration files here on upgrade.
Name: "{commonappdata}\U1mATester"
Name: "{commonappdata}\U1mATester\config"
Name: "{commonappdata}\U1mATester\calibration"
Name: "{commonappdata}\U1mATester\device"
Name: "{commonappdata}\U1mATester\logs"
Name: "{commonappdata}\U1mATester\backup"

[Files]
Source: "..\release\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\release\version.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\release\sounds\*"; DestDir: "{app}\sounds"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\release\docs\*"; DestDir: "{app}\docs"; Flags: ignoreversion recursesubdirs createallsubdirs
; Intentionally NO calibration\*.json here — upgrades must not overwrite device assets.

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 VaristorPro 测试系统"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Only remove program files under {app}. Keep ProgramData and Documents by default.
Type: filesandordirs; Name: "{app}\sounds"
Type: filesandordirs; Name: "{app}\docs"
