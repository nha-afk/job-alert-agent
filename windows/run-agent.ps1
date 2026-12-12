# Lance l'agent d'alertes emploi en MODE MIXTE.
#
#   .\windows\run-agent.ps1            # passage normal
#   .\windows\run-agent.ps1 -DryRun    # sans rien envoyer sur Telegram
#   .\windows\run-agent.ps1 -Heures 48 # elargit la fenetre de recherche
#
# MODE MIXTE : cette machine et GitHub font tourner le meme agent et PARTAGENT leur
# memoire via le depot (seen_jobs.json y est versionne). Aucune offre n'arrive donc
# en double, quel que soit celui des deux qui la trouve en premier.
#
# Interet : LinkedIn repond depuis une adresse residentielle mais bloque les serveurs
# de GitHub. Mesure du 2026-12-09 : LinkedIn 78 offres, Adzuna 15, AUCUNE en commun.
# GitHub assure donc le socle en continu, ce PC apporte LinkedIn quand il est allume.
#
# Le passage tourne dans un CLONE DEDIE, et non dans votre dossier de travail :
#   - vos modifications en cours ne sont jamais perturbees ;
#   - vos commits locaux ne risquent pas d'etre pousses par megarde ;
#   - le clone recupere a chaque fois la derniere version publiee du code.

[CmdletBinding()]
param(
    [switch]$DryRun,
    [int]$Heures = 0,
    # Dossier de travail, d'ou sont lus les identifiants (.env). Jamais modifie.
    # Resolu dans le corps du script, PAS ici : $PSScriptRoot y serait vide.
    [string]$Projet = "",
    [string]$Depot = "https://github.com/nha-afk/job-alert-agent.git"
)

$ErrorActionPreference = "Stop"

# $PSScriptRoot est VIDE quand il est evalue dans la valeur par defaut d'un parametre en
# lancement non interactif (-File) : les variables automatiques du script ne sont pas encore
# peuplees quand PowerShell lie les parametres. Split-Path levait alors une exception, avant
# meme la mise en place du journal, donc sans laisser la moindre trace.
if (-not $Projet) {
    $racine = $PSScriptRoot
    if (-not $racine -and $PSCommandPath) { $racine = Split-Path -Parent $PSCommandPath }
    if (-not $racine -and $MyInvocation.MyCommand.Path) {
        $racine = Split-Path -Parent $MyInvocation.MyCommand.Path
    }
    if (-not $racine) { Write-Error 'Impossible de localiser le dossier du script.'; exit 5 }
    $Projet = Split-Path -Parent $racine
}

$clone    = Join-Path $env:LOCALAPPDATA "job-alert-agent\repo"
$journaux = Join-Path $Projet "logs"
if (-not (Test-Path $journaux)) { New-Item -ItemType Directory -Path $journaux | Out-Null }
$journal = Join-Path $journaux ("agent-{0}.log" -f (Get-Date -Format "yyyy-MM"))

function Write-Journal([string]$texte) {
    Add-Content -Path $journal -Encoding utf8 -Value ("[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $texte)
}

# Filet de securite : une erreur fatale imprevue est consignee au lieu de disparaitre.
trap {
    Write-Journal "ECHEC INATTENDU : $($_.Exception.Message)"
    Write-Journal "  ligne $($_.InvocationInfo.ScriptLineNumber) : $($_.InvocationInfo.Line.Trim())"
    exit 1
}

function Invoke-Git {
    # git ecrit ses informations COURANTES sur la sortie d'erreur : l'en-tete "To <url>" de
    # push, les messages de fetch, les avertissements. Sous $ErrorActionPreference = "Stop",
    # PowerShell 5.1 enveloppe chacune de ces lignes dans un ErrorRecord et la rend FATALE.
    # La redirection 2>&1 seule n'y suffit PAS : c'est ce qui interrompait un passage sur
    # deux, soit a la poussee de la memoire, soit quand le reseau n'etait pas encore revenu
    # apres une veille. On neutralise donc la preference le temps de l'appel, et on ramene
    # les ErrorRecord a du texte. Aucune commande git ne peut plus interrompre un passage :
    # l'appelant decide, au vu du code de retour.
    $ancien = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $brut = & git @args 2>&1
        $code = $LASTEXITCODE
        $texte = (@($brut) | ForEach-Object { "$_" }) -join "`n"
        return @{ Code = $code; Sortie = $texte }
    }
    finally { $ErrorActionPreference = $ancien }
}

# --- Python ------------------------------------------------------------------
function Resolve-Python {
    foreach ($c in @("python.exe", "py.exe")) {
        $t = Get-Command $c -ErrorAction SilentlyContinue
        if ($t) { return $t.Source }
    }
    $local = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Python\pythoncore-*\python.exe") -ErrorAction SilentlyContinue |
             Sort-Object FullName -Descending | Select-Object -First 1
    if ($local) { return $local.FullName }
    return $null
}

$python = Resolve-Python
if (-not $python) { Write-Journal "ECHEC : Python introuvable."; exit 2 }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Journal "ECHEC : git introuvable."; exit 2 }

Write-Journal "--- Passage demarre (mode mixte) ---"

# --- 1. Clone dedie, aligne sur la derniere version publiee -------------------
if (-not (Test-Path (Join-Path $clone ".git"))) {
    Write-Journal "Creation du clone dedie : $clone"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $clone) | Out-Null
    $r = Invoke-Git clone --quiet $Depot $clone
    if ($r.Code -ne 0) { Write-Journal "ECHEC du clone : $($r.Sortie)"; exit 3 }
}
Push-Location $clone
try {
    # On recupere code ET memoire depuis GitHub. `reset --hard` est volontaire : la
    # version distante fait foi, c'est ce qui garantit l'absence de doublons.
    $r = Invoke-Git fetch --quiet origin main
    if ($r.Code -ne 0) {
        Write-Journal "AVERTISSEMENT : fetch impossible ($($r.Sortie)). On poursuit avec la copie locale."
    } else {
        Invoke-Git reset --hard --quiet origin/main | Out-Null
    }
    $version = (Invoke-Git rev-parse --short HEAD).Sortie.Trim()
    Write-Journal "Code et memoire a la version $version"

    # --- 2. Identifiants, lus depuis le dossier de travail --------------------
    # Un seul .env fait reference : celui du projet. Le clone n'en recoit pas de copie,
    # pour ne pas disperser vos jetons sur le disque.
    $envFile = Join-Path $Projet ".env"
    if (-not (Test-Path $envFile)) { Write-Journal "ECHEC : .env introuvable dans $Projet"; exit 4 }
    foreach ($ligne in Get-Content $envFile -Encoding UTF8) {
        $l = $ligne.Trim()
        if (-not $l -or $l.StartsWith("#") -or -not $l.Contains("=")) { continue }
        $nom = $l.Substring(0, $l.IndexOf("=")).Trim()
        $val = $l.Substring($l.IndexOf("=") + 1).Trim().Trim('"').Trim("'")
        if ($nom -and $val) { Set-Item -Path "Env:$nom" -Value $val }
    }

    # --- 3. Execution ---------------------------------------------------------
    $env:JOB_ALERT_STATE = Join-Path $clone "seen_jobs.json"
    $env:PYTHONIOENCODING = "utf-8"
    # Sans ceci, Python tamponne sa sortie quand elle est redirigee et les lignes de journal
    # arrivent par paquets de plusieurs kilo-octets : le journal retarde sur la realite, ce qui
    # gene le diagnostic en direct et, si un passage est interrompu, perd les dernieres lignes.
    $env:PYTHONUNBUFFERED = "1"
    # PowerShell decode la sortie d'un programme externe avec l'encodage de la console
    # et non celui du programme : sans cette ligne les accents arrivent mutiles.
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8

    $arguments = @((Join-Path $clone "job_alert.py"))
    if ($DryRun)       { $arguments += "--dry-run" }
    if ($Heures -gt 0) { $arguments += @("--hours", $Heures) }

    & $python @arguments 2>&1 | ForEach-Object { Add-Content -Path $journal -Encoding utf8 -Value $_ }
    $code = $LASTEXITCODE

    # --- 4. Partage de la memoire --------------------------------------------
    if ($DryRun) {
        Write-Journal "Passage a blanc : memoire non partagee."
    } elseif ((Invoke-Git status --porcelain seen_jobs.json).Sortie.Trim()) {
        Invoke-Git config user.name  "job-alert-agent (local)" | Out-Null
        Invoke-Git config user.email "nha-afk@users.noreply.github.com" | Out-Null
        $pousse = $false
        foreach ($essai in 1..3) {
            Invoke-Git add seen_jobs.json | Out-Null
            Invoke-Git commit --quiet -m "Memoire de l'agent (local) [skip ci]" | Out-Null
            if ((Invoke-Git push --quiet origin HEAD:main).Code -eq 0) {
                Write-Journal "Memoire partagee avec GitHub (essai $essai)."
                $pousse = $true; break
            }
            # Un passage GitHub a pousse entre-temps : on rejoue par-dessus.
            Write-Journal "Push refuse, nouvelle tentative ($essai)."
            Invoke-Git fetch --quiet origin main | Out-Null
            Invoke-Git rebase --quiet -X ours origin/main | Out-Null
            Start-Sleep -Seconds (3 * $essai)
        }
        if (-not $pousse) {
            Write-Journal "AVERTISSEMENT : memoire non partagee. Certaines offres pourront etre renvoyees une fois."
        }
    } else {
        Write-Journal "Memoire inchangee."
    }
}
finally { Pop-Location }

Write-Journal "--- Passage termine (code $code) ---"

Get-ChildItem $journaux -Filter "agent-*.log" -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddMonths(-6) } |
    Remove-Item -Force -ErrorAction SilentlyContinue

exit $code
