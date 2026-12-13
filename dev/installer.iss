; Teleloadzai's installer (roadmap step 6). Built by dev/build.py, never by hand:
; it passes AppName, AppVersion, AppRepo, SrcDir, OutDir, IconFile, SitesFile.
; Inno Setup 7 (jrsoftware.org). English only for now; French and Chinese
; come at the string freeze, with the app (Phase 2, step 4).
;
; Decisions it follows (CLAUDE.md): 5 + 17 the sites page installs only the
; programs those sites need, never blocks on one, Retry; 16 the setup and the
; zip hold the same app; 35 the uninstaller explains before deleting log-ins.

#ifndef AppName
  #error Run dev/build.py: it gives this script its values.
#endif

[Setup]
; Fixed forever: Windows knows a new version as an update of this app by it.
AppId={{6E0C3A39-B7CC-4B90-AB38-FC4910AA6063}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
AppPublisherURL=https://github.com/{#AppRepo}
AppSupportURL=https://github.com/{#AppRepo}/issues
; Per user, no administrator rights: the app writes bin\ and data\ beside
; itself, which Program Files would refuse.
PrivilegesRequired=lowest
DefaultDirName={userpf}\{#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
DefaultGroupName={#AppName}
; Setup and the uninstaller ask to close the app first (the app holds this
; mutex while it runs: teleloadzai/__main__.py, RUNNING_MUTEX).
AppMutex=Teleloadzai-app
CloseApplications=no
OutputDir={#OutDir}
OutputBaseFilename={#AppName}-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppName}.exe
UninstallDisplayName={#AppName}
WizardStyle=modern
WizardSmallImageFile={#SmallImage}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
english.SitesTitle=Which sites do you use?
english.SitesTop={#AppName} installs only the programs your sites need.
english.SitesHelp=Tick your sites. You can skip this: {#AppName} offers the right program when you paste a link from another site.
english.ToolsTitle=Installing the programs for your sites
english.ToolsTop=This needs the internet. It can take a few minutes.
english.ToolsStarting=Starting…
english.ToolsOf=Program %1 of %2
english.ToolsDied={#AppName} stopped answering while it installed the programs.
english.ToolsFailed=Some programs could not be installed:
english.ToolsRetry=Try again?%nIf you say No, you can install them later on the Programs page.
english.WebViewTitle=Installing Microsoft WebView2
english.WebViewTop={#AppName} shows its window with WebView2, a part of Windows made by Microsoft.
english.WebViewFailed={#AppName} needs Microsoft WebView2 to show its window, and it could not be installed (%1).%n%nGet it from Microsoft: https://developer.microsoft.com/microsoft-edge/webview2/
english.KeepData=Also delete your settings, your log-ins and your list of downloads?%n%nYes: they are deleted, and a new install starts empty.%nNo: they stay in %1, and a new install finds them.%n%nYour downloaded videos and music are not touched.
english.OpenApp=Open {#AppName}

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppName}.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppName}.exe"; Description: "{cm:OpenApp}"; Flags: nowait postinstall skipifsilent

[Code]
var
  SitesPage: TInputOptionWizardPage;
  SiteIds: TStringList;

#include SitesFile

{ ---- the sites page ---- }

procedure InitializeWizard;
var
  Given: String;
  I: Integer;
begin
  SiteIds := TStringList.Create;
  SitesPage := CreateInputOptionPage(wpSelectTasks, CustomMessage('SitesTitle'),
    CustomMessage('SitesTop'), CustomMessage('SitesHelp'), False, True);
  AddSites(SitesPage, SiteIds);
  { /SITES=youtube,tiktok ticks them (a silent install, or a test) }
  Given := ',' + Lowercase(ExpandConstant('{param:SITES|}')) + ',';
  for I := 0 to SiteIds.Count - 1 do
    if Pos(',' + SiteIds[I] + ',', Given) > 0 then
      SitesPage.Values[I] := True;
end;

{ An update of an installed Teleloadzai: its programs are already there,
  and more are added from the app (Programs, or a pasted link). }
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = SitesPage.ID) and RegKeyExists(HKCU,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6E0C3A39-B7CC-4B90-AB38-FC4910AA6063}_is1');
end;

function ChosenSites: String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to SiteIds.Count - 1 do
    if SitesPage.Values[I] then begin
      if Result <> '' then Result := Result + ',';
      Result := Result + SiteIds[I];
    end;
end;

{ ---- WebView2: Microsoft's own check (two registry keys) and installer ---- }

function WebViewVersion(Root: Integer; const Key: String): String;
begin
  if not RegQueryStringValue(Root, Key, 'pv', Result) then Result := '';
end;

function HasWebView: Boolean;
var
  V: String;
begin
  V := WebViewVersion(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');
  if (V = '') or (V = '0.0.0.0') then
    V := WebViewVersion(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');
  Result := (V <> '') and (V <> '0.0.0.0');
  Log('WebView2 version found: "' + V + '"');
end;

procedure InstallWebView;
var
  Page: TOutputProgressWizardPage;
  Code: Integer;
  Why: String;
begin
  Page := CreateOutputProgressPage(CustomMessage('WebViewTitle'), CustomMessage('WebViewTop'));
  Page.Show;
  Why := '';
  try
    try
      DownloadTemporaryFile('https://go.microsoft.com/fwlink/p/?LinkId=2124703',
        'MicrosoftEdgeWebview2Setup.exe', '', nil);
      if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '',
                  SW_HIDE, ewWaitUntilTerminated, Code) then
        Why := SysErrorMessage(Code)
      else if (Code <> 0) and not HasWebView then
        Why := 'code ' + IntToStr(Code);
    except
      Why := GetExceptionMessage;
    end;
  finally
    Page.Hide;
  end;
  if (Why <> '') or not HasWebView then begin
    if Why = '' then Why := 'not found after the install';
    Log('WebView2 not installed: ' + Why);
    SuppressibleMsgBox(FmtMessage(CustomMessage('WebViewFailed'), [Why]), mbError, MB_OK, IDOK);
  end;
end;

{ ---- the programs: Teleloadzai.exe --install-tools, read through its progress file ---- }

function Field(var S: String): String;
var
  P: Integer;
begin
  P := Pos(' ', S);
  if P = 0 then begin Result := S; S := ''; end
  else begin Result := Copy(S, 1, P - 1); S := Copy(S, P + 1, Length(S)); end;
end;

{ Runs the app's mode once. Returns the failures, one per line ('' = none). }
function InstallTools(const Sites: String): String;
var
  Page: TOutputProgressWizardPage;
  ProgressFile, Line, Rest, Kind, Alive, LastAlive: String;
  Lines: TArrayOfString;
  Code, I, Total, Index, Percent: Integer;
  Ended: Boolean;
  Quiet: Integer;
  Started: Boolean;
begin
  Result := '';
  ProgressFile := ExpandConstant('{tmp}\tools-progress.txt');
  DeleteFile(ProgressFile);
  Page := CreateOutputProgressPage(CustomMessage('ToolsTitle'), CustomMessage('ToolsTop'));
  Page.SetText(CustomMessage('ToolsStarting'), '');
  Page.SetProgress(0, 100);
  Page.Show;
  try
    if not Exec(ExpandConstant('{app}\{#AppName}.exe'),
                '--install-tools "' + Sites + '" --progress-file "' + ProgressFile + '"',
                ExpandConstant('{app}'), SW_HIDE, ewNoWait, Code) then begin
      Result := SysErrorMessage(Code);
      exit;
    end;
    Ended := False;
    LastAlive := '';
    Quiet := 0;
    Started := False;
    Total := 0;
    while not Ended do begin
      Sleep(250);
      Quiet := Quiet + 1;
      if LoadStringsFromLockedFile(ProgressFile, Lines) then begin
        Result := '';
        for I := 0 to GetArrayLength(Lines) - 1 do begin
          Line := Lines[I];
          Rest := Line;
          Kind := Field(Rest);
          if Kind = 'ALIVE' then begin
            Alive := Rest;
            if Alive <> LastAlive then begin LastAlive := Alive; Quiet := 0; Started := True; end;
          end else if Kind = 'TOTAL' then
            Total := StrToIntDef(Rest, 0)
          else if Kind = 'NOW' then begin
            Index := StrToIntDef(Field(Rest), 1);
            Field(Rest);
            Percent := StrToIntDef(Field(Rest), 0);
            Page.SetText(Rest, FmtMessage(CustomMessage('ToolsOf'), [IntToStr(Index), IntToStr(Total)]));
            if Total > 0 then
              Page.SetProgress((Index - 1) * 100 + Percent, Total * 100);
          end else if Kind = 'FAIL' then
            Result := Result + '• ' + Rest + #13#10
          else if Kind = 'END' then
            Ended := True;
        end;
      end;
      { Its first sign may come late: a new, unsigned program is scanned by the
        antivirus before it starts (about 1 s on the developer's PC). So 2 minutes
        (480 turns of 250 ms) before the first sign, then 30 s (120 turns) between
        two -- it beats every 2 s. Too short, a slow start was called dead, and
        Retry started a second copy beside the first (tier A hunt, 2026-12-13). }
      if not Ended and (((not Started) and (Quiet > 480)) or (Started and (Quiet > 120))) then begin
        Result := Result + CustomMessage('ToolsDied') + #13#10;
        Ended := True;
      end;
    end;
  finally
    Page.Hide;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Sites, Failed: String;
begin
  if CurStep <> ssPostInstall then exit;
  if not HasWebView or (ExpandConstant('{param:FORCEWEBVIEW|0}') = '1') then
    InstallWebView;
  Sites := ChosenSites;
  Log('Sites chosen: "' + Sites + '"');
  if Sites = '' then exit;
  repeat
    Failed := InstallTools(Sites);
    if Failed <> '' then Log('Programs not installed: ' + Failed);
  until (Failed = '') or (SuppressibleMsgBox(CustomMessage('ToolsFailed') + #13#10#13#10 + Failed + #13#10 +
         CustomMessage('ToolsRetry'), mbError, MB_YESNO, IDNO) <> IDYES);
end;

{ ---- the uninstaller: the programs go; the user's data only on a Yes ---- }

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  App: String;
begin
  if CurUninstallStep <> usPostUninstall then exit;
  App := ExpandConstant('{app}');
  { The programs the app downloaded for itself: part of the app. }
  if DirExists(App + '\bin') then
    DelTree(App + '\bin', True, True, True);
  if DirExists(App + '\data') then
    if SuppressibleMsgBox(FmtMessage(CustomMessage('KeepData'), [App + '\data']),
                          mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(App + '\data', True, True, True);
  RemoveDir(App);
end;
