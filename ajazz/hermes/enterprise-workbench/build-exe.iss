; Compile with Inno Setup 7 x64. DesktopDir is the complete unpacked employee
; Electron build. PayloadArchive contains one agent-payload directory at its root.
; Keep the precompressed runtime separate while iterating on desktop login.
#ifndef DesktopDir
  #error Pass /DDesktopDir=<unpacked employee Electron directory>
#endif
#ifndef PayloadArchive
  #error Pass /DPayloadArchive=<verified agent-payload.7z>
#endif
#ifndef PackageVersion
  #error Pass /DPackageVersion=<four-part numeric version>
#endif
#ifndef PayloadSize
  #error Pass /DPayloadSize=<uncompressed runtime size in bytes>
#endif

[Setup]
AppId=AJAZZ.EmployeeWorkbench.Desktop
AppName=AJAZZ AI 工作台
AppPublisher=AJAZZ
AppVersion={#PackageVersion}
VersionInfoVersion={#PackageVersion}
VersionInfoDescription=AJAZZ AI 工作台
DefaultDirName={localappdata}\Programs\AJAZZ AI Workbench
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
SetupArchitecture=x64
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22621
SetupIconFile={#DesktopDir}\resources\icon.ico
UninstallDisplayIcon={app}\AJAZZWorkbench.exe
OutputBaseFilename=AJAZZ-AI-Workbench-{#PackageVersion}-x64-Setup
Compression=lzma2/fast
SolidCompression=no
ArchiveExtraction=enhanced/nopassword
WizardStyle=modern

[Languages]
Name: "zhCN"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
; Inno's recursive wildcard skips Windows Hidden files. Include both builder-owned
; markers explicitly so a signed installer yields the exact unpacked ASAR tree.
Source: "{#DesktopDir}\*"; DestDir: "{app}"; Excludes: "\resources\agent-payload\*,.hermes-product"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#DesktopDir}\resources\app.asar.unpacked\dist\.hermes-product"; DestDir: "{app}\resources\app.asar.unpacked\dist"; Attribs: hidden; Flags: ignoreversion
Source: "{#DesktopDir}\resources\app.asar.unpacked\dist\node_modules\.hermes-product"; DestDir: "{app}\resources\app.asar.unpacked\dist\node_modules"; Attribs: hidden; Flags: ignoreversion
Source: "{#PayloadArchive}"; DestDir: "{tmp}"; DestName: "agent.7z"; Flags: ignoreversion nocompression deleteafterinstall
Source: "{tmp}\agent.7z"; DestDir: "{app}\resources"; ExternalSize: {#PayloadSize}; Flags: external extractarchive ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\AJAZZ AI 工作台"; Filename: "{app}\AJAZZWorkbench.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\AJAZZ AI 工作台"; Filename: "{app}\AJAZZWorkbench.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\AJAZZWorkbench.exe"; Description: "{cm:LaunchProgram,AJAZZ AI 工作台}"; Flags: postinstall nowait skipifsilent
