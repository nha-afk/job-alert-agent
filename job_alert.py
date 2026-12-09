"""Agent d'alertes emploi : Investment Analyst / Associate en infrastructure -> Telegram.

Sources :
  - LinkedIn (recherche publique, sans compte)
  - Adzuna   (API officielle, gratuite ; optionnel : ADZUNA_APP_ID / ADZUNA_APP_KEY)
  - Jooble   (API officielle, gratuite ; optionnel : JOOBLE_API_KEY)

Variables d'environnement requises : TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
Usage :
  python job_alert.py            # recherche + envoi Telegram
  python job_alert.py --dry-run  # affiche les offres sans rien envoyer ni enregistrer
  python job_alert.py --test     # envoie un message de test sur Telegram
"""

from __future__ import annotations

import argparse
import html
import json
import os
import random
import re
import sys
import time
import traceback
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml
from bs4 import BeautifulSoup

try:  # Utilise le magasin de certificats du système (proxys d'entreprise, etc.)
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.yaml"
# La mémoire vit dans le dépôt par défaut (le workflow GitHub la versionne). En local,
# JOB_ALERT_STATE la déplace hors du dépôt, pour ne pas salir le dossier de travail.
STATE_PATH = Path(os.environ["JOB_ALERT_STATE"]) if os.getenv("JOB_ALERT_STATE") else ROOT / "seen_jobs.json"

STATE_RETENTION_DAYS = 30
MAX_MESSAGES_PER_RUN = 25
ERROR_ALERT_INTERVAL = timedelta(hours=24)
REPORT_HOUR = 8  # heure (Paris) d'envoi du rapport quotidien
# Le cron demande 24 passages par jour, mais GitHub Actions en abandonne la plupart sur
# les comptes gratuits (3 à 5 par jour en pratique). On n'alerte donc qu'en dessous d'un
# seuil réellement anormal, sans quoi le rapport quotidien crierait au loup chaque matin.
MIN_HEALTHY_RUNS_PER_DAY = 3

# Echeance du passage en cours, posee par main(). Permet de s'arreter proprement avant
# le delai du workflow plutot que d'etre tue en pleine course : un passage tue ne
# sauvegarde pas sa memoire, si bien que le passage suivant renvoie tout en double.
_ECHEANCE: float | None = None


def temps_ecoule() -> bool:
    """True si le budget de temps du passage est epuise."""
    return _ECHEANCE is not None and time.monotonic() >= _ECHEANCE

try:
    from zoneinfo import ZoneInfo

    PARIS = ZoneInfo("Europe/Paris")
except Exception:  # Windows sans le paquet tzdata : heure d'hiver approximative
    PARIS = timezone(timedelta(hours=1))


def _load_dotenv(path: Path) -> None:
    """Charge un fichier .env local (utile hors GitHub Actions). Les variables déjà définies priment."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
)
LINKEDIN_SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
LINKEDIN_POSTING_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"


@dataclass
class Job:
    source: str
    job_id: str
    title: str
    company: str
    location: str
    url: str
    city: str
    posted: str = ""
    description: str = ""
    unverified: bool = False  # retenue sur le seul intitulé, LinkedIn ayant refusé l'annonce

    @property
    def key(self) -> str:
        return f"{self.source}:{self.job_id}"

    @property
    def fingerprint(self) -> str:
        """Clé indépendante de la source, pour éviter les doublons LinkedIn/Jooble."""
        return "fp:" + _normalize(self.title) + "|" + _normalize(self.company)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

def fetch_linkedin(session: requests.Session, term: str, loc: dict, max_age_h: int) -> list[Job]:
    jobs: list[Job] = []
    for start in range(0, 50, 10):  # jusqu'à 5 pages de 10 résultats
        params = {
            "keywords": term,
            "location": loc["linkedin"],
            "f_TPR": f"r{max_age_h * 3600}",
            "sortBy": "DD",
            "start": start,
        }
        resp = _get_with_retry(session, LINKEDIN_SEARCH_URL, params=params, headers={"User-Agent": BROWSER_UA})
        cards = BeautifulSoup(resp.text, "html.parser").select("div.base-search-card")
        for card in cards:
            urn = card.get("data-entity-urn", "")
            job_id = urn.rsplit(":", 1)[-1]
            title = _text(card, ".base-search-card__title")
            if not job_id or not title:
                continue
            posted = card.select_one("time")
            jobs.append(Job(
                source="LinkedIn",
                job_id=job_id,
                title=title,
                company=_text(card, ".base-search-card__subtitle"),
                location=_text(card, ".job-search-card__location"),
                url=f"https://www.linkedin.com/jobs/view/{job_id}/",
                city=loc["name"],
                posted=posted.get("datetime", "") if posted else "",
            ))
        if len(cards) < 10:
            break
        _pause()
    return jobs


def fetch_adzuna(session: requests.Session, term: str, loc: dict, max_age_h: int) -> list[Job]:
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    country = loc.get("adzuna")
    if not (app_id and app_key and country):
        return []
    url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1"
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "what_phrase": term,
        "where": loc.get("adzuna_where", loc["name"]),
        "max_days_old": 1,
        "sort_by": "date",
        "results_per_page": 50,
        "content-type": "application/json",
    }
    data = _get_with_retry(session, url, params=params).json()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_h)
    jobs = []
    for r in data.get("results", []):
        created = _parse_iso(r.get("created"))
        if created and created < cutoff:
            continue
        jobs.append(Job(
            source="Adzuna",
            job_id=str(r.get("id")),
            title=_strip_tags(r.get("title", "")),
            company=(r.get("company") or {}).get("display_name", ""),
            location=(r.get("location") or {}).get("display_name", ""),
            url=r.get("redirect_url", ""),
            city=loc["name"],
            posted=r.get("created", ""),
            description=_strip_tags(r.get("description", "")),
        ))
    return jobs


def _jooble_credentials(loc: dict) -> tuple[str, str] | None:
    """Jooble délivre une clé par pays, sur un domaine régional distinct : une clé obtenue
    sur fr.jooble.org ne donne accès qu'aux offres françaises. Renvoie (domaine, clé)."""
    domain = loc.get("jooble_domain")
    key = os.getenv(f"JOOBLE_API_KEY_{domain.upper()}") if domain else None
    return (domain, key) if key else None


def fetch_jooble(session: requests.Session, term: str, loc: dict, max_age_h: int) -> list[Job]:
    creds = _jooble_credentials(loc)
    if not (creds and loc.get("jooble")):
        return []
    domain, api_key = creds
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_h)
    body = {
        "keywords": term,
        "location": loc["jooble"],
        "datecreatedfrom": (cutoff - timedelta(days=1)).strftime("%Y-%m-%d"),
        "page": "1",
    }
    resp = session.post(f"https://{domain}.jooble.org/api/{api_key}", json=body, timeout=30)
    resp.raise_for_status()
    jobs = []
    for r in resp.json().get("jobs", []):
        updated = _parse_iso(r.get("updated"))
        # Jooble ne fournit souvent que la date (heure = 00:00) : on compare alors au jour près.
        if updated and updated.time() == datetime.min.time():
            if updated.date() < cutoff.date():
                continue
        elif updated and updated < cutoff:
            continue
        jobs.append(Job(
            source=f"Jooble ({r['source']})" if r.get("source") else "Jooble",
            job_id=str(r.get("id")),
            title=_strip_tags(r.get("title", "")),
            company=r.get("company", ""),
            location=r.get("location", ""),
            url=r.get("link", ""),
            city=loc["name"],
            posted=r.get("updated", ""),
            description=_strip_tags(r.get("snippet", "")),
        ))
    return jobs


SOURCES = {"LinkedIn": fetch_linkedin, "Adzuna": fetch_adzuna, "Jooble": fetch_jooble}
SOURCE_KEYS = {"Adzuna": ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")}


def _source_available(name: str) -> bool:
    if name == "Jooble":  # au moins une clé régionale (JOOBLE_API_KEY_FR, _UK...)
        return any(k.startswith("JOOBLE_API_KEY_") and v for k, v in os.environ.items())
    return all(os.getenv(k) for k in SOURCE_KEYS.get(name, ()))


def enabled_sources() -> dict:
    """Sources utilisables : celles qui ne demandent pas de clé, ou dont les clés sont définies."""
    return {name: fetch for name, fetch in SOURCES.items() if _source_available(name)}


class DescriptionFetcher:
    """Récupère à la demande le texte complet d'une offre LinkedIn (quand l'intitulé ne suffit pas)."""

    def __init__(self, session: requests.Session, limit: int):
        self.session, self.limit = session, limit
        self.count, self.blocked = 0, False

    def __call__(self, job: Job) -> str | None:
        """Renvoie la description, ou None si elle est momentanément indisponible."""
        if job.source != "LinkedIn":
            return job.description
        if self.blocked or self.count >= self.limit:
            return None
        self.count += 1
        # LinkedIn limite fortement cet endpoint : on patiente plutôt que d'abandonner
        # au premier 429, comme le fait déjà la recherche.
        for attempt in range(1, 4):
            _pause()
            try:
                resp = self.session.get(LINKEDIN_POSTING_URL.format(job_id=job.job_id),
                                        headers={"User-Agent": BROWSER_UA}, timeout=30)
            except requests.RequestException as exc:
                log(f"  Description indisponible ({job.job_id}) : {exc}")
                return None
            if resp.status_code == 404:  # offre retirée entre-temps
                return ""
            if resp.ok:
                return _text(BeautifulSoup(resp.text, "html.parser"), ".show-more-less-html__markup")
            if resp.status_code == 429 and attempt < 3:
                wait = 15 * attempt
                log(f"  Description {job.job_id} : HTTP 429, nouvel essai dans {wait}s")
                time.sleep(wait)
                continue
            log(f"  Description indisponible ({job.job_id}) : HTTP {resp.status_code}")
            self.blocked = resp.status_code in (403, 429)
            if self.blocked:
                log("  Lecture des annonces suspendue pour ce passage.")
            return None
        return None


def _get_with_retry(session, url, *, params=None, headers=None, attempts=3) -> requests.Response:
    for attempt in range(1, attempts + 1):
        resp = session.get(url, params=params, headers=headers, timeout=30)
        if resp.status_code == 429 or resp.status_code >= 500:
            if attempt < attempts:
                wait = 10 * attempt
                log(f"  HTTP {resp.status_code} sur {url.split('?')[0]}, nouvel essai dans {wait}s")
                time.sleep(wait)
                continue
        resp.raise_for_status()
        return resp
    raise RuntimeError("unreachable")


def _pause() -> None:
    """Pause aléatoire entre deux requêtes LinkedIn, pour ne pas être bloqué.

    LinkedIn a durci ses limites fin 2026 : un rythme plus lent évite la coupure en
    cours de passage. Ajustable via la variable d'environnement LINKEDIN_PAUSE_SECONDS.
    """
    base = float(os.getenv("LINKEDIN_PAUSE_SECONDS", "6"))
    time.sleep(random.uniform(base, base * 1.8))


def _text(node, selector: str) -> str:
    el = node.select_one(selector)
    return el.get_text(" ", strip=True) if el else ""


def _strip_tags(text: str) -> str:
    return BeautifulSoup(text or "", "html.parser").get_text(" ", strip=True)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    value = re.sub(r"(\.\d{6})\d+", r"\1", value.replace("Z", "+00:00"))  # max 6 décimales
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Filtrage
# ---------------------------------------------------------------------------

class InfraFilter:
    """Décide si une offre est un poste d'Investment Analyst / Associate en infrastructure.

    Règles, dans l'ordre (voir config.yaml > job_filter) :
      1. l'intitulé doit contenir un rôle (analyst, associate…) et aucun terme exclu ;
      2. accepté d'office si l'intitulé est sans ambiguïté ("Project Finance Analyst",
         "Infrastructure Investment Associate"…) ou si l'employeur est un spécialiste de l'infrastructure ;
      3. sinon, si l'intitulé est partiellement pertinent ("Associate, Infrastructure",
         "Private Equity Associate", "Associate"…), on lit la description de l'offre pour trancher.
    """

    BARE_ROLE = re.compile(r"^\W*((senior|junior|sr|jr)\W+)?(analyst|associate|analyste)(\W+(i{1,3}|[1-3]))?\W*$", re.I)
    COMPANY_INFRA = re.compile(r"\binfra")
    # « (Base in Beijing) », « based in Dubai », « poste basé à Genève »...
    BASED_IN = re.compile(r"\bbas[ée]?d?\s+(?:in|at|à|a)\s+([^,()\-–|/]+)", re.I)

    def __init__(self, cfg: dict):
        def compile_all(key: str) -> list[re.Pattern]:
            return [re.compile(p, re.I) for p in cfg.get(key, [])]

        self.role, self.exclude = compile_all("role"), compile_all("exclude")
        self.infra_strong, self.infra = compile_all("infra_strong"), compile_all("infra")
        self.context = compile_all("investment_context")
        self.desc_infra, self.desc_investment = compile_all("description_infra"), compile_all("description_investment")
        self.specialists = [re.compile(rf"\b{re.escape(_normalize(n))}\b") for n in cfg.get("infra_specialists", [])]
        # Employeurs dont les postes sont systématiquement hors sujet (cabinets d'avocats).
        self.excluded_employers = [re.compile(rf"\b{re.escape(_normalize(n))}\b")
                                   for n in cfg.get("exclude_employers", [])]
        self.min_mentions = int(cfg.get("min_description_mentions", 2))
        self.places: set[str] = set()  # lieux acceptables, renseignés par set_places()

    def set_places(self, locations: list[dict]) -> None:
        """Mémorise les lieux surveillés (« London », « Londres », « Île-de-France »...)
        pour repérer les intitulés annonçant un poste ailleurs."""
        for loc in locations:
            for value in (loc.get("name"), loc.get("adzuna_where"), loc.get("linkedin"), loc.get("jooble")):
                for token in _normalize(value or "").split():
                    if len(token) > 2:
                        self.places.add(token)

    def elsewhere(self, title: str) -> str | None:
        """Détecte un intitulé qui annonce un poste dans une ville non surveillée.
        Adzuna peut lister sous « London, UK » un poste explicitement basé à Pékin."""
        match = self.BASED_IN.search(title)
        if not match:
            return None
        place = _normalize(match.group(1))
        if not place or any(tok and tok in place for tok in self.places):
            return None
        return match.group(1).strip()

    def priority(self, job: Job) -> int:
        """Ordre d'évaluation. Le budget de lecture des annonces est rare : on le dépense
        d'abord sur les offres les plus prometteuses (0 = la plus prometteuse)."""
        if _any(self.infra_strong, job.title) or self.is_specialist(job.company):
            return 0  # décidé sur l'intitulé seul, aucune lecture nécessaire
        if _any(self.infra, job.title):
            return 1  # « Associate, Infrastructure » : très probablement pertinent
        if _any(self.context, job.title):
            return 2  # « Private Equity Associate » : à vérifier
        return 3      # « Associate » tout court : le moins prometteur

    def is_specialist(self, company: str) -> bool:
        name = _normalize(company)
        return bool(name) and (bool(self.COMPANY_INFRA.search(name)) or any(p.search(name) for p in self.specialists))

    def is_excluded_employer(self, company: str) -> bool:
        """Un cabinet d'avocats publie des « Project Finance Associate » qui sont des
        postes de juriste : rien dans l'intitulé ne les distingue d'un poste d'investisseur."""
        name = _normalize(company)
        return bool(name) and any(p.search(name) for p in self.excluded_employers)

    def evaluate(self, job: Job, get_description) -> tuple[bool | None, str]:
        """(verdict, raison). verdict = None si la description était nécessaire mais indisponible."""
        title = job.title
        if not _any(self.role, title):
            return False, "pas un poste d'analyst/associate"
        if _any(self.exclude, title):
            return False, "intitulé exclu"
        if self.is_excluded_employer(job.company):
            return False, "employeur hors sujet (cabinet d'avocats)"
        ailleurs = self.elsewhere(title)
        if ailleurs:
            return False, f"poste basé ailleurs ({ailleurs})"
        infra_title, context_title = _any(self.infra, title), _any(self.context, title)
        if _any(self.infra_strong, title) or (infra_title and context_title):
            return True, "intitulé infrastructure"
        if self.is_specialist(job.company):
            return True, "employeur spécialiste de l'infrastructure"
        bare = bool(self.BARE_ROLE.match(title))
        if not (infra_title or context_title or bare):
            return False, "intitulé hors investissement / infrastructure"

        desc = job.description or get_description(job)
        if desc is None:
            # LinkedIn refuse de plus en plus la lecture des annonces, surtout depuis les
            # serveurs de GitHub. Rester muet ferait manquer de vraies offres : quand
            # l'intitulé porte déjà un signal « infrastructure », on la signale en la
            # marquant comme non vérifiée. Les intitulés plus faibles restent en attente.
            if infra_title:
                job.unverified = True
                return True, "intitulé infrastructure, annonce non vérifiée"
            return None, "description indisponible"
        # Les extraits Adzuna / Jooble sont courts : une seule mention suffit.
        needed = self.min_mentions if len(desc) > 1000 else 1
        infra_ok = _count(self.desc_infra, desc) >= needed
        invest_ok = _count(self.desc_investment, desc) >= needed
        if infra_title:
            return invest_ok, "description " + ("orientée investissement" if invest_ok else "sans dimension investissement")
        if context_title:
            return infra_ok, "description " + ("orientée infrastructure" if infra_ok else "sans infrastructure")
        return infra_ok and invest_ok, "description " + ("infra + investissement" if infra_ok and invest_ok
                                                         else "insuffisante")


def _any(patterns: list[re.Pattern], text: str) -> bool:
    return any(p.search(text) for p in patterns)


def _count(patterns: list[re.Pattern], text: str) -> int:
    return sum(len(p.findall(text)) for p in patterns)


# ---------------------------------------------------------------------------
# État, Telegram
# ---------------------------------------------------------------------------

def load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {"seen": {}, "last_error_alert": None}


def save_state(state: dict) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=STATE_RETENTION_DAYS)
    state["seen"] = {k: v for k, v in state["seen"].items() if _parse_iso(v) and _parse_iso(v) >= cutoff}
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")


def format_job(job: Job) -> str:
    e = html.escape
    lines = [
        f"🏗️ <b>{e(job.title)}</b>",
        f"🏢 {e(job.company or 'Entreprise non précisée')}",
        f"📍 {e(job.location or job.city)}",
        f"🌐 {e(job.source)}" + (f" · publié le {e(job.posted[:10])}" if job.posted else ""),
        f'🔗 <a href="{e(job.url, quote=True)}">Voir l\'offre</a>',
    ]
    if job.unverified:
        lines.append("❓ <i>Retenue sur l'intitulé seul : LinkedIn a refusé l'annonce, "
                     "le lien reste à vérifier.</i>")
    return "\n".join(lines)


def _digest_chunks(jobs: list[Job], limit: int = 3800) -> list[str]:
    """Liste compacte d'offres, découpée pour respecter la limite de 4096 caractères de Telegram."""
    e = html.escape
    chunks, current = [], f"➕ <b>{len(jobs)} autres nouvelles offres</b>"
    for job in jobs:
        line = f'\n• <a href="{e(job.url, quote=True)}">{e(job.title)}</a> — {e(job.company)} ({e(job.city)})'
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = ""
        current += line
    if jobs:
        chunks.append(current)
    return chunks


def send_telegram(text: str) -> bool:
    """Envoie un message. Ne lève JAMAIS : renvoie False en cas d'échec définitif.

    Un message refusé ne doit pas interrompre le passage. Auparavant, une seule
    réponse non-OK de Telegram faisait remonter une exception jusqu'au sommet :
    les offres suivantes n'étaient pas envoyées, et la mémoire n'était pas écrite,
    si bien que le passage suivant renvoyait tout en double.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        log("  Telegram non configuré (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID).")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    for attempt in range(1, 5):
        try:
            resp = requests.post(url, json=payload, timeout=30)
        except requests.RequestException as exc:
            if attempt == 4:
                log(f"  Telegram injoignable : {exc}")
                return False
            time.sleep(3 * attempt)
            continue
        if resp.ok:
            return True
        if resp.status_code == 429:
            # Telegram indique lui-même le délai ; le corps n'est pas toujours du JSON.
            wait = 5
            try:
                wait = int(resp.json().get("parameters", {}).get("retry_after", 5))
            except (ValueError, AttributeError, TypeError):
                pass
            log(f"  Telegram limite le débit, attente de {wait}s")
            time.sleep(min(wait, 60) + 1)
            continue
        if 500 <= resp.status_code < 600 and attempt < 4:
            time.sleep(3 * attempt)
            continue
        # 400 : message mal formé. Inutile de réessayer, mais le passage continue.
        log(f"  Telegram a refusé le message : HTTP {resp.status_code} {resp.text[:200]}")
        return False
    log("  Telegram : abandon après 4 tentatives.")
    return False


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------

def collect(session: requests.Session, cfg: dict, rotation: int = 0) -> tuple[list[Job], list[str]]:
    """Interroge toutes les sources. Renvoie les offres brutes et la liste des sources bloquées.

    `rotation` décale la ville de départ à chaque passage. LinkedIn coupe souvent après
    quelques requêtes : sans ce décalage, ce seraient toujours les mêmes villes de fin de
    liste qui seraient sacrifiées.
    """
    max_age_h = int(cfg.get("max_age_hours", 3))
    found: dict[str, Job] = {}
    sources = enabled_sources()
    stats = {name: {"ok": 0, "failed": 0} for name in sources}
    blocked: set[str] = set()

    locations = cfg["locations"]
    offset = rotation % len(locations) if locations else 0
    tronque = False
    for loc in locations[offset:] + locations[:offset]:
        if temps_ecoule():
            # La rotation des villes garantit qu'une ville sacrifiee ici sera la
            # premiere servie au passage suivant.
            tronque = True
            log(f"  Budget de temps epuise : collecte interrompue avant {loc['name']}.")
            break
        terms = cfg["search_terms"] + loc.get("extra_terms", [])
        for name, fetch in sources.items():
            if name in blocked:
                continue
            if name == "LinkedIn":
                # Une seule requête combinée par ville, pour limiter le nombre d'appels.
                queries = [" OR ".join(f'"{t}"' for t in terms)]
            elif name == "Adzuna":
                # Adzuna facture à l'appel : liste courte et ciblée (voir adzuna_terms).
                queries = cfg.get("adzuna_terms") or terms
            else:
                queries = terms
            for query in queries:
                try:
                    jobs = fetch(session, query, loc, max_age_h)
                    stats[name]["ok"] += 1
                except Exception as exc:  # une source en panne ne bloque pas les autres
                    stats[name]["failed"] += 1
                    log(f"  ERREUR {name} / {loc['name']} / {query}: {exc}")
                    status = exc.response.status_code if isinstance(exc, requests.HTTPError) else None
                    if status in (401, 403, 429):
                        blocked.add(name)  # inutile d'insister pendant ce passage
                        log(f"  {name} désactivé pour ce passage.")
                        break
                    continue
                for j in jobs:
                    found.setdefault(j.key, j)
                if jobs:
                    log(f"{name:8} | {loc['name']:10} | {len(jobs):3} offres | {query[:60]}")
                if name == "LinkedIn":
                    _pause()

    # `tronque` : si le budget de temps s'est epuise, l'absence de resultat n'est pas
    # un echec de source. Lever ici declenchait une fausse alerte « aucune source n'a
    # repondu » alors que rien n'avait echoue.
    if not any(st["ok"] for st in stats.values()) and not tronque:
        raise RuntimeError("Toutes les sources ont échoué.")
    failing = sorted(n for n, st in stats.items() if (st["failed"] and not st["ok"]) or n in blocked)
    if tronque:
        log("  Couverture partielle de ce passage (budget de temps).")
    return list(found.values()), failing


def _alert_once(state: dict, now: str, dry_run: bool, text: str) -> None:
    """Envoie un avertissement technique, au maximum une fois par ERROR_ALERT_INTERVAL."""
    log(text)
    last = _parse_iso(state.get("last_error_alert"))
    if dry_run or (last and datetime.now(timezone.utc) - last < ERROR_ALERT_INTERVAL):
        return
    send_telegram(text)
    state["last_error_alert"] = now
    save_state(state)


DAILY_COUNTERS = ("runs", "failures", "blocked", "found", "evaluated", "sent")


def record_run(state: dict, *, found: int = 0, evaluated: int = 0, sent: int = 0,
               failed: bool = False, blocked: bool = False) -> None:
    """Cumule les statistiques du jour. Au premier passage après REPORT_HOUR (heure de Paris),
    envoie le bilan de la veille : c'est la preuve quotidienne que l'agent tourne."""
    now_local = datetime.now(PARIS)
    today = now_local.date().isoformat()
    day = state.get("daily")
    # La journée se clôt dès que la date change, indépendamment de l'heure du rapport :
    # sinon les passages d'avant REPORT_HOUR seraient comptés sur la veille.
    if day and day["date"] != today:
        state["pending_report"] = day
        day = None
    pending = state.get("pending_report")
    if pending and now_local.hour >= REPORT_HOUR:
        send_telegram(_format_report(pending))
        state.pop("pending_report", None)
    if not day:
        day = {"date": today}
    # `setdefault` : un état écrit par une version antérieure n'a pas tous les compteurs.
    for counter in DAILY_COUNTERS:
        day.setdefault(counter, 0)
    day["runs"] += 1
    day["failures"] += int(failed)
    day["blocked"] += int(blocked)
    day["found"] += found
    day["evaluated"] += evaluated
    day["sent"] += sent
    state["daily"] = day


def _format_report(day: dict) -> str:
    day = {c: day.get(c, 0) for c in DAILY_COUNTERS} | {"date": day["date"]}
    enough = day["runs"] >= MIN_HEALTHY_RUNS_PER_DAY
    healthy = day["failures"] == 0 and day["blocked"] == 0 and enough
    date = datetime.fromisoformat(day["date"]).strftime("%d/%m/%Y")
    lines = [
        f"📊 <b>Rapport quotidien du {date}</b>",
        ("✅ L'agent fonctionne normalement" if healthy else "⚠️ L'agent a rencontré des difficultés")
        + f" : {day['runs']} passages.",
        f"🔎 {day['found']} offres parcourues, {day['evaluated']} nouvelles offres évaluées.",
        f"🏗️ {day['sent']} alerte(s) envoyée(s).",
    ]
    if day["failures"]:
        lines.append(f"❌ {day['failures']} passage(s) en échec : voir l'onglet Actions sur GitHub.")
    if day["blocked"]:
        lines.append(f"🚧 {day['blocked']} passage(s) où une source a coupé en cours de route : "
                     "la couverture de ces passages est partielle.")
    if not enough:
        lines.append(f"ℹ️ Moins de {MIN_HEALTHY_RUNS_PER_DAY} passages : GitHub a pu suspendre les exécutions "
                     "planifiées (onglet Actions, bouton « Enable workflow »).")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="n'envoie rien et n'enregistre pas l'état")
    parser.add_argument("--test", action="store_true", help="envoie un message de test sur Telegram")
    parser.add_argument("--hours", type=int, help="remplace max_age_hours de config.yaml")
    parser.add_argument("--verbose", action="store_true", help="affiche la décision prise pour chaque offre")
    args = parser.parse_args()

    if args.test:
        send_telegram("✅ L'agent d'alertes emploi est bien connecté à Telegram.")
        log("Message de test envoyé.")
        return 0

    if not args.dry_run and not (os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID")):
        log("TELEGRAM_BOT_TOKEN et TELEGRAM_CHAT_ID doivent être définis (ou utilisez --dry-run).")
        return 2

    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    if args.hours:
        cfg["max_age_hours"] = args.hours
    state = load_state()
    seen = state["seen"]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    session = requests.Session()

    global _ECHEANCE
    budget = int(cfg.get("max_runtime_minutes", 0))
    if budget > 0:
        _ECHEANCE = time.monotonic() + budget * 60

    rotation = int(state.get("rotation", 0))
    state["rotation"] = rotation + 1

    try:
        jobs, failing = collect(session, cfg, rotation)
    except RuntimeError as exc:
        log(str(exc))
        _alert_once(state, now, args.dry_run, "⚠️ Agent d'alertes emploi : aucune source n'a répondu "
                    "lors du dernier passage. Consultez les logs si cela persiste.")
        if not args.dry_run:
            record_run(state, failed=True)
            save_state(state)
        # Code 0 volontairement : une source bloquee par LinkedIn ou une API
        # momentanement indisponible sont des conditions EXTERNES, pas des pannes
        # du code. Les marquer en echec rendait l'onglet Actions rouge sans qu'il
        # y ait quoi que ce soit a corriger, et noyait les vraies erreurs. Le
        # probleme reste signale par l'alerte Telegram et par le rapport quotidien.
        return 0
    if failing:
        others = [n for n in enabled_sources() if n not in failing]
        if others:
            # Blocage PARTIEL : une autre source a repondu, la couverture est assuree.
            # On ne previent PAS sur Telegram. Depuis les serveurs de GitHub, LinkedIn
            # est bloque a chaque passage : alerter quotidiennement pour une situation
            # connue et sans remede noierait les vraies alertes. Le rapport quotidien
            # en rend compte via le compteur « blocked ».
            log(f"Source(s) bloquée(s) : {', '.join(failing)}. "
                f"Les autres sources ({', '.join(others)}) ont pris le relais.")
        else:
            # Plus aucune source active : la couverture du passage est nulle, il faut prevenir.
            _alert_once(state, now, args.dry_run,
                        f"⚠️ Agent d'alertes emploi : {', '.join(failing)} bloquée lors du dernier "
                        "passage, et c'était la seule source active : aucune offre n'a pu être "
                        "collectée. Ajoutez une clé Adzuna ou Jooble pour ne plus en dépendre.")

    # Chaque offre n'est évaluée qu'une fois : acceptée ou rejetée, elle est mémorisée.
    job_filter = InfraFilter(cfg.get("job_filter", {}))
    job_filter.set_places(cfg["locations"])
    fetcher = DescriptionFetcher(session, int(cfg.get("max_description_fetches", 30)))
    unseen = [j for j in jobs if j.key not in seen]
    decided: list[Job] = []
    accepted: dict[str, Job] = {}
    for job in sorted(unseen, key=lambda j: (job_filter.priority(j), j.source != "LinkedIn")):
        if temps_ecoule() and not fetcher.blocked:
            # Les offres non evaluees ne sont pas memorisees : elles seront reprises
            # au passage suivant. L'ordre de priorite garantit que ce sont les moins
            # prometteuses qui restent.
            fetcher.blocked = True
            log("  Budget de temps epuise : lecture des annonces interrompue.")
        verdict, reason = job_filter.evaluate(job, fetcher)
        # Les offres retenues sont TOUJOURS tracees : sans cela, le journal d'un passage
        # reel ne dit pas ce qui a ete envoye, et seul un passage a blanc l'indiquait.
        # Les rejets et les indecis restent reserves a --verbose, pour limiter le bruit.
        if verdict or args.verbose:
            mark = {True: "OK ", False: "-- ", None: "?? "}[verdict]
            log(f"{mark}{job.title[:70]:70} | {job.company[:30]:30} | {reason}")
        if verdict is None:
            continue  # réévaluée au prochain passage
        decided.append(job)
        if verdict and job.fingerprint not in seen:
            accepted.setdefault(job.fingerprint, job)
    new_jobs = list(accepted.values())
    log(f"{len(unseen)} offres non vues, {len(decided)} évaluées "
        f"({fetcher.count} descriptions lues), {len(new_jobs)} retenues.")

    to_send, overflow = new_jobs[:MAX_MESSAGES_PER_RUN], new_jobs[MAX_MESSAGES_PER_RUN:]
    for job in to_send:
        if args.dry_run:
            print("\n" + format_job(job))
            continue
        send_telegram(format_job(job))
        time.sleep(1.1)
    # Au-delà de MAX_MESSAGES_PER_RUN, on regroupe les offres dans des messages récapitulatifs.
    for chunk in _digest_chunks(overflow):
        if args.dry_run:
            print("\n" + chunk)
        else:
            send_telegram(chunk)
            time.sleep(1.1)

    if not args.dry_run:
        for job in decided:
            seen[job.key] = now
        for job in new_jobs:
            seen[job.fingerprint] = now
        record_run(state, found=len(jobs), evaluated=len(decided), sent=len(new_jobs),
                   blocked=bool(failing))
        save_state(state)
    return 0


def _principal() -> int:
    """Enveloppe `main` : une exception imprévue est signalée proprement au lieu
    de remonter une trace d'appels brute, et le passage suivant reprendra.

    Sans ce filet, un bogue ou une réponse inattendue d'une source faisait échouer
    le passage sans message compréhensible sur Telegram.
    """
    try:
        return main()
    except KeyboardInterrupt:
        log("Interrompu.")
        return 130
    except Exception as exc:  # noqa: BLE001 - on veut vraiment tout attraper ici
        log(f"Erreur inattendue : {type(exc).__name__} : {exc}")
        traceback.print_exc()
        # On tente d'avertir, sans exiger que cela réussisse.
        try:
            etat = load_state()
            # _alert_once applique lui-même la limite d'un avertissement par 24 h.
            _alert_once(etat, datetime.now(timezone.utc).isoformat(timespec="seconds"), False,
                        "⚠️ Agent d'alertes emploi : erreur inattendue lors du dernier passage "
                        f"({type(exc).__name__}). Le passage suivant reprendra normalement ; "
                        "consultez les logs si cela se répète.")
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(_principal())
