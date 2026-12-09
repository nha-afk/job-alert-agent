# Retire l'agent du Planificateur de taches Windows.
#
#   .\windows\uninstall-task.ps1
#
# La memoire de l'agent (%LOCALAPPDATA%\job-alert-agent) et les journaux sont
# conserves : ajoutez -Purger pour les supprimer aussi.

[CmdletBinding()]
param(
    [string]$NomTache = "Alertes emploi infrastructure",
    [string]$DossierTache = "\JobAlert\",
    [switch]$Purger
)

$ErrorActionPreference = "Stop"

if (Get-ScheduledTask -TaskName $NomTache -TaskPath $DossierTache -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $NomTache -TaskPath $DossierTache -Confirm:$false
    Write-Host ("Tache supprimee : {0}{1}" -f $DossierTache, $NomTache) -ForegroundColor Green
} else {
    Write-Host ("Aucune tache '{0}{1}'." -f $DossierTache, $NomTache) -ForegroundColor Yellow
}

if ($Purger) {
    $memoire = Join-Path $env:LOCALAPPDATA "job-alert-agent"
    $journaux = Join-Path (Split-Path -Parent $PSScriptRoot) "logs"
    foreach ($cible in @($memoire, $journaux)) {
        if (Test-Path $cible) {
            Remove-Item $cible -Recurse -Force
            Write-Host "Supprime : $cible"
        }
    }
    Write-Warning "Memoire effacee : au prochain passage, les offres recentes seront renvoyees."
} else {
    Write-Host ""
    Write-Host "Conserves (ajoutez -Purger pour les supprimer) :"
    Write-Host ("  memoire  : {0}" -f (Join-Path $env:LOCALAPPDATA "job-alert-agent"))
    Write-Host ("  journaux : {0}" -f (Join-Path (Split-Path -Parent $PSScriptRoot) "logs"))
}

Write-Host ""
Write-Host "Pour revenir a GitHub : onglet Actions > Job alerts > Enable workflow." -ForegroundColor Cyan
