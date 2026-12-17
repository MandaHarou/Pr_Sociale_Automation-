# Synthèse technique — PR.SOCIAL Public API v1 (Worker)

> Référence officielle : [https://api.pr.social/docs/worker](https://api.pr.social/docs/worker)

La **PR.SOCIAL Public API v1** est une API destinée aux opérateurs de bots : vous liez une flotte de comptes de réseaux sociaux à votre clé API, récupérez des tâches (*orders* : follow, like, subscribe, view, etc.), les exécutez avec vos comptes, puis rapportez les résultats. Chaque complétion validée est créditée en USD sur votre solde PR.SOCIAL.

---

## 1. Base URL, Format & Authentification

- **Base URL :** `https://api.pr.social/api/v1`
- **Format :** JSON uniquement. Les montants (`reward`) sont en **USD**.
- **Compatibilité ascendante :** L'API peut ajouter de nouveaux champs JSON à tout moment ; le client doit parser de manière tolérante et ignorer les champs inconnus. Les changements cassants font l'objet d'une nouvelle version (`/api/v2`).
- **Authentification :** Paramètre query `api_token=prsa_...` obligatoire sur toutes les routes sauf `GET /health`.
  - Les clés sont délivrées sur demande au Support PR.SOCIAL (ticket sur le thème *API key*) et apparaissent dans la zone *Developer area*.
  - Conserver la clé côté serveur uniquement (`.env`), jamais en clair dans le code ou Git.
- **Modèle d'erreurs :**
  - Les erreurs métier reviennent en **HTTP 200** sous la forme `{"error": "code", ...}` : **toujours inspecter le champ `error`**, pas uniquement le code HTTP.
  - Les seules réponses transport non-200 documentées sont :
    - `400` `bad_json` : corps JSON invalide ou `Content-Type` manquant.
    - `404` `not_found` : route inconnue.
    - `429` : limitation IP globale (`{"error":"...","retry_after":N}` + en-tête `Retry-After`) — attendre `N` secondes avant de réessayer.
    - `500` `server_error` : erreur interne côté serveur (réessayer avec backoff).

---

## 2. Modes de fonctionnement & Cycle de vie

Deux modes partagent le même pool d'ordres :

| Mode | Méthodes | Usage recommandé |
| :--- | :--- | :--- |
| **Batch (recommandé)** | `POST /getOrders` + `POST /report` | Flottes : jusqu'à **200 ordres** pris par appel et jusqu'à **500 complétions** rapportées par appel. |
| **Single (classique)** | `GET /getOrder` + `GET /check` (+ `/ignore`, `/cancel`) | Simple ou unitaire (1 ordre pour 1 compte). |

### Cycle de vie d'une assignation
1. `POST /accounts/add` — Lier la flotte de comptes (à chaque changement de flotte).
2. `GET /services` — Sélectionner un `service_id` actif avec `available > 0`.
3. `POST /getOrders` (ou `GET /getOrder`) — Prendre des assignations `(order_id, account)`.
4. Exécuter l'action cible avec le compte assigné.
5. `POST /report` (ou `GET /check`) — Confirmer l'exécution (ou libérer avec `/ignore` ou `/cancel`).
6. Boucler en respectant `retry_after` en cas de `empty` ou `flood`.

**Règles critiques d'assignation :**
- **TTL = 600 secondes (10 minutes) :** Chaque assignation est réservée 600 s. Passé ce délai, elle expire et `/report` ou `/check` répond `order_not_taken`.
- **1 assignation active par compte (globalement) :** Un compte ne peut détenir qu'une seule assignation active à la fois, toutes clés API confondues.
- **Priorité FIFO des ordres :** Les ordres sont distribués dans l'ordre d'attente (les plus anciens d'abord). Chaque action est payée au `reward` propre à l'ordre assigné. Un même `order_id` peut être attribué à plusieurs de vos comptes différents (chacun payé séparément).

---

## 3. Limites de débit (Rate Limits) & Discipline de Pacing

| Limite | Valeur par défaut | Comportement en dépassement |
| :--- | :--- | :--- |
| Requêtes par clé / minute | **60 / min** | `{"error":"flood","retry_after":N}` |
| Requêtes par clé / jour | **50 000 / jour** | `flood` avec `retry_after` jusqu'à 00:00 UTC |
| Complétions par clé / jour | **25 000 / jour** | `flood` (`retry_after` 60 sur `/getOrder`, 3600 sur `/getOrders`) |
| Comptes actifs liés par clé | **500** *(100 dans certains profils initiaux, ajustable via Support)* | `limit_reached` par username dans `/accounts/add` |
| Usernames par `/accounts/add` ou `/unlink` | **1 000** | `too_many_accounts` |
| Ordres par `/getOrders` | **200** | Tronqué silencieusement |
| Items par `/report` | **500** | `too_many_reports` |
| Requêtes par IP (toutes clés) | ≥ limite de la clé | HTTP `429` + header `Retry-After` |

**Règles de pacing essentielles :**
- **Seaux séparés :** Les appels de finalisation/libération (`/check`, `/report`, `/ignore`, `/cancel`) disposent de leur **propre quota par minute**, indépendant de `/getOrders`, `/getOrder`, `/services`, etc. Prendre du travail ne bloque jamais le reporting.
- **Cooldown après `empty` (60 s) :**
  - `POST /getOrders` : `empty` déclenche un cooldown de 60 s sur ce `service_id` pour toute la clé.
  - `GET /getOrder` : si le service a encore des ordres ouverts incompatibles avec ce compte (déjà fait, autre pays, ignoré/annulé < 24 h), le cooldown de 60 s ne concerne que ce compte ; s'il n'y a plus aucun ordre ouvert, il s'applique à toute la clé.
  - Interroger pendant le cooldown renvoie `flood` avec le temps restant. Les autres `service_id` ne sont pas affectés.
- **Délai entre actions :** Le champ `delay` retourné par `/services` (ex. `15` secondes) indique la pause recommandée entre deux actions d'un même compte.

---

## 4. Vérification des comptes (`check_mode` & `check_status`)

Si `check_mode` est activé sur votre clé API, chaque nouveau compte est évalué automatiquement.

| `check_status` | Signification | Reçoit des ordres (`check_mode` on) |
| :--- | :--- | :--- |
| `none` | Jamais vérifié (ajouté quand `check_mode` était off) | Non |
| `pending` | En attente dans la file de vérification | Non |
| `passed` | Profil existant et conforme aux critères qualité | Oui |
| `failed` | Profil absent, suspendu ou sous les seuils qualité | **Jamais** (même avec `check_mode` off) |
| `skipped` | Plateforme sans vérificateur auto (ex. Facebook, Telegram) | Oui |

**Valeurs de `check_reason` :** `account_not_found`, `account_suspended`, `quality:<ids>` (abonnés, publications, avatar, compte privé…), `admin_force_approve`, `platform_not_checkable`.

> **Astuce :** Re-soumettre la même liste à `POST /accounts/add` remet en file de vérification les comptes en statut `none` ou `pending` (`already_yours` + `check_queued`).

---

## 5. Spécificités Instagram

### 5.1 Confirmation initiale par un premier « Like »
Un compte Instagram ne reçoit des tâches `follow` (et des `like` au-delà du premier) qu'après confirmation. Le premier like fait office d'examen :

| `confirm.state` | Signification | Action attendue |
| :--- | :--- | :--- |
| `none` | Non confirmé | Prendre un ordre like normal (`how: like_task`) |
| `waiting` | Un post PR.SOCIAL est assigné (`post_url`, `until`) | Liker ce post avant `until` (`how: post`) |
| `checking` | Premier like en cours de vérification | Réinterroger après `retry_after` (~60 s) |
| `failed` | Le dernier like n'a pas été détecté | Retenter après `retry_after` |
| `confirmed` | Like détecté (`confirmed_at`) | Compte actif sur tous les services |

- S'il n'y a pas d'ordres like disponibles, appeler `GET /accounts/confirm?post=1` (et `fresh=1` pour obtenir une nouvelle fenêtre sur un compte `waiting`).

### 5.2 Unicité & Propriété
- Un compte déjà lié par un utilisateur sur le site est rejeté dans `on_site`.
- Un compte **confirmé** sous une autre clé API reste bloqué dans `taken` jusqu'à ce que son opérateur le délie (`unlink`). Un compte ajouté mais jamais confirmé est retenu 1 jour maximum.
- Identification par **ID numérique Instagram** : renommer le pseudo ne change pas l'identité historique du compte.
- Un compte **privé** ne peut pas être vérifié et ne reçoit aucune tâche tant qu'il n'est pas repassé public puis ré-ajouté.

### 5.3 Paiement « Paid once seen » & Limites de rythme
- Sur Instagram, `/report` et `/check` renvoient `status: "on_check"`. La récompense est créditée dès que le vérificateur constate le like (quelques minutes) ou le follow (quelques heures).
- Ne pas annuler/retirer le like ou le follow après exécution. Si un post reçoit trop de likes pour être vérifié, la tâche est clôturée non payée sans pénaliser le compte.
- Les actions non vérifiables (commentaires, partages…) ne sont pas proposées aux bots (`service_not_for_software`).
- **Pace / Quotas (`/accounts/limits`) :**
  - Chaque compte a un délai inter-actions, un plafond horaire et un plafond journalier (réduits de moitié durant la 1ère semaine : `warmup`).
  - Après plusieurs actions consécutives non détectées, le compte passe en repos (`rest_until`).
  - En cas de dépassement : `account_limit` (`limit: pace | hour | day`) ou `account_paused` avec `retry_after`. Dans `POST /getOrders`, ces comptes sont listés dans `skipped`.

### 5.4 Retraits, Gel 24–48 h & Déliement (`/accounts/unlink`)
- **Gel (`SOFTWARE_HOLD`) :** Les gains d'un jour UTC deviennent retirables une fois le jour UTC suivant écoulé (fenêtre de 24–48 h). Une clé bloquée pour mauvais travail perd les fonds encore gelés.
- **Contrôle de vie au retrait :** Si des comptes ayant généré des gains depuis le dernier retrait ne sont pas vus actifs récemment, le retrait renvoie `SOFTWARE_CHECKING` (réessayer quelques minutes plus tard). Si un compte a été banni/supprimé sur Instagram, le retrait répond `SOFTWARE_RETURN_NEEDED` avec la somme à restituer via *Dashboard → Return* avant de pouvoir retirer.
- **Unlink :** Un compte vivant ou sans gains récents est délié gratuitement. Un compte disparu renvoie `return_needed` (`{username, sum}`).

---

## 6. Normalisation d'identité

Tous les usernames acceptent `Nom`, `@Nom`, ou une URL de profil (dernier segment du chemin).
- **Règle générale :** minuscules, `@` initial retiré, caractères `a-z 0-9 . _ -`, commence par lettre/chiffre, **max 100 caractères**.
- **Règle Instagram :** minuscules, `@` initial retiré, caractères `a-z 0-9 . _` uniquement, commence par lettre/chiffre, **max 30 caractères**.

---

## 7. Référentiel des Endpoints Worker API

| Méthode | Endpoint | Rôle | Paramètres / Corps clés |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Santé API & Redis (sans `api_token`) | Retourne `ok`, `service`, `version`, `redis` |
| `GET` | `/services` | Liste des services actifs | Retourne `services[]`: `service_id`, `name`, `platform`, `action`, `reward`, `available`, `delay` |
| `POST` | `/accounts/add` | Lier jusqu'à 1 000 comptes | `{"platform": "...", "usernames": ["...", {"username":"...","country":"US"}]}` |
| `GET` | `/accounts/confirm` | État de confirmation IG | `usernames` (≤500), `post=1`, `fresh=1` |
| `GET` | `/accounts/limits` | Quotas horaires/journaliers IG | `usernames` (≤500) ou `page` (`more: true/false`) |
| `GET` | `/accounts` | Lister les comptes liés | `platform`, `status` (`active\|unlinked\|banned`), `page`, `limit` (≤500) |
| `POST` | `/accounts/unlink` | Délier jusqu'à 1 000 comptes | `{"platform": "...", "usernames": [...]}` |
| `POST` | `/getOrders` | Prendre jusqu'à 200 ordres (batch) | `{"service_id": int, "count": 1..200}` → `issued`, `ttl`, `orders[]`, `skipped[]` |
| `POST` | `/report` | Valider jusqu'à 500 ordres (idempotent) | `{"reports": [{"order_id": int, "account": "..."}]}` → `settled`, `results[]` |
| `GET` | `/getOrder` | Prendre 1 ordre (single) | `service_id`, `account_identity` → `response: {id, url, reward, retry_after}` |
| `GET` | `/check` | Valider 1 ordre (idempotent) | `order_id`, `account_identity` |
| `GET` | `/ignore` | Libérer 1 ordre (caché ~24 h pour ce compte) | `order_id`, `account_identity` |
| `GET` | `/cancel` | Libérer 1 ordre car lien mort/privé/cassé | `order_id`, `account_identity` |

---

## 8. Autres modules documentés (Référence)

### 8.1 Website Traffic (`/traffic/*`)
Permet de livrer du trafic web sans lier de comptes sociaux (ordre pris en entier avec pays/source spécifiés dans le nom du service) :
- `GET /traffic/services`, `GET /traffic/orders`, `POST /traffic/take` (≤100), `POST /traffic/report` (≤100, `delivered` cumulatif + `done: true`), `GET /traffic/taken`, `POST /traffic/release`.
- Erreurs spécifiques : `traffic_not_on_key`, `order_not_found`, `order_closed`, `order_taken`, `delivered_went_down`, `busy`, `order_ids_required`, `too_many_orders`.

### 8.2 Programmes vendus sur Market
En-tête HTTP optionnel sur chaque requête : `X-PR-Program: <code-market>/<version>` (ex. `fleetbox/1.3.0`).
Erreurs associées : `program_not_bought`, `program_updates_ended`, `program_version_unknown`, `program_not_on_sale`, `program_removed`, `program_header`.

---

## 9. Codes d'erreur principaux

- **Authentification / Clé :** `api_token_invalid`, `platform_not_allowed`, `service_unavailable`.
- **Débit / Pool :** `flood` (`retry_after`), `empty` (`retry_after: 60`), `server_error`, `bad_json` (400), `not_found` (404).
- **Comptes :** `platform_invalid`, `account_identity_invalid`, `account_not_linked`, `account_check_pending`, `account_check_failed`, `account_not_confirmed`, `confirm_unavailable`, `account_limit`, `account_paused`, `usernames_required`, `too_many_accounts`.
- **Ordres / Rapports :** `service_id_invalid`, `service_not_for_software`, `order_not_taken`, `completion_not_registered`, `reports_required`, `too_many_reports`, `invalid_item`.
