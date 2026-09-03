#define MyAppName "人物自动对齐"
#define MyAppVersion "2.0.0"
#define MyAppPublisher "麦芽糖的羟基"
#define MyPluginFolder "PersonAlignPS-2.0.0"
#define MyPluginZip "PersonAlignPS-2.0.0-manual.zip"

[Setup]
AppId={{53D47F82-087A-4D07-A8A5-39E8A3F9A50E}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion=2.0.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} Photoshop 插件安装程序
VersionInfoProductName={#MyAppName}
VersionInfoCopyright=Copyright (C) 2026 {#MyAppPublisher}
DefaultDirName={commonappdata}\MaltoseHydroxyl\PersonAlignPS
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=output
OutputBaseFilename=PersonAlignPS-{#MyAppVersion}-Setup
SetupIconFile=assets\person-align.ico
UninstallDisplayIcon={app}\person-align.ico
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no
UsePreviousAppDir=yes
UsePreviousTasks=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "lang\ChineseSimplified.isl"

[Files]
Source: "dist\PersonAlignService\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "assets\person-align.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\release\{#MyPluginZip}"; DestDir: "{tmp}"; DestName: "{#MyPluginZip}"; Flags: deleteafterinstall
Source: "..\README.md"; DestDir: "{app}"; DestName: "README.md"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\multiperson\README.md"; DestDir: "{app}"; DestName: "MULTI-README.md"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
Type: filesandordirs; Name: "{code:GetPluginsDir}\PersonAlignPS-1.0.10"
Type: filesandordirs; Name: "{code:GetPluginsDir}\PersonAlignPS-1.1.0"
Type: filesandordirs; Name: "{code:GetPluginsDir}\PersonAlignPS-1.1.1"

[Icons]
Name: "{commondesktop}\人物自动对齐本地服务"; Filename: "{app}\PersonAlignService.exe"; WorkingDir: "{app}"; IconFilename: "{app}\person-align.ico"; Comment: "启动 Photoshop 人物自动对齐插件的本地服务"
Name: "{group}\人物自动对齐本地服务"; Filename: "{app}\PersonAlignService.exe"; WorkingDir: "{app}"; IconFilename: "{app}\person-align.ico"
Name: "{group}\使用说明"; Filename: "{app}\README.md"
Name: "{group}\卸载人物自动对齐"; Filename: "{uninstallexe}"

[Registry]
Root: HKLM; Subkey: "Software\麦芽糖的羟基\PersonAlignPS"; ValueType: string; ValueName: "PhotoshopDir"; ValueData: "{code:GetPhotoshopDir}"; Flags: uninsdeletekey
Root: HKLM; Subkey: "Software\麦芽糖的羟基\PersonAlignPS"; ValueType: string; ValueName: "PluginDir"; ValueData: "{code:GetPluginsDir}"

[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""$ErrorActionPreference='Stop'; $destination='{code:GetPluginsDir}'; New-Item -ItemType Directory -Force -Path $destination | Out-Null; Expand-Archive -LiteralPath '{tmp}\{#MyPluginZip}' -DestinationPath $destination -Force"""; StatusMsg: "正在安装 Photoshop 插件..."; Flags: runhidden waituntilterminated
Filename: "{app}\PersonAlignService.exe"; Description: "启动人物自动对齐本地服务"; Flags: postinstall nowait skipifsilent unchecked

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM PersonAlignService.exe"; Flags: runhidden waituntilterminated; RunOnceId: "StopPersonAlignService"
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""$base='{reg:HKLM\Software\麦芽糖的羟基\PersonAlignPS,PluginDir}'; if ($base) {{ $target=Join-Path $base '{#MyPluginFolder}'; if (Test-Path -LiteralPath $target) {{ Remove-Item -LiteralPath $target -Recurse -Force }} }}"""; Flags: runhidden waituntilterminated; RunOnceId: "RemovePersonAlignPlugin"

[Code]
var
  PhotoshopPage: TInputDirWizardPage;
  DetectedPhotoshopDir: string;

function FindPhotoshopInRegistryRoot(RootKey: Integer): string;
var
  BaseKey: string;
  Subkeys: TArrayOfString;
  DisplayName: string;
  InstallLocation: string;
  BestDisplayName: string;
  I: Integer;
begin
  Result := '';
  BestDisplayName := '';
  BaseKey := 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall';
  if not RegGetSubkeyNames(RootKey, BaseKey, Subkeys) then
    exit;

  for I := 0 to GetArrayLength(Subkeys) - 1 do
  begin
    DisplayName := '';
    InstallLocation := '';
    RegQueryStringValue(
      RootKey,
      BaseKey + '\' + Subkeys[I],
      'DisplayName',
      DisplayName
    );
    if Pos('Adobe Photoshop', DisplayName) = 1 then
    begin
      RegQueryStringValue(
        RootKey,
        BaseKey + '\' + Subkeys[I],
        'InstallLocation',
        InstallLocation
      );
      InstallLocation := RemoveBackslashUnlessRoot(InstallLocation);
      if FileExists(AddBackslash(InstallLocation) + 'Photoshop.exe') then
      begin
        if (BestDisplayName = '') or (CompareText(DisplayName, BestDisplayName) > 0) then
        begin
          BestDisplayName := DisplayName;
          Result := InstallLocation;
        end;
      end;
    end;
  end;
end;

function DetectPhotoshopDir(): string;
begin
  Result := FindPhotoshopInRegistryRoot(HKLM32);
  if Result = '' then
    Result := FindPhotoshopInRegistryRoot(HKLM64);
end;

procedure InitializeWizard();
begin
  DetectedPhotoshopDir := DetectPhotoshopDir();
  PhotoshopPage := CreateInputDirPage(
    wpSelectDir,
    '选择 Photoshop 安装目录',
    '插件将直接安装到 Photoshop 的 Plug-ins 文件夹',
    '安装程序已尝试自动识别 Photoshop。请确认下面的目录中包含 Photoshop.exe。',
    False,
    ''
  );
  PhotoshopPage.Add('Photoshop 安装目录：');
  PhotoshopPage.Values[0] := DetectedPhotoshopDir;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  PhotoshopExe: string;
begin
  Result := True;
  if CurPageID = PhotoshopPage.ID then
  begin
    PhotoshopExe := AddBackslash(PhotoshopPage.Values[0]) + 'Photoshop.exe';
    if not FileExists(PhotoshopExe) then
    begin
      MsgBox(
        '所选目录中没有找到 Photoshop.exe，请重新选择 Photoshop 安装目录。',
        mbError,
        MB_OK
      );
      Result := False;
    end;
  end;
end;

function GetPhotoshopDir(Param: string): string;
begin
  Result := PhotoshopPage.Values[0];
end;

function GetPluginsDir(Param: string): string;
begin
  Result := AddBackslash(PhotoshopPage.Values[0]) + 'Plug-ins';
end;

function PrepareToInstall(var NeedsRestart: Boolean): string;
var
  ResultCode: Integer;
begin
  Exec(
    ExpandConstant('{sys}\taskkill.exe'),
    '/F /IM PersonAlignService.exe',
    '',
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode
  );
  Result := '';
end;
