; Instalador do AI Dungeon Classic (Inno Setup 6).
; Gerado pelo build.bat: ISCC /DAppVersion=x.y.z packaging\installer.iss
; Instala só para o usuário atual (sem pedir administrador), em
; %LOCALAPPDATA%\Programs\AI Dungeon Classic, com o Ollama embutido se
; build\ollama existir.

#define AppName "AI Dungeon Classic"
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppExe AppName + ".exe"
#define Root AddBackslash(SourcePath) + ".."

[Setup]
AppId={{8F2D3C1A-5B7E-4E2A-9C61-2A1F0D7B9E44}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#Root}\dist\installer
OutputBaseFilename=AIDungeonClassic-Setup-{#AppVersion}
SetupIconFile={#Root}\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#Root}\dist\{#AppName}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
#if FileExists(Root + "\build\ollama\ollama.exe")
; Ollama embutido (CPU + Vulkan). Licença MIT, em ollama\lib\ollama\*LICENSE.
Source: "{#Root}\build\ollama\*"; DestDir: "{app}\ollama"; Flags: recursesubdirs ignoreversion
#endif

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Messages]
brazilianportuguese.FinishedLabel=O {#AppName} foi instalado.%n%nSuas aventuras ficam em %APPDATA%\{#AppName}\saves e não são apagadas se você desinstalar. Os modelos ficam na pasta do Ollama.
