; installer.iss - installer Windows di MeshAI (Inno Setup 6+, cap. 15.1).
;
; Build (dalla radice del repo, dopo scripts\build_all.ps1):
;   & "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" `
;       /DMyAppVersion=0.1.0 packaging\windows\installer.iss
;
; Output: dist\MeshAI-<versione>-setup.exe
;
; Scelte dichiarate:
; * installazione **per utente** (PrivilegesRequired=lowest, niente UAC): i
;   percorsi vanno in %LOCALAPPDATA%\Programs\MeshAI, coerente con il Task
;   Scheduler che gira nello stesso profilo (cap. 14.2).
; * l'app **non** scrive in Program Files a runtime: dati, log e modelli stanno
;   in %APPDATA% / %LOCALAPPDATA% / %USERPROFILE%\MeshAI\models (cap. 11.1).
; * prima dell'aggiornamento chiudiamo solo i **nostri** eseguibili (per nome) e
;   fermiamo i task pianificati: mai taskkill generici.
; * la disinstallazione non cancella i modelli senza una conferma esplicita
;   (cap. 27, M8).
;
; Icone opzionali: packaging\assets\meshai.ico (se manca, si usano le icone
; dell'eseguibile PyInstaller).

#define MyAppName "MeshAI"
#define MyAppPublisher "MeshAI contributors"
#define MyAppExeName "MeshAI-Hub.exe"
#define MyAppNodeExe "MeshAI-Node.exe"
; Identificativo stabile dell'app: NON cambiarlo tra le versioni.
#define MyAppId "{{7C4F9A2E-5B1D-4E8A-9C3F-2A6D8B1E0F57}"

#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif

; Layout atteso dal build (scripts\build_all.ps1).
#define DistDir AddBackslash(SourcePath) + "..\..\dist\"
#define HubDir DistDir + "MeshAI-Hub"
#define NodeDir DistDir + "MeshAI-Node"

#if !DirExists(HubDir)
  #error "Manca dist\MeshAI-Hub: esegui prima scripts\build_all.ps1"
#endif

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir={#DistDir}
OutputBaseFilename=MeshAI-{#MyAppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
; Mutex creato dall'app all'avvio: permette a Inno di rilevarla e chiuderla.
AppMutex=MeshAI.Hub, MeshAI.Node
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
#if FileExists(AddBackslash(SourcePath) + "..\assets\meshai.ico")
SetupIconFile=..\assets\meshai.ico
#endif

[Languages]
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Avvia MeshAI (nodo) all'accesso con Task Scheduler"; GroupDescription: "Servizio:"; Flags: unchecked

[Files]
; Hub: tutto il bundle one-folder alla radice dell'app.
Source: "{#HubDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Nodo: stesso bundle, in una sottocartella (e' il binario del servizio).
Source: "{#NodeDir}\*"; DestDir: "{app}\node"; Flags: ignoreversion recursesubdirs createallsubdirs
; Script di registrazione del servizio, riusato da install/uninstall.
Source: "service.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
#if FileExists(AddBackslash(SourcePath) + "..\..\README.md")
Source: "..\..\README.md"; DestDir: "{app}"; Flags: ignoreversion
#endif
#if FileExists(AddBackslash(SourcePath) + "..\..\LICENSE")
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
#endif

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "MeshAI hub - GUI e API su 127.0.0.1:8788"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; Avvio dopo l'installazione (silenzioso: non blocca).
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent unchecked
; Registrazione opzionale del nodo all'accesso (Task Scheduler, per utente).
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\service.ps1"" install -Role node -Exe ""{app}\node\{#MyAppNodeExe}"""; Tasks: autostart; Flags: runhidden waituntilterminated

[UninstallRun]
; Stop + rimozione del task prima di cancellare i file (solo task dell'app).
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\service.ps1"" uninstall -Role node -Exe ""{app}\node\{#MyAppNodeExe}"""; Flags: runhidden waituntilterminated; RunOnceId: "MeshAIRemoveNodeTask"

[UninstallDelete]
; Solo cio' che l'installer ha creato: dati e modelli restano (cap. 11.3).
Type: filesandordirs; Name: "{app}\scripts"
Type: filesandordirs; Name: "{app}\node"

[Code]
// Chiude l'app e ferma i task pianificati prima di aggiornare/disinstallare.
// Si agisce solo per nome dei nostri eseguibili: nessun taskkill generico.
procedure CloseMeshAIProcesses;
var
  ResultCode: Integer;
begin
  // Nomi task identici a meshai.platform.services.windows_task_name(): il
  // comando `meshai service` dell'app deve ritrovarli.
  Exec('schtasks.exe', '/End /TN "MeshAI-node"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('schtasks.exe', '/End /TN "MeshAI-hub"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('taskkill.exe', '/IM {#MyAppExeName} /T /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('taskkill.exe', '/IM {#MyAppNodeExe} /T /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  // Exit code non zero = processo non in esecuzione: non e' un errore.
  Sleep(800);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // Punto piu' precoce in cui possiamo chiudere l'app in modo affidabile.
  CloseMeshAIProcesses;
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    CloseMeshAIProcesses;
end;

// Disinstallazione: i modelli pesano GB e stanno nel profilo utente, quindi si
// chiede conferma esplicita prima di rimuoverli (cap. 27, M8).
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ModelsDir: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  ModelsDir := ExpandConstant('{userprofile}\MeshAI\models');
  if not DirExists(ModelsDir) then
    Exit;
  if MsgBox('Vuoi eliminare anche i modelli scaricati?' + #13#10 + ModelsDir +
            #13#10#13#10 + 'Se rispondi No, i file restano per una reinstallazione.',
            mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    DelTree(ModelsDir, True, True, True);
end;
