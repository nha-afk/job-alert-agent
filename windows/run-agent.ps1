# Lance l'agent d'alertes emploi. Appele par le Planificateur de taches Windows
# (voir install-task.ps1), ou a la main pour tester.
#
#   .\windows\run-agent.ps1            # passage normal
#   .\windows\run-agent.ps1 -DryRun    # sans rien envoyer sur Telegram
#   .\windows\run-agent.ps1 -Heures 48 # elargit la fenetre de recherche

[CmdletBinding()]
param(
    [switch]$DryRun,
    [int]$Heures = 0
)

$ErrorActionPreference = "Stop"

$racine = Split-Path -Parent $PSScriptRoot
$journaux = Join-Path $racine "logs"
if (-not (Test-Path $journaux)) { New-Item -ItemType Directory -Path $journaux | Out-Null }
$journal = Join-Path $journaux ("agent-{0}.log" -f (Get-Date -Format "yyyy-MM"))

function Write-Journal([string]$texte) {
    $ligne = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $texte
    Add-Content -Path $journal -Value $ligne -Encoding utf8
    Write-Verbose $ligne
}

# --- Python ------------------------------------------------------------------
# Resolu a chaque passage plutot que code en dur : une mise a jour de Python
# deplace son dossier (pythoncore-3.14-64 -> pythoncore-3.15-64...).
function Resolve-Python {
    foreach ($candidat in @("python.exe", "py.exe")) {
        $trouve = Get-Command $candidat -ErrorAction SilentlyContinue
        if ($trouve) { return $trouve.Source }
    }
    $motif = Join-Path $env:LOCALAPPDATA "Python\pythoncore-*\python.exe"
    $local = Get-ChildItem $motif -ErrorAction SilentlyContinue |
             Sort-Object FullName -Descending | Select-Object -First 1
    if ($local) { return $local.FullName }
    return $null
}

$python = Resolve-Python
if (-not $python) {
    Write-Journal "ECHEC : Python introuvable. Reinstallez-le depuis python.org."
    exit 2
}

# --- Execution ---------------------------------------------------------------
# La memoire est stockee hors du depot, pour ne pas salir le dossier de travail
# ni entrer en conflit avec le fichier que le workflow GitHub versionne.
$env:JOB_ALERT_STATE = Join-Path $env:LOCALAPPDATA "job-alert-agent\seen_jobs.json"
$env:PYTHONIOENCODING = "utf-8"   # sans quoi les emojis cassent la sortie Windows
# PowerShell decode la sortie d'un programme externe avec l'encodage de la console,
# et non celui du programme : sans cette ligne, les accents arrivent mutiles dans le
# journal (« evaluees » devenait « ├⌐valu├⌐es »).
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$arguments = @((Join-Path $racine "job_alert.py"))
if ($DryRun)      { $arguments += "--dry-run" }
if ($Heures -gt 0){ $arguments += @("--hours", $Heures) }

Write-Journal ("--- Passage demarre ({0}) ---" -f (Split-Path -Leaf $python))
Push-Location $racine
try {
    # 2>&1 fusionne la sortie d'erreur : tout est trace dans le meme journal.
    & $python @arguments 2>&1 | ForEach-Object { Add-Content -Path $journal -Value $_ -Encoding utf8 }
    $code = $LASTEXITCODE
}
finally { Pop-Location }

Write-Journal ("--- Passage termine (code {0}) ---" -f $code)

# Les journaux de plus de 6 mois sont supprimes.
Get-ChildItem $journaux -Filter "agent-*.log" -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddMonths(-6) } |
    Remove-Item -Force -ErrorAction SilentlyContinue

exit $code
