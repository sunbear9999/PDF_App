; Papyrus for Windows (Inno Setup 6.3 or later). Build from the repository root:
;   pyinstaller --clean --noconfirm main.spec
;   iscc /DAppVersion=0.9.0 release\windows\papyrus.iss      -> dist\installer\PapyrusSetup-0.9.0.exe
; Installs for the current user, so no administrator rights are needed. It installs Papyrus only:
; models, OCR and voices are added in the app, under Settings, AI Setup.

#ifndef AppVersion
  #error Pass the version: /DAppVersion=x.y.z (from core/version.py)
#endif
#define AppName "Papyrus"
#define Source "https://github.com/sunbear9999/PDF_App"

[Setup]
; Never change AppId: Windows uses it to recognize an upgrade.
AppId={{7E0B7B0E-5C1B-4E0C-9B63-0A6B1B9C5D21}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Papyrus contributors
AppPublisherURL={#Source}
AppSupportURL={#Source}/issues
DefaultDirName={autopf}\Papyrus
DefaultGroupName=Papyrus
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
LicenseFile=..\..\LICENSE
SetupIconFile=..\..\build\main\papyrus.ico
UninstallDisplayIcon={app}\Papyrus.exe
UninstallDisplayName={#AppName} {#AppVersion}
OutputDir=..\..\dist\installer
OutputBaseFilename=PapyrusSetup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Files of the previous version, so removed modules do not stay behind. User data is never kept here.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\Papyrus\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Papyrus"; Filename: "{app}\Papyrus.exe"; AppUserModelID: "Papyrus.ResearchAssistant"
Name: "{autodesktop}\Papyrus"; Filename: "{app}\Papyrus.exe"; Tasks: desktopicon; AppUserModelID: "Papyrus.ResearchAssistant"

[Registry]
; Double-clicking a project opens it in Papyrus (project_to_open in main.py). HKA is this user, or everyone when installed for all.
Root: HKA; Subkey: "Software\Classes\.pdfproj"; ValueType: string; ValueData: "Papyrus.Project"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.pdfproj\OpenWithProgids"; ValueType: string; ValueName: "Papyrus.Project"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Papyrus.Project"; ValueType: string; ValueData: "Papyrus project"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Papyrus.Project\DefaultIcon"; ValueType: string; ValueData: "{app}\Papyrus.exe,0"
Root: HKA; Subkey: "Software\Classes\Papyrus.Project\shell\open\command"; ValueType: string; ValueData: """{app}\Papyrus.exe"" ""%1"""

[Run]
Filename: "{app}\Papyrus.exe"; Description: "{cm:LaunchProgram,Papyrus}"; Flags: nowait postinstall skipifsilent

[Code]
function DataFolder(): String;
begin
  Result := ExpandConstant('{localappdata}\Papyrus Research');
end;

{ Uninstalling keeps settings, models and logs unless the user says otherwise. "No" is the default,
  and a silent uninstall always keeps them. Projects live where the user saved them: never touched. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent()) and DirExists(DataFolder()) then
    if MsgBox('Papyrus was removed. Your projects and documents are untouched.' + #13#10#13#10 +
              'Do you also want to delete its settings, downloaded models, installed plugins, prompts, blueprints and logs?' + #13#10 +
              DataFolder(), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(DataFolder(), True, True, True);
end;
