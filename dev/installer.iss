; Teleloadzai's installer (roadmap step 6). Built by dev/build.py, never by hand:
; it passes AppName, AppVersion, AppRepo, SrcDir, OutDir, IconFile, SmallImage.
; Inno Setup 7 (jrsoftware.org). English, French and Simplified Chinese: it
; speaks Windows' language when it is one of them, else English (the first
; line of [Languages]), as the app does. Its words follow the app's own
; (teleloadzai/texts/fr.json, zh.json).
;
; Decisions it follows (CLAUDE.md): 5 + 17 the app's setup window (--setup,
; 2026-12-14) asks the sites and installs only the programs they need, never
; blocked by one, Retry; 16 the setup and the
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
; Tells Windows to redraw icons when the setup ends: without it, the desktop
; shortcut kept an older icon from Windows' icon cache (the user, 2026-12-14).
ChangesAssociations=yes
; Windows' language, never a question: the app follows Windows too, and a
; language chosen here would not reach it (Settings has the choice).
ShowLanguageDialog=no
WizardStyle=modern
WizardSmallImageFile={#SmallImage}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

; Inno's own words, and where the app may be (it can be hidden, 2026-12-22).
[Messages]
english.SetupAppRunningError=Setup has detected that %1 is currently running.%n%nPlease close it now (it may be hidden: look for its icon near the clock), then click OK to continue, or Cancel to exit.
english.UninstallAppRunningError=Uninstall has detected that %1 is currently running.%n%nPlease close it now (it may be hidden: look for its icon near the clock), then click OK to continue, or Cancel to exit.
french.SetupAppRunningError=%1 est ouvert.%n%nFermez-le (il est peut-être caché : cherchez son icône près de l'horloge), puis cliquez sur OK pour continuer, ou sur Annuler pour quitter.
french.UninstallAppRunningError=%1 est ouvert.%n%nFermez-le (il est peut-être caché : cherchez son icône près de l'horloge), puis cliquez sur OK pour continuer, ou sur Annuler pour quitter.
chinesesimplified.SetupAppRunningError=%1 正在运行。%n%n请先关闭它（可能已隐藏：请在时钟旁边找到它的图标），然后点击“确定”继续，或点击“取消”退出。
chinesesimplified.UninstallAppRunningError=%1 正在运行。%n%n请先关闭它（可能已隐藏：请在时钟旁边找到它的图标），然后点击“确定”继续，或点击“取消”退出。

[CustomMessages]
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
english.NotDeleted=Not everything could be deleted.%n%nWhat is left is here:%n%1%n%nA program may still be using it. Close it, then delete what is left.
english.OpenApp=Open {#AppName}
english.UpdateTitle=Updating {#AppName} to {#AppVersion}
english.UpdateNow=Installing the update
english.UpdateStep={#AppName} opens again by itself.
english.UpdateOpening=Opening {#AppName}…

french.ToolsTitle=Installation des programmes pour vos sites
french.ToolsTop=Internet est nécessaire. Cela peut prendre quelques minutes.
french.ToolsStarting=Démarrage…
french.ToolsOf=Programme %1 sur %2
french.ToolsDied={#AppName} a cessé de répondre pendant l'installation des programmes.
french.ToolsFailed=Certains programmes n'ont pas pu être installés :
french.ToolsRetry=Réessayer ?%nSi vous répondez Non, vous pourrez les installer plus tard depuis la page Programmes.
french.WebViewTitle=Installation de Microsoft WebView2
french.WebViewTop={#AppName} affiche sa fenêtre avec WebView2, un composant de Windows fait par Microsoft.
french.WebViewFailed={#AppName} a besoin de Microsoft WebView2 pour afficher sa fenêtre, et son installation a échoué (%1).%n%nTéléchargez-le chez Microsoft : https://developer.microsoft.com/microsoft-edge/webview2/
french.KeepData=Supprimer aussi vos paramètres, vos comptes enregistrés et votre liste de téléchargements ?%n%nOui : ils sont supprimés, et une nouvelle installation repart de zéro.%nNon : ils restent dans %1, et une nouvelle installation les retrouve.%n%nVos vidéos et musiques téléchargées ne sont pas touchées.
french.NotDeleted=Tout n'a pas pu être supprimé.%n%nCe qui reste est ici :%n%1%n%nUn programme l'utilise peut-être encore. Fermez-le, puis supprimez ce qui reste.
french.OpenApp=Ouvrir {#AppName}
french.UpdateTitle=Mise à jour de {#AppName} vers {#AppVersion}
french.UpdateNow=Installation de la mise à jour
french.UpdateStep={#AppName} se rouvre tout seul.
french.UpdateOpening=Ouverture de {#AppName}…

chinesesimplified.ToolsTitle=正在为所选网站安装程序
chinesesimplified.ToolsTop=需要联网，可能需要几分钟。
chinesesimplified.ToolsStarting=正在启动…
chinesesimplified.ToolsOf=程序 %1/%2
chinesesimplified.ToolsDied={#AppName} 在安装程序时停止响应。
chinesesimplified.ToolsFailed=以下程序未能安装：
chinesesimplified.ToolsRetry=要重试吗？%n如果选“否”，之后可以在“程序”页面安装。
chinesesimplified.WebViewTitle=正在安装 Microsoft WebView2
chinesesimplified.WebViewTop={#AppName} 使用 WebView2 显示窗口，它是微软提供的 Windows 组件。
chinesesimplified.WebViewFailed={#AppName} 需要 Microsoft WebView2 才能显示窗口，但安装失败（%1）。%n%n请从微软官网下载：https://developer.microsoft.com/microsoft-edge/webview2/
chinesesimplified.KeepData=是否同时删除设置、已登录的账号和下载列表？%n%n是：全部删除，重新安装后从头开始。%n否：保留在 %1，重新安装后可继续使用。%n%n已下载的视频和音乐不受影响。
chinesesimplified.NotDeleted=有些内容无法删除。%n%n剩下的在这里：%n%1%n%n可能有程序还在使用它们。请先关闭该程序，再手动删除。
chinesesimplified.OpenApp=打开 {#AppName}
chinesesimplified.UpdateTitle=正在将 {#AppName} 更新到 {#AppVersion}
chinesesimplified.UpdateNow=正在安装更新
chinesesimplified.UpdateStep={#AppName} 会自动重新打开。
chinesesimplified.UpdateOpening=正在打开 {#AppName}…


[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppName}.exe"
; The desktop shortcut is a tick box on the last page, beside "Open
; Teleloadzai" (the user, 2026-12-14): made in [Code] when Finish is pressed.

[UninstallDelete]
Type: files; Name: "{autodesktop}\{#AppName}.lnk"

[Run]
Filename: "{app}\{#AppName}.exe"; Description: "{cm:OpenApp}"; Flags: nowait postinstall skipifsilent

[Code]
var
  IsUpdate: Boolean;
  ShortcutBox: TNewCheckBox;     { on the last page; nil = not drawn }
  OpenedAgain: Boolean;          { the update opened the app itself }

{ ---- the sites: the app's own setup window (2026-12-14, the user's model) ----
  After the copy, Teleloadzai.exe --setup shows "Which sites do you use?" in
  the app's look and installs their programs; the installer waits for that
  window to close. A silent install (/VERYSILENT /SITES=youtube,tiktok) keeps
  the hidden --install-tools road. An update asks nothing: the programs are
  there, and more come from the app. }

{ ---- the desktop shortcut: a tick box on the last page (the user, 2026-12-14) ----
  Always ticked at first, on a new install and on an update (the user,
  2026-12-14: an unticked box on an update looked like a missing part).
  Made, or removed when unticked, when Finish is pressed. A silent install makes it when new, and
  leaves it as it is on an update. Uninstall removes it ([UninstallDelete]). }

function ShortcutPath: String;
begin
  Result := ExpandConstant('{autodesktop}\{#AppName}.lnk');
end;

procedure CurPageChanged(CurPageID: Integer);
var
  Caption: String;
begin
  if (CurPageID <> wpFinished) or (ShortcutBox <> nil) then exit;
  Caption := CustomMessage('CreateDesktopIcon');
  StringChangeEx(Caption, '&', '', True);
  { A box of its own, under "Open Teleloadzai", never a line of RunList: Setup
    runs a [Run] entry for EVERY ticked line of that list, and took ours for
    the first one. The app was opened twice, in a silent install too, and the
    second copy said "already open" (the user asked why, 2026-12-14 and 16). }
  ShortcutBox := TNewCheckBox.Create(WizardForm);
  ShortcutBox.Parent := WizardForm.FinishedPage;
  ShortcutBox.Caption := Caption;
  ShortcutBox.Checked := True;
  ShortcutBox.Height := ScaleY(20);
  ShortcutBox.Left := WizardForm.RunList.Left;
  ShortcutBox.Width := WizardForm.RunList.Width;
  WizardForm.RunList.Height := ScaleY(20);
  ShortcutBox.Top := WizardForm.RunList.Top + WizardForm.RunList.Height + ScaleY(2);
end;

procedure MakeShortcut(Wanted: Boolean);
begin
  if Wanted then begin
    try
      CreateShellLink(ShortcutPath, '', ExpandConstant('{app}\{#AppName}.exe'), '',
                      ExpandConstant('{app}'), '', 0, SW_SHOWNORMAL);
      Log('Desktop shortcut made');
    except
      Log('Desktop shortcut not made: ' + GetExceptionMessage);
    end;
  end else if FileExists(ShortcutPath) then begin
    if DeleteFile(ShortcutPath) then Log('Desktop shortcut removed')
    else Log('Desktop shortcut could not be removed');
  end;
end;

{ ---- started by Teleloadzai itself, to update it (2026-12-16) ----
  teleloadzai/appupdate.py starts this setup with /RELAUNCH=<the app's .exe>,
  then closes the app. We wait until it is really gone (its mutex), at most
  2 minutes: the AppMutex check that comes next would end a silent setup at
  once. When we end, the app is opened again -- after a failure too: the old
  one then says that the update was not finished.
  It is started /SILENT: the questions are skipped, the progress is shown, in
  a small window (the user, 2026-12-16: the app went away and nothing was on
  the screen for 9 seconds). A /VERYSILENT one shows nothing, as before. }

function RelaunchApp: String;
begin
  Result := ExpandConstant('{param:RELAUNCH|}');
end;

procedure WaitForTheApp;
var
  Tries: Integer;
begin
  Tries := 0;
  while CheckForMutexes('{#SetupSetting("AppMutex")}') and (Tries < 480) do begin
    Sleep(250);
    Tries := Tries + 1;
  end;
  Log('The app was waited for: ' + IntToStr(Tries * 250) + ' ms');
end;

var
  UpdateLine: TNewStaticText;    { the sentence under the title }

function CentredText(const Words: String; Top, Size: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := WizardForm;
  Result.Font.Color := WizardForm.Font.Color;
  Result.Font.Size := Size;
  Result.Caption := Words;
  Result.Left := (WizardForm.ClientWidth - Result.Width) div 2;
  Result.Top := Top;
end;

{ The next number of "12,34,56"; -1 when there is none. }
function NextNumber(var S: String): Integer;
var
  P: Integer;
begin
  P := Pos(',', S + ',');
  Result := StrToIntDef(Copy(S, 1, P - 1), -1);
  S := Copy(S, P + 1, Length(S));
end;

{ The update's small window, drawn as the app's card and in its place
  (/CARD=left,top,width,height from appupdate.py; the user's model A, 2026-12-20): the logo, a title, the wizard's own bar, one sentence. }
procedure InitializeWizard;
var
  Title: TNewStaticText;
  Place: String;
  X, Y, W, H, Top: Integer;
  Light: Cardinal;
begin
  if RelaunchApp = '' then exit;
  { Never just the app's name: OpenAgain looks for a window called that. }
  WizardForm.Caption := CustomMessage('UpdateTitle');
  { The card's two colours (index.html, --card and --ink), light or dark as
    Windows' apps are. }
  if RegQueryDWordValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize', 'AppsUseLightTheme', Light)
     and (Light = 0) then begin
    WizardForm.Color := $1F2325;
    WizardForm.Font.Color := $DDE8ED;
  end else begin
    WizardForm.Color := $F9FDFF;
    WizardForm.Font.Color := $1E2224;
  end;
  WizardForm.OuterNotebook.Visible := False;
  WizardForm.Bevel.Visible := False;
  WizardForm.BackButton.Visible := False;
  WizardForm.NextButton.Visible := False;
  { /NOCANCEL: it would do nothing. Setup shows it again on its next page,
    so it goes out of the window. }
  WizardForm.CancelButton.Anchors := [akLeft, akTop];
  WizardForm.CancelButton.Top := ScaleY(2000);
  Place := ExpandConstant('{param:CARD|}');
  X := NextNumber(Place); Y := NextNumber(Place); W := NextNumber(Place); H := NextNumber(Place);
  { Smaller than its words need on this screen (a card on a screen with
    another zoom): its own size, or the logo and the title were cut (the
    user's picture, 2026-12-23). }
  if (W >= ScaleX(240)) and (W < 3000) and (H >= ScaleY(170)) and (H < 3000) then begin
    WizardForm.Position := poDesigned;
    WizardForm.SetBounds(X, Y, W, H);
  end else begin
    WizardForm.ClientWidth := ScaleX(384);
    WizardForm.ClientHeight := ScaleY(281);
    WizardForm.Position := poScreenCenter;
  end;
  Top := (WizardForm.ClientHeight - ScaleY(132)) div 2;
  WizardForm.WizardSmallBitmapImage.Parent := WizardForm;
  WizardForm.WizardSmallBitmapImage.Align := alNone;
  WizardForm.WizardSmallBitmapImage.SetBounds((WizardForm.ClientWidth - ScaleX(48)) div 2, Top, ScaleX(44), ScaleX(44));
  WizardForm.WizardSmallBitmapImage.Stretch := True;
  Title := CentredText(CustomMessage('UpdateNow'), Top + ScaleY(56), 12);
  Title.Font.Style := [fsBold];
  Title.Left := (WizardForm.ClientWidth - Title.Width) div 2;
  WizardForm.ProgressGauge.Parent := WizardForm;
  WizardForm.ProgressGauge.SetBounds(ScaleX(28), Top + ScaleY(92), WizardForm.ClientWidth - ScaleX(56), ScaleY(6));
  UpdateLine := CentredText(CustomMessage('UpdateStep'), Top + ScaleY(110), 10);
end;

{ Opens the app and stays until its window is there, 30 seconds at most: the
  first start of a new program can be slow (an antivirus reads it). }
procedure OpenAgain;
var
  Pump: TOutputMarqueeProgressWizardPage;
  Code, Tries: Integer;
begin
  UpdateLine.Caption := CustomMessage('UpdateOpening');
  UpdateLine.Left := (WizardForm.ClientWidth - UpdateLine.Width) div 2;
  { Full, at once: Windows slides a bar forward slowly, but not backward. It
    stood at half during "Opening" (seen 2026-12-20). }
  WizardForm.ProgressGauge.Position := WizardForm.ProgressGauge.Max;
  WizardForm.ProgressGauge.Position := WizardForm.ProgressGauge.Max - 1;
  WizardForm.ProgressGauge.Position := WizardForm.ProgressGauge.Max;
  WizardForm.Refresh;
  if not Exec(RelaunchApp, '', ExtractFileDir(RelaunchApp), SW_SHOWNORMAL, ewNoWait, Code) then begin
    Log('The app could not be opened again: ' + SysErrorMessage(Code));
    exit;
  end;
  OpenedAgain := True;
  { Never shown: its Animate answers Windows, or the window would be called
    "Not responding" during a slow start. }
  Pump := CreateOutputMarqueeProgressPage('', '');
  Tries := 0;
  while (Tries < 600) and not (CheckForMutexes('{#SetupSetting("AppMutex")}')
        and (FindWindowByWindowName('{#AppName}') <> 0)) do begin
    Pump.Animate;
    Sleep(50);
    Tries := Tries + 1;
  end;
  Log('The app is opened again, its window waited for: ' + IntToStr(Tries * 50) + ' ms');
end;

procedure DeinitializeSetup;
var
  Code: Integer;
begin
  if (RelaunchApp = '') or OpenedAgain then exit;
  if CheckForMutexes('{#SetupSetting("AppMutex")}') then
    Log('The app is still open: not opened again')
  else if not Exec(RelaunchApp, '', ExtractFileDir(RelaunchApp), SW_SHOWNORMAL, ewNoWait, Code) then
    Log('The app could not be opened again: ' + SysErrorMessage(Code))
  else
    Log('The app is opened again');
end;

function InitializeSetup: Boolean;
begin
  if RelaunchApp <> '' then WaitForTheApp;
  IsUpdate := RegKeyExists(HKCU,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6E0C3A39-B7CC-4B90-AB38-FC4910AA6063}_is1');
  ShortcutBox := nil;
  Result := True;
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
  Code: Integer;
begin
  if CurStep = ssDone then begin
    { Silent: the page passes unseen, and an update must not bring back a
      shortcut the user deleted. }
    if WizardSilent then begin
      if not IsUpdate then MakeShortcut(True);
    end else if ShortcutBox <> nil then
      MakeShortcut(ShortcutBox.Checked);
    exit;
  end;
  if CurStep <> ssPostInstall then exit;
  if not HasWebView or (ExpandConstant('{param:FORCEWEBVIEW|0}') = '1') then
    InstallWebView;
  if IsUpdate then begin
    if RelaunchApp <> '' then OpenAgain;
    exit;
  end;
  if not WizardSilent then begin
    Log('Opening the setup window');
    if not Exec(ExpandConstant('{app}\{#AppName}.exe'), '--setup', ExpandConstant('{app}'),
                SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then
      Log('The setup window could not start: ' + SysErrorMessage(Code))
    else
      Log('The setup window closed, code ' + IntToStr(Code));
    exit;
  end;
  Sites := Lowercase(ExpandConstant('{param:SITES|}'));
  Log('Sites given: "' + Sites + '"');
  if Sites = '' then exit;
  repeat
    Failed := InstallTools(Sites);
    if Failed <> '' then Log('Programs not installed: ' + Failed);
  until (Failed = '') or (SuppressibleMsgBox(CustomMessage('ToolsFailed') + #13#10#13#10 + Failed + #13#10 +
         CustomMessage('ToolsRetry'), mbError, MB_YESNO, IDNO) <> IDYES);
end;

{ ---- the uninstaller: the programs go; the user's data only on a Yes ---- }

{ A folder deleted for real: another program may hold a file for a moment (an
  antivirus), so it tries for 5 seconds. False = something is still there. }
function FolderGone(const Folder: String): Boolean;
var
  Tries: Integer;
begin
  for Tries := 1 to 10 do
  begin
    if DirExists(Folder) then
      DelTree(Folder, True, True, True);
    Result := not DirExists(Folder);
    if Result then exit;
    Sleep(500);
  end;
end;

{ What a forced stop of yt-dlp left in Windows' temporary folder (children.py:
  29 MB each, 2026-12-29). Renamed first: Windows refuses while a yt-dlp still
  runs from it, and deleting without that breaks it. '' = nothing left. }
function YtDlpLeftovers: String;
var
  Folder: String;
begin
  Result := '';
  if GetEnv('TEMP') = '' then exit;
  Folder := GetEnv('TEMP') + '\Teleloadzai-yt-dlp';
  { An earlier uninstall that could not finish: its name must be free. }
  if not FolderGone(Folder + '-old') then
    Result := Folder + '-old'
  else if DirExists(Folder) then
    if not RenameFile(Folder, Folder + '-old') then
      Log('In use, left there: ' + Folder)
    else if not FolderGone(Folder + '-old') then
      Result := Folder + '-old';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  App, Left, Temporary: String;
begin
  if CurUninstallStep <> usPostUninstall then exit;
  App := ExpandConstant('{app}');
  { The programs the app downloaded for itself: part of the app. }
  Left := '';
  if not FolderGone(App + '\bin') then
    Left := App + '\bin';
  if DirExists(App + '\data') then
    if SuppressibleMsgBox(FmtMessage(CustomMessage('KeepData'), [App + '\data']),
                          mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      { The log-ins are in it: what stays is said, never silent (2026-12-24). }
      if not FolderGone(App + '\data') then
      begin
        if Left <> '' then Left := Left + #13#10;
        Left := Left + App + '\data';
      end;
  Temporary := YtDlpLeftovers;
  if Temporary <> '' then
  begin
    if Left <> '' then Left := Left + #13#10;
    Left := Left + Temporary;
  end;
  if Left <> '' then
    Log('Not deleted: ' + Left);
  if Left <> '' then
    SuppressibleMsgBox(FmtMessage(CustomMessage('NotDeleted'), [Left]), mbError, MB_OK, IDOK);
  RemoveDir(App);
end;
