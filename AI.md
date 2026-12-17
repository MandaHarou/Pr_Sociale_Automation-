# Plan d'action — Exploitation & Automatisation PR.SOCIAL (Instagram)

Ce document définit le plan d'action opérationnel et technique pour exploiter la documentation officielle PR.SOCIAL ([Pr_sociale.md](file:///home/harou/PrSocial/Pr_sociale.md)) avec ce projet Python + Playwright.

---

## 1. Architecture du dépôt

| Fichier | Rôle |
| :--- | :--- |
| [prsocial_client.py](file:///home/harou/PrSocial/prsocial_client.py) | Client HTTP API v1 (`RateLimiter` à 2 seaux 58 req/min, cooldowns par service/compte, normalisation d'identités, gestion d'erreurs). |
| [ig_executor.py](file:///home/harou/PrSocial/ig_executor.py) | Exécuteur Instagram via Playwright avec profils Chromium persistants (`profiles/<username>/`), import de session `sessionid` et détection d'états (`done`, `broken_link`, `account_blocked`, `transient_error`). |
| [pr_bot.py](file:///home/harou/PrSocial/pr_bot.py) | Orchestrateur CLI (`doctor`, `status`, `sync`, `login`, `run`) : vérifications, confirmations, sélection des comptes éligibles, batch `/getOrders` + `/report`, journalisation `earnings_log.csv`. |
| [tests/test_bot.py](file:///home/harou/PrSocial/tests/test_bot.py) | Suite de tests unitaires (client, normalisation, proxies, confirmations, routage TTL, `skipped`, `doctor`). |
| `.env` / [`.env.example`](file:///home/harou/PrSocial/.env.example) | Stocke `PRSA_TOKEN` (jamais suivi par Git). |
| `accounts.json` / [accounts.example.json](file:///home/harou/PrSocial/accounts.example.json) | Liste des comptes Instagram locaux, proxies, pays et paramètres de rythme. |

---

## 2. Plan d'action en 4 phases

### Phase 1 — Mise en place & Diagnostic (avant toute exécution)
1. **Environnement & Dépendances :** Utiliser `.venv` avec `requirements.txt` (`requests`, `playwright`) et Chromium Playwright installé.
2. **Validation API & Flotte (`doctor`) :**
   - Vérifier que `.env` contient un `PRSA_TOKEN` valide (`prsa_...`).
   - Tester `GET /health` (`redis == true`) et `GET /services` (vérifier que la plateforme `instagram` est autorisée sur la clé).
   - Initialiser `accounts.json` à partir de `accounts.example.json` si absent (`doctor --init`).
3. **Synchronisation (`sync`) :**
   - Envoyer les comptes vers `POST /accounts/add` avec normalisation (`^[a-z0-9][a-z0-9._]{0,29}$`) et `country` (ISO-2) si proxy géolocalisé.
   - Surveiller `check_status` via `status` : seuls les comptes `passed` (ou `skipped`) recevront des ordres si `check_mode` est actif. Re-lancer `sync` si des comptes restent bloqués en `none`.
4. **Sessions Instagram sans re-saisie (`login`) :**
   - Soit connexion interactive unique dans Chromium (`python pr_bot.py login <username>`), persistée dans `profiles/<username>/`.
   - Soit injection directe du cookie `sessionid` (`python pr_bot.py login <username> --sessionid <valeur>`) sans saisir mot de passe/2FA dans le navigateur.

### Phase 2 — Activation & Confirmation Instagram
1. **Examen du 1er Like :**
   - Le bot détecte automatiquement via `GET /accounts/confirm` les comptes non confirmés ayant une session locale valide et un `check_status != "failed"`.
   - Il tente d'abord `GET /getOrder` sur le service `like` actif détecté via `GET /services` ; en cas de `empty`, il bascule sur `GET /accounts/confirm?post=1` (et `fresh=1` si une fenêtre `waiting` a expiré).
   - Pendant `checking`, attendre `retry_after` (~60 s). En `failed`, respecter le `retry_after` renvoyé avant de retenter.
2. **Dry-run obligatoire :**
   - Exécuter `python pr_bot.py run --dry-run --once` pour vérifier les comptes éligibles, les services disponibles et les quotas avant le lancement réel.

### Phase 3 — Production, Pacing & Protection des gains
1. **Priorisation des tâches :**
   - Traiter en priorité les services Instagram disponibles les plus rémunérateurs (`follow` avant `like` si `prefer_follow_first=true`), en calculant le potentiel réel à partir des `reward` de `GET /services`.
2. **Respect strict des limites PR.SOCIAL :**
   - **Seaux séparés :** `/report`, `/check`, `/ignore`, `/cancel` utilisent un seau dédié (58 req/min) distinct de `/getOrders`, `/services`, `/accounts/limits`.
   - **TTL 600 s (`ttl_safety_sec=520`) :** Tout ordre restant dans un batch au-delà de 520 s est immédiatement libéré via `GET /ignore` avant expiration.
   - **Exploitation de `skipped` :** Les comptes freinés renvoyés par `POST /getOrders` (`account_limit` / `account_paused`) sont mis en pause locale selon `retry_after`.
   - **Reporting résilient :** `POST /report` étant idempotent, les erreurs transitoires (`server_error`, `service_unavailable`, `429`) sont retentées dans la limite du TTL restant pour éviter toute perte de récompense.
3. **Routage exact des échecs :**
   - Lien mort / page indisponible / compte cible introuvable → `GET /cancel`.
   - Blocage IG (`try again later`, `challenge`, session expirée) ou erreur transitoire → `GET /ignore` (+ pause locale 1 h si blocage compte).
4. **Suivi financier :**
   - Contrôler régulièrement `earnings_log.csv` et le tableau de bord PR.SOCIAL (les gains sont en `on_check` puis crédités une fois vus, avec un gel `SOFTWARE_HOLD` de 24–48 h UTC avant retrait).
   - Éviter de supprimer des comptes ayant gagné récemment s'ils risquent d'être bannis sur Instagram (`SOFTWARE_RETURN_NEEDED` / `return_needed`).

### Phase 4 — Évolutions possibles (hors périmètre immédiat)
- Support d'autres plateformes retournées par `GET /services` (TikTok, Twitter/X, YouTube, Telegram, Facebook) via des exécuteurs dédiés.
- Support du module Website Traffic (`/traffic/services`, `/traffic/orders`, `/traffic/take`, `/traffic/report`).
- Distribution sous licence PR.SOCIAL Market via `PRSA_PROGRAM` (`X-PR-Program`).

---

## 3. Règles strictes pour l'agent / l'opérateur

- **Confidentialité :** Ne jamais lire, afficher ou committer `.env` (`PRSA_TOKEN`), `accounts.json` (proxies) ou `profiles/` (cookies).
- **Qualification des changements :** Après toute modification du code Python, exécuter `./.venv/bin/python -m unittest discover -s tests -v`.
- **Sécurité des comptes :** Toujours utiliser 1 proxy résidentiel/mobile cohérent (`country`) par compte en production multi-comptes, et respecter un `delay` ≥ 15 s + jitter aléatoire entre actions.
