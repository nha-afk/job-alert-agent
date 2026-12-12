# Enregistre l'agent dans le Planificateur de taches Windows.
#
#   .\windows\install-task.ps1                   # toutes les heures
#   .\windows\install-task.ps1 -Minutes 60       # toutes les heures
#   .\windows\install-task.ps1 -ReveillerLePC    # reveille le PC endormi a chaque passage
#
# Aucun droit administrateur n'est requis.
#
# Ce que la tache couvre, et ce qu'elle ne couvre pas :
#   - ECRAN VERROUILLE : couvert. Le verrouillage ne ferme pas la session.
#   - PC ENDORMI       : seulement avec -ReveillerLePC. Sinon le passage manque est
#                        rattrape au reveil (StartWhenAvailable).
#   - SESSION FERMEE   : non couvert. Il faudrait enregistrer votre mot de passe
#                        Windows, a faire vous-meme (voir README). L'option S4U, qui
#                        evite le mot de passe, est refusee aux comptes non
#                        administrateurs, ce qui est le cas de ce PC.

[CmdletBinding()]
param(
    [ValidateRange(15, 720)]
    # 180 min, et non 60 : un passage dure 5 a 10 min a cause des temporisations
    # LinkedIn, donc un rythme horaire multipliait les interruptions par mise en veille
    # et sollicitait LinkedIn assez pour que votre adresse soit bloquee a son tour.
    # Avec une fenetre de recherche de 14 h, trois heures d'ecart ne perdent rien.
    [int]$Minutes = 180,
    [string]$NomTache = "Alertes emploi infrastructure",
    [string]$DossierTache = "\JobAlert\",
    [switch]$ReveillerLePC
)

$ErrorActionPreference = "Stop"

$racine  = Split-Path -Parent $PSScriptRoot
$lanceur = Join-Path $PSScriptRoot "run-agent.ps1"
if (-not (Test-Path $lanceur)) { throw "Lanceur introuvable : $lanceur" }

if (-not (Test-Path (Join-Path $racine ".env"))) {
    Write-Warning "Aucun fichier .env dans $racine : l'agent ne pourra pas joindre Telegram."
}

# --- Action ------------------------------------------------------------------
# -WindowStyle Hidden limite l'apparition d'une fenetre ; -NoProfile accelere le
# demarrage et evite qu'un profil PowerShell personnel ne perturbe le passage.
$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f $lanceur) `
    -WorkingDirectory $racine

# --- Declencheurs ------------------------------------------------------------
# DEUX declencheurs, et c'est necessaire :
#   1. un declencheur horaire autonome, qui demarre tout de suite. Attacher la
#      repetition au seul declencheur d'ouverture de session ne suffit pas : pour
#      une session DEJA ouverte, il ne se rejoue pas, et la tache n'a alors aucune
#      prochaine execution (NextRunTime vide).
#   2. un declencheur a l'ouverture de session, pour reprendre apres un redemarrage.
# RepetitionDuration doit etre une duree finie en PowerShell 5.1 : 10 ans font
# office d'infini.
# -User est indispensable sur AtLogOn : sans lui le declencheur vaut pour TOUS les
# comptes, ce que Windows reserve aux administrateurs ("Access is denied").
$compte = [Security.Principal.WindowsIdentity]::GetCurrent().Name

$horaire = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $Minutes) `
    -RepetitionDuration (New-TimeSpan -Days 3650)

$ouverture = New-ScheduledTaskTrigger -AtLogOn -User $compte
$ouverture.Delay = "PT2M"   # 2 min apres l'ouverture, le temps que le reseau monte

$declencheur = @($horaire, $ouverture)

# --- Reglages ----------------------------------------------------------------
$optionsReveil = @{}
if ($ReveillerLePC) { $optionsReveil["WakeToRun"] = $true }

$reglages = New-ScheduledTaskSettingsSet @optionsReveil `
    -StartWhenAvailable `
    -DontStopIfGoingOnBatteries `
    -AllowStartIfOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -RestartCount 2 `
    -RestartInterval (New-TimeSpan -Minutes 5)

$principal = New-ScheduledTaskPrincipal -UserId $compte -LogonType Interactive -RunLevel Limited

# --- Enregistrement ----------------------------------------------------------
# Dans un sous-dossier : la racine du Planificateur est refusee aux comptes non
# administrateurs (Register-ScheduledTask y renvoie "Access is denied").
if (Get-ScheduledTask -TaskName $NomTache -TaskPath $DossierTache -ErrorAction SilentlyContinue) {
    Write-Host "Tache existante remplacee." -ForegroundColor Yellow
    Unregister-ScheduledTask -TaskName $NomTache -TaskPath $DossierTache -Confirm:$false
}

Register-ScheduledTask `
    -TaskName $NomTache `
    -TaskPath $DossierTache `
    -Action $action `
    -Trigger $declencheur `
    -Settings $reglages `
    -Principal $principal `
    -Description "Recherche les offres d'analyst/associate en investissement infrastructure et alerte sur Telegram." | Out-Null

# On verifie au lieu de supposer : un echec d'enregistrement n'interrompt pas toujours le script.
if (-not (Get-ScheduledTask -TaskName $NomTache -TaskPath $DossierTache -ErrorAction SilentlyContinue)) {
    throw "L'enregistrement a echoue : la tache est introuvable apres creation."
}

# --- Minuteurs de reveil -----------------------------------------------------
# Sans cela, WakeToRun reste sans effet : Windows interdit par defaut aux taches
# de reveiller la machine.
if ($ReveillerLePC) {
    powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1 | Out-Null
    powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1 | Out-Null
    powercfg /setactive SCHEME_CURRENT | Out-Null
    Write-Host "Minuteurs de reveil Windows actives (secteur et batterie)." -ForegroundColor Green
}

# --- Compte rendu ------------------------------------------------------------
# $veilleMinutes, et non $minutes : PowerShell ne distingue pas la casse, et
# ecraser $Minutes declencherait son ValidateRange.
$veilleSecondes = [int](((powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE |
    Select-String 'Current AC').Line -replace '.*:\s*', ''))
$veilleMinutes = [int]($veilleSecondes / 60)

Write-Host ""
Write-Host ("Tache enregistree : {0}{1}" -f $DossierTache, $NomTache) -ForegroundColor Green
Write-Host "  Rythme           : toutes les $Minutes minutes, des l'ouverture de session"
Write-Host "  Ecran verrouille : OUI (le verrouillage ne ferme pas la session)"
if ($ReveillerLePC) {
    Write-Host "  PC endormi       : OUI, le PC est reveille pour chaque passage" -ForegroundColor Green
} else {
    Write-Host ("  PC endormi       : non (veille apres {0} min). Passage rattrape au reveil." -f $veilleMinutes)
    Write-Host "                     Relancez avec -ReveillerLePC pour une couverture continue."
}
Write-Host "  Session fermee   : non (exigerait d'enregistrer votre mot de passe Windows)"
Write-Host "  Journaux         : $(Join-Path $racine 'logs')"
Write-Host ""
Write-Host "Premier passage immediat :" -ForegroundColor Cyan
Write-Host ("  Start-ScheduledTask -TaskName '{0}' -TaskPath '{1}'" -f $NomTache, $DossierTache)
Write-Host ""
# Mode mixte : GitHub et ce PC partagent leur memoire via le depot, donc les deux peuvent
# tourner en parallele sans qu'aucune offre arrive deux fois. Il ne faut PAS desactiver la
# planification GitHub : elle assure la couverture quand ce PC est eteint.
Write-Host "Mode mixte : GitHub et ce PC partagent leur memoire via le depot."
Write-Host "  Les deux peuvent tourner ensemble : aucune offre n'arrivera deux fois."
