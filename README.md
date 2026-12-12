# Agent d'alertes emploi : Investment Analyst / Associate en infrastructure → Telegram

Toutes les heures, l'agent cherche les **nouvelles offres** d'Investment Analyst / Associate
**en investissement d'infrastructure**, publiées depuis moins de 3 h, à
**Paris, Londres, Casablanca, Lagos et Cape Town**. Il vous envoie chaque nouvelle offre sur Telegram,
une seule fois.

Structures visées : fonds de private equity infrastructure, équipes infrastructure des fonds souverains,
banques d'investissement (infrastructure, project finance, power & utilities), DFI et toute autre
structure dotée d'une équipe d'investissement en infrastructure.

**Comment l'agent décide qu'une offre est « infrastructure »** :
1. L'intitulé doit viser un poste d'analyst / associate. Sont aussi reconnus « chargé d'investissement »
   et « Investment Officer / Executive / Professional ». Les stages, les postes de VP / Director et plus,
   ainsi que les postes IT, ingénierie, audit, etc. sont exclus.
2. Il retient d'office les intitulés sans ambiguïté (« Infrastructure Investment Associate »,
   « Project Finance Analyst », « Associate, Infrastructure Credit »…), ainsi que les postes chez un investisseur
   spécialisé en infrastructure (Meridiam, Africa50, AIIM, InfraCo, Antin, Stonepeak…).
3. Si l'intitulé est ambigu (« Associate, Infrastructure », « Private Equity Associate », simple « Associate »…),
   l'agent **lit l'annonce complète**. Il ne la retient que si elle traite à la fois d'infrastructure et
   d'investissement. Cela écarte par exemple les postes « IT infrastructure » et les fonds de PE généralistes.

| Source | Accès | Villes couvertes |
|---|---|---|
| LinkedIn | recherche publique, sans compte | les 5 villes |
| Adzuna (agrège Indeed, Totaljobs, sites carrières…) | clé API gratuite, optionnelle | Paris, Londres, Cape Town |
| Jooble (agrège des centaines de job boards) | clé API gratuite, optionnelle | les 5 villes |

Exemple de message reçu :

```
🏗️ Associate, Infrastructure Credit
🏢 GIC
📍 London, England, United Kingdom
🌐 LinkedIn · publié le 2026-09-18
🔗 Voir l'offre
```

---

## 1. Créer le bot Telegram (5 min)

1. Dans Telegram, ouvrez **@BotFather**, envoyez `/newbot` et suivez les instructions.
   BotFather vous donne un **token** (du type `123456789:AA...`) : c'est votre `TELEGRAM_BOT_TOKEN`.
2. Ouvrez la conversation avec votre nouveau bot et envoyez-lui un message quelconque (« bonjour »).
3. Dans un navigateur, ouvrez `https://api.telegram.org/bot<VOTRE_TOKEN>/getUpdates`
   et repérez `"chat":{"id": 123456789 ...}`. Ce nombre est votre `TELEGRAM_CHAT_ID`.

## 2. (Recommandé) Ajouter des sources

Sans ces clés, l'agent ne repose que sur LinkedIn, qui bloque de plus en plus souvent les
requêtes automatisées. Ces deux API sont officielles et prévues pour cet usage.

**Adzuna** — <https://developer.adzuna.com/signup>
Une seule paire de clés (`app_id` + `app_key`) couvre tous les pays. Le formulaire demande un
nom d'organisation et un site web : indiquez votre nom et votre profil LinkedIn. Choisissez
l'usage **« Personal job search »** — c'est la catégorie gratuite qui correspond à votre cas ;
l'analyse commerciale et la prospection exigent un accord écrit payant. Aucune carte bancaire
n'est demandée et la clé est délivrée immédiatement.

**Jooble** — une clé **par pays**, sur le domaine du pays
Une clé obtenue sur `jooble.org` ne donne accès qu'aux offres américaines. Pour chaque pays
voulu, remplissez le formulaire sur son domaine ; la clé arrive **par e-mail** (pensez aux
indésirables) :

| Ville | Formulaire | Variable à renseigner |
|---|---|---|
| Paris | `fr.jooble.org/api/about` | `JOOBLE_API_KEY_FR` |
| Londres | `uk.jooble.org/api/about` | `JOOBLE_API_KEY_UK` |
| Casablanca | `ma.jooble.org/api/about` | `JOOBLE_API_KEY_MA` |
| Lagos | `ng.jooble.org/api/about` | `JOOBLE_API_KEY_NG` |
| Cape Town | `za.jooble.org/api/about` | `JOOBLE_API_KEY_ZA` |

Ajoutez les pays un par un : une ville sans clé Jooble reste couverte par LinkedIn.
Jooble ne publie ni ses quotas, ni ses délais, ni le détail de sa gratuité ; le formulaire du
pays concerné fait foi.

## 3. Déployer sur GitHub Actions (gratuit, tourne même PC éteint)

1. Créez un dépôt sur GitHub, **public de préférence**. Les minutes d'Actions sont illimitées
   pour un dépôt public. En privé, le quota gratuit (2 000 min/mois) est juste suffisant pour un
   passage par heure. Le dépôt ne contient aucun secret : les clés restent dans les *Secrets*.
2. Envoyez-y le contenu de ce dossier :
   ```bash
   git init && git add . && git commit -m "Job alert agent" && git branch -M main
   ```
   ```bash
   git remote add origin https://github.com/<vous>/<depot>.git && git push -u origin main
   ```
3. Sur GitHub, allez dans **Settings → Secrets and variables → Actions → New repository secret**
   et ajoutez `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHAT_ID`, ainsi que `ADZUNA_APP_ID`,
   `ADZUNA_APP_KEY` et les `JOOBLE_API_KEY_<PAYS>` si vous les avez.
4. Allez dans l'onglet **Actions**, activez les workflows si GitHub le demande, puis ouvrez
   **Job alerts → Run workflow** pour un premier passage manuel.

L'agent tourne ensuite automatiquement toutes les 3 heures.

> **Pourquoi 3 heures et non 1.** Un passage dure 5 à 10 minutes, à cause des temporisations
> que LinkedIn impose. Au rythme horaire, mesuré le 11 décembre 2026 : sur 10 passages, 5 ont
> été interrompus — 3 par la mise en veille du PC survenue en cours de route, 2 par un réseau
> pas encore remonté après un réveil. Un rythme horaire sollicite en outre assez LinkedIn pour
> que votre propre adresse finisse bloquée. La fenêtre de recherche étant de 14 heures, trois
> heures d'écart ne font rien perdre.

## 4. Mode mixte : GitHub **et** votre PC Windows

```bash
python -m pip install -r requirements.txt
```

Copiez `.env.example` en `.env`, remplissez vos clés, puis vérifiez la connexion Telegram :

```bash
python job_alert.py --test
```

### Exécution automatique (Planificateur de tâches Windows)

Les deux environnements font tourner le même agent et **partagent leur mémoire** via le
dépôt, où `seen_jobs.json` est versionné. Aucune offre n'arrive donc en double, quel que
soit celui des deux qui la trouve en premier.

Pourquoi les deux : LinkedIn répond depuis une adresse résidentielle mais bloque les
serveurs de GitHub, dont l'adresse IP change à chaque exécution et provient de plages
partagées par des milliers de robots. Et les deux sources ne se recouvrent pas du tout.

| Mesure du 2026-12-09 | LinkedIn | Adzuna | En commun |
|---|---|---|---|
| Offres (fenêtre de 14 h) | 78 | 15 | **0** |
| Employeurs distincts | 72 | 14 | **0** |
| Paris | 50 | 1 | |
| Londres | 19 | 14 | |
| Casablanca · Lagos · Cape Town | 9 | 0 | |

GitHub assure donc le socle en continu, même PC éteint ; votre PC apporte LinkedIn — et
avec lui Paris et l'Afrique — dès qu'il est allumé.

Trois scripts dans `windows/`, à lancer depuis le dossier du projet. Aucun droit
administrateur n'est requis, et aucun mot de passe n'est enregistré.

```powershell
.\windows\install-task.ps1
```

Options : `-Minutes 60` pour accélérer le rythme, `-NomTache "..."` pour renommer la tâche.

| Réglage | Valeur |
|---|---|
| Rythme | toutes les 3 heures, dès l'ouverture de session (+ 2 min, le temps que le réseau monte) |
| Rattrapage | oui — un passage manqué PC éteint est repris dès que possible |
| Si un passage traîne | abandon au bout de 30 min, 2 nouvelles tentatives espacées de 5 min |
| Mémoire | partagée avec GitHub via le dépôt (voir ci-dessous) |
| Journaux | `logs/agent-AAAA-MM.log`, purgés après 6 mois |

Pour tester sans rien envoyer sur Telegram, ou retirer la tâche :

```powershell
.\windows\run-agent.ps1 -DryRun -Heures 24
```
```powershell
.\windows\uninstall-task.ps1
```

### Comment la mémoire reste partagée

Le passage local tourne dans un **clone dédié**, sous `%LOCALAPPDATA%\job-alert-agent\repo`,
et non dans votre dossier de travail. Trois raisons : vos modifications en cours ne sont
jamais perturbées, vos commits locaux ne risquent pas d'être poussés par mégarde, et le
clone récupère à chaque passage la dernière version publiée du code.

Le déroulé d'un passage local :

1. `git fetch` puis `reset --hard origin/main` — la mémoire distante fait foi ;
2. lecture des identifiants dans le `.env` de votre dossier de travail (le clone n'en
   reçoit **pas** de copie, pour ne pas disperser vos jetons sur le disque) ;
3. exécution de l'agent, mémoire pointée sur celle du clone via `JOB_ALERT_STATE` ;
4. `commit` et `push` de la mémoire, avec 3 tentatives si un passage GitHub a poussé
   entre-temps.

Dans l'historique du dépôt, on distingue les deux origines :

```
b245051  job-alert-agent (local)   Memoire de l'agent (local) [skip ci]
3c2aea8  github-actions[bot]       Memoire de l'agent [skip ci]
```

Si le push échoue (pas d'identifiants git disponibles pour la tâche planifiée), le passage
réussit quand même : au pire quelques offres seront renvoyées une fois.

## Commandes utiles

| Commande | Effet |
|---|---|
| `python job_alert.py --dry-run` | affiche les offres trouvées sans rien envoyer |
| `python job_alert.py --dry-run --hours 72 --verbose` | idem sur 72 h, avec la décision (et sa raison) pour chaque offre |
| `python job_alert.py --test` | envoie un message de test sur Telegram |

## Personnaliser : `config.yaml`

- `search_terms` : les recherches lancées dans chaque ville.
- `locations` : ajoutez ou retirez des villes, avec `extra_terms` pour des intitulés locaux (en français, par exemple).
- `job_filter` : les règles de décision décrites plus haut.
  - `infra_specialists` : ajoutez les fonds infra que vous ciblez. Tout poste d'analyst / associate chez eux sera retenu.
  - `exclude` : retirez par exemple `director` si vous visez aussi des postes plus seniors.
  - `min_description_mentions` : augmentez cette valeur pour être plus strict sur les annonces ambiguës.
- `max_age_hours` : l'ancienneté maximale d'une offre, en heures. À ne pas réduire : voir « Délai réel » ci-dessous.

## Bon à savoir

- **Délai réel : plusieurs heures, pas une heure.** Le cron demande un passage par heure, mais
  GitHub Actions **abandonne la plupart des exécutions planifiées** sur les comptes gratuits :
  elles sont en priorité basse et sautées en période de charge. Constaté sur ce dépôt en
  novembre 2026 : **3 à 5 passages par jour** au lieu de 48, à des horaires imprévisibles, avec
  des écarts dépassant 8 h. C'est pourquoi `max_age_hours` vaut 14 : la fenêtre doit absorber
  ces trous, sans quoi des offres sont définitivement manquées.
  Accélérer le cron n'y change rien — GitHub n'en exécutera pas davantage — et expose en prime
  au blocage par LinkedIn. **Pour un rythme fiable, le Planificateur de tâches Windows
  (section 4) tient l'horaire bien mieux que GitHub**, au prix d'un PC allumé.
- **Limites de LinkedIn** : depuis fin 2026, LinkedIn coupe après quelques dizaines de requêtes, y
  compris depuis une connexion personnelle, et plus vite encore depuis les serveurs de GitHub.
  Trois réglages atténuent ce problème :
  - l'ordre des villes **tourne à chaque passage** (`rotation` dans `seen_jobs.json`), pour qu'aucune
    ville ne soit systématiquement sacrifiée quand LinkedIn coupe en cours de route ;
  - les requêtes sont espacées d'environ 6 à 11 s (`LINKEDIN_PAUSE_SECONDS` pour ajuster) ;
  - `max_description_fetches` limite le nombre d'annonces lues en entier par passage ; les offres
    non évaluées le sont au passage suivant.

  Si l'agent vous avertit malgré tout, la vraie solution est d'**ajouter une clé Adzuna ou Jooble** :
  ce sont des API officielles, prévues pour cet usage, qui prennent le relais quand LinkedIn coupe.
  À défaut, lancez l'agent depuis votre PC (section 4), où LinkedIn est plus tolérant.
- **Anti-doublons** : chaque offre, retenue ou écartée, est mémorisée 30 jours (`seen_jobs.json`).
  Elle n'est donc évaluée qu'une fois, et une annonce n'est lue en entier qu'une seule fois. Une même
  offre repérée à la fois sur LinkedIn et sur Jooble n'est envoyée qu'une fois.
- **Mémoire** : `seen_jobs.json` est **versionné dans le dépôt** et réécrit par le workflow à
  chaque passage. Il l'était auparavant dans le cache d'Actions, que GitHub efface au bout de
  7 jours : l'agent perdait alors tout souvenir, ce qui supprimait le rapport quotidien et
  faisait répéter les avertissements. Ne remettez pas ce fichier dans `.gitignore`.
- **Annonces non vérifiées** : quand LinkedIn refuse de livrer une annonce complète (fréquent
  depuis les serveurs de GitHub), une offre dont l'intitulé porte déjà un signal
  « infrastructure » est tout de même envoyée, avec la mention ❓ *« Retenue sur l'intitulé
  seul »*. Les intitulés plus faibles (« Associate » seul) restent en attente du passage suivant.
- **Cabinets d'avocats** : ils publient des « Project Finance Associate » qui sont des postes de
  juriste, indiscernables sur le seul intitulé. La liste `exclude_employers` les écarte.
- **Inactivité** : GitHub met en pause les tâches planifiées d'un dépôt public sans activité depuis
  60 jours. Les écritures de `seen_jobs.json` à chaque passage suffisent désormais à l'éviter.
- La lecture automatisée des pages LinkedIn n'est pas prévue par leurs conditions d'utilisation.
  L'agent reste volontairement discret (quelques requêtes espacées, une fois par heure, sans compte),
  mais il est destiné à un usage personnel.
