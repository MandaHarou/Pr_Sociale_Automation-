# PR.SOCIAL Instagram Worker Bot

Bot d'automatisation Python + Playwright pour exécuter des tâches Instagram (`follow`, `like`) via l'**API PR.SOCIAL Worker v1** ([documentation officielle](https://api.pr.social/docs/worker)) et rapporter les résultats automatiquement.

> **Important sur le fonctionnement :**
> La clé API PR.SOCIAL (`PRSA_TOKEN`) permet de communiquer à **100 % via l'API** avec PR.SOCIAL (synchronisation des comptes, récupération des ordres, quotas, validation et paiements), sans jamais passer par le site web PR.SOCIAL.
> En revanche, PR.SOCIAL vérifie directement sur Instagram que chaque like/follow a bien été effectué (*« paid once seen »*). Une session Instagram persistante (sauvegardée **une seule fois** dans `profiles/<username>/` ou importée via cookie `sessionid`) reste donc nécessaire pour exécuter les actions sur Instagram.

---

## 1. Prérequis

- **Python 3.10+** (testé sous Linux avec Python 3.14)
- **Connexion Internet** et accès à `https://api.pr.social/api/v1`
- **Une clé API PR.SOCIAL** (`prsa_...`) obtenue auprès du Support PR.SOCIAL (ticket sur le sujet *API key*, puis visible dans *Developer area*)
- **Un ou plusieurs comptes Instagram** publics, avec photo de profil/publications conformes aux contrôles qualité (`check_mode`)

---

## 2. Installation

```bash
# 1. Cloner ou ouvrir le dossier du projet
cd PrSocial

# 2. Créer et activer l'environnement virtuel standard
python3 -m venv .venv
source .venv/bin/activate

# 3. Installer les dépendances Python
pip install -r requirements.txt

# 4. Installer le navigateur Chromium pour Playwright
playwright install chromium
```

*(Sous Windows PowerShell, l'activation est `.venv\Scripts\Activate.ps1`.)*

---

## 3. Configuration

### 3.1 Clé API (`.env`)

Copiez le modèle `.env.example` vers `.env` et renseignez votre clé PR.SOCIAL :

```bash
cp .env.example .env
```

Éditez `.env` :

```dotenv
PRSA_TOKEN="prsa_VOTRE_CLE_API_ICI"
# PRSA_PROGRAM="monprogramme/1.0.0" # Optionnel : uniquement pour les outils vendus sur PR.SOCIAL Market
```

> Ne partagez jamais `.env` et ne le committez pas (il est ignoré par `.gitignore`).

### 3.2 Flotte de comptes & paramètres (`accounts.json`)

Copiez le modèle `accounts.example.json` vers `accounts.json` (ou lancez `python pr_bot.py doctor --init`) :

```bash
cp accounts.example.json accounts.json
```

Exemple de configuration `accounts.json` :

```json
{
  "accounts": [
    {
      "username": "mon_compte_ig",
      "country": "FR",
      "proxy": "http://utilisateur:motdepasse@ip:port",
      "enabled": true
    }
  ],
  "headless": true,
  "prefer_follow_first": true,
  "batch_size": 20,
  "poll_interval_sec": [20, 45],
  "action_jitter_sec": [2.0, 6.0],
  "ttl_safety_sec": 520
}
```

**Paramètres principaux :**
- `accounts[].username` : nom du compte Instagram (normalisé en minuscules, max 30 caractères `[a-z0-9._]`).
- `accounts[].country` : code pays ISO à 2 lettres (ex. `"FR"`, `"US"`) ou `null`. Utile pour recevoir des ordres ciblés par pays (cohérent avec le proxy).
- `accounts[].proxy` : URL proxy HTTP/SOCKS5 (`http://user:pass@host:port`) ou `null`.
- `accounts[].enabled` : `true` pour activer le compte dans le bot, `false` pour le suspendre localement.
- `headless` : `true` pour exécuter Chromium en arrière-plan, `false` pour afficher le navigateur.
- `prefer_follow_first` : priorise les services `follow` avant `like` (à récompense égale ou selon le tri de rentabilité).
- `batch_size` : nombre max d'ordres demandés par appel `/getOrders` (max API : `200`).
- `poll_interval_sec` : pause aléatoire `[min, max]` en secondes entre deux cycles.
- `action_jitter_sec` : délai aléatoire supplémentaire `[min, max]` ajouté au `delay` recommandé par l'API (15 s).
- `ttl_safety_sec` : marge de sécurité en secondes (défaut `520` < TTL API de `600` s) au-delà de laquelle les ordres restants sont libérés via `/ignore`.

---

## 4. Mise en route étape par étape

### Étape 1 — Vérifier la configuration (`doctor`)
```bash
python pr_bot.py doctor
```
Vérifie le token `PRSA_TOKEN`, la santé de l'API (`/health`), les services accessibles, la présence de `accounts.json`, Chromium et les sessions locales. Ajoutez `--init` pour générer `accounts.json` automatiquement s'il n'existe pas.

### Étape 2 — Lier les comptes à PR.SOCIAL (`sync`)
```bash
python pr_bot.py sync
```
Envoie les comptes de `accounts.json` vers `POST /accounts/add` (ou utilisez `--add user1,user2` / `--unlink user3`).

### Étape 3 — Enregistrer la session Instagram une seule fois (`login`)
Deux méthodes au choix pour ne **pas** retaper vos identifiants à chaque exécution :

1. **Connexion interactive dans Chromium (1 seule fois) :**
   ```bash
   python pr_bot.py login mon_compte_ig
   ```
   Connectez-vous à Instagram (2FA inclus) dans la fenêtre qui s'ouvre : les cookies sont sauvegardés de façon persistante dans `profiles/mon_compte_ig/`.

2. **Import direct du cookie `sessionid` (sans fenêtre de login) :**
   ```bash
   python pr_bot.py login mon_compte_ig --sessionid "VOTRE_COOKIE_SESSIONID"
   ```
   Injecte directement le cookie `sessionid` dans le profil persistant Chromium local.

### Étape 4 — Contrôler l'état et les quotas (`status`)
```bash
python pr_bot.py status
```
Affiche l'état API, les services actifs, le `check_status`, l'état de confirmation (`confirm`), les quotas horaires/journaliers (`/accounts/limits`) et le potentiel journalier estimé.

### Étape 5 — Tester à blanc puis lancer le bot (`run`)
```bash
# Simulation d'un cycle (ne prend et n'exécute aucun ordre)
python pr_bot.py run --dry-run --once

# Exécution réelle sur 1 cycle
python pr_bot.py run --once

# Boucle continue en production
python pr_bot.py run
```
Options utiles : `--headed` (afficher le navigateur), `--max-loops N` (arrêter après `N` cycles), `--config chemin.json`, `--env chemin.env`.

Les résultats sont enregistrés dans `earnings_log.csv`.

---

## 5. Dépannage rapide

- **`api_token_invalid`** : vérifiez que `.env` contient `PRSA_TOKEN="prsa_..."` sans espace superflu et que la clé n'est pas désactivée.
- **`check_status = none` ou `pending`** : relancez `python pr_bot.py sync` pour remettre en file la vérification du profil, et assurez-vous que le compte est **public**.
- **`check_status = failed`** : le profil Instagram n'a pas passé les critères qualité (avatar, abonnés, publications, compte privé ou introuvable).
- **`account_not_confirmed`** : le compte doit d'abord effectuer un premier like d'examen. Assurez-vous qu'une session locale existe (`login`) puis laissez `pr_bot.py run` gérer la confirmation automatiquement.
- **`session_expired` / `ig_block`** : le bot met le compte en pause 1 h et libère l'ordre (`/ignore`). Reconnectez le profil avec `python pr_bot.py login <username>` (ou un nouveau `--sessionid`).
- **Retraits & comptes bannis** : sur PR.SOCIAL, les gains d'un jour UTC sont gelés 24–48 h (`SOFTWARE_HOLD`). Si un compte Instagram disparaît avant retrait, régularisez via *Dashboard → Return* sur PR.SOCIAL (`SOFTWARE_RETURN_NEEDED`).

---

## 6. Tests unitaires

```bash
python -m unittest discover -s tests -v
```

---

## 7. Version Mobile Android (`.apk`)

Une application Android autonome (`Kotlin` + `Jetpack Compose` + `WebView` persistante) se trouve dans le dossier [android/](android/) :

- **Onglet Config (`Add API Key`) :** chaque utilisateur ajoute et gère sa/ses propre(s) clé(s) `PRSA_TOKEN` (`prsa_...`) avec basculement multi-clés et guide intégré.
- **Onglet Comptes :** relier/délier un compte Instagram (`/accounts/add`, `/accounts/unlink`), voir `check_status`, confirmation, quotas et connecter Instagram (1 seule fois dans la WebView).
- **Onglet Tâches :** récupérer un ordre (`/getOrder` ou examen 1er Like), exécuter dans la WebView intégrée (avec bouton d'assistance JS) et valider/libérer en 1 tap (`/check`, `/cancel`, `/ignore`) avant le TTL de 600 s.
- **Onglet Stats :** guide de démarrage rapide en 3 étapes, santé API, services actifs et cumul des résultats/gains locaux.

### Compiler l'APK sur Linux/macOS/Windows (JDK 17 + Android SDK requis)
```bash
cd android
./gradlew test assembleDebug
# ou avec Gradle système déjà installé :
gradle test assembleDebug
```
L'APK généré est disponible ici : `android/app/build/outputs/apk/debug/app-debug.apk`.
Pour l'installer sur un téléphone branché en USB (débogage USB activé) :
```bash
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```

---

## 8. Version Web + CLI dans Docker

Le projet inclut une interface Web complète (FastAPI + tableau de bord temps réel) partageant la même configuration et les mêmes profils que la CLI.

### Lancer en local (sans Docker)
```bash
./.venv/bin/python pr_bot.py web --host 127.0.0.1 --port 8000
```
Puis ouvrez `http://127.0.0.1:8000`.

### Lancer avec Docker Compose (Web + CLI)
```bash
# Construire et démarrer le conteneur (Web sur http://127.0.0.1:8000)
docker compose up -d --build

# Utiliser la CLI dans le même conteneur
docker compose exec prsocial python pr_bot.py doctor
docker compose exec prsocial python pr_bot.py status
docker compose exec prsocial python pr_bot.py sync
docker compose exec prsocial python pr_bot.py login mon_compte_ig --sessionid "VOTRE_SESSIONID"
```

> Les fichiers persistants (`data/api_keys.json`, `accounts.json`, `.env`, `earnings_log.csv`, `profiles/`) sont montés par volume pour rester partagés entre la Web UI, la CLI et les redémarrages.

Si un comportement anormal persistait à l'ouverture sur l'appareil, récupérez la trace avec 
```bash
adb logcat -d AndroidRuntime:E *:S.
```

