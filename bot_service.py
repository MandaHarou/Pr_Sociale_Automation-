"""Shared business services for both PR.SOCIAL CLI and FastAPI Web UI."""

from __future__ import annotations

from collections import deque
import contextlib
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import queue
import random
import threading
import time
from typing import Any
from urllib.parse import urlparse
import uuid

from ig_executor import InstagramExecutor, has_local_profile, parse_proxy
import pr_bot
from prsocial_client import (
    FatalAuthError,
    PRSocialClient,
    PRSocialError,
    TemporaryAPIError,
    _read_env_var,
    normalize_username,
)


def resolve_paths() -> dict[str, Path]:
    """Resolve runtime file/directory paths from environment variables with repo defaults."""
    return {
        "env_path": Path(os.environ.get("PRSA_ENV_PATH", ".env")),
        "config_path": Path(os.environ.get("PRSA_CONFIG_PATH", "accounts.json")),
        "profiles_dir": Path(os.environ.get("PRSA_PROFILES_DIR", "profiles")),
        "earnings_csv": Path(os.environ.get("PRSA_EARNINGS_CSV", "earnings_log.csv")),
        "keys_path": Path(os.environ.get("PRSA_KEYS_PATH", "data/api_keys.json")),
    }


def mask_token(token: str) -> str:
    """Return a non-sensitive preview of a prsa_ API key."""
    clean = (token or "").strip()
    if not clean:
        return ""
    if len(clean) <= 10:
        return "prsa_***"
    return f"{clean[:5]}...{clean[-4:]}"


def mask_proxy(proxy_url: str | None) -> str | None:
    """Mask user:password credentials in a proxy URL before sending to the Web UI."""
    if not proxy_url:
        return None
    raw = proxy_url.strip()
    if not raw:
        return None
    try:
        parsed = urlparse(raw)
        if not parsed.scheme or not parsed.hostname:
            return "***"
        port = f":{parsed.port}" if parsed.port else ""
        auth = "***@" if (parsed.username or parsed.password) else ""
        return f"{parsed.scheme}://{auth}{parsed.hostname}{port}"
    except Exception:
        return "***"


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _update_env_file(env_path: Path, updates: dict[str, str | None]) -> None:
    """Update or insert key=value pairs in a .env file while preserving other entries."""
    existing_lines: list[str] = []
    if env_path.is_file():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    handled: set[str] = set()
    new_lines: list[str] = []

    for raw_line in existing_lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(raw_line)
            continue
        key, _ = stripped.split("=", 1)
        clean_key = key.strip()
        if clean_key in updates:
            handled.add(clean_key)
            val = updates[clean_key]
            if val is not None:
                new_lines.append(f'{clean_key}="{val}"')
        else:
            new_lines.append(raw_line)

    for key, val in updates.items():
        if key not in handled and val is not None:
            new_lines.append(f'{key}="{val}"')

    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")


class ApiKeyManager:
    """Manages multiple PR.SOCIAL API keys safely and syncs the active token to .env."""

    def __init__(self, keys_path: str | Path = "data/api_keys.json", env_path: str | Path = ".env") -> None:
        self.keys_path = Path(keys_path)
        self.env_path = Path(env_path)
        self._lock = threading.Lock()

    def _load_unlocked(self) -> dict[str, Any]:
        data: dict[str, Any] = {"active_id": "", "keys": []}
        if self.keys_path.is_file():
            try:
                parsed = json.loads(self.keys_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict) and isinstance(parsed.get("keys"), list):
                    data["active_id"] = str(parsed.get("active_id", ""))
                    data["keys"] = [
                        {
                            "id": str(item.get("id", "")),
                            "label": str(item.get("label", "Clé PR.SOCIAL")),
                            "token": str(item.get("token", "")).strip(),
                        }
                        for item in parsed["keys"]
                        if isinstance(item, dict) and str(item.get("token", "")).strip().startswith("prsa_")
                    ]
            except Exception:
                pass

        if not data["keys"]:
            env_token = _read_env_var(env_path=self.env_path, env_var="PRSA_TOKEN")
            if env_token.startswith("prsa_"):
                migrated = {"id": "default", "label": "Clé principale (.env)", "token": env_token}
                data = {"active_id": "default", "keys": [migrated]}
                self._save_unlocked(data)
        elif not any(k["id"] == data["active_id"] for k in data["keys"]):
            data["active_id"] = data["keys"][0]["id"]
        return data

    def _save_unlocked(self, data: dict[str, Any]) -> None:
        _atomic_write_json(self.keys_path, data)
        try:
            os.chmod(self.keys_path, 0o600)
        except OSError:
            pass

    def _sync_active_to_env(self, token: str | None) -> None:
        if token:
            os.environ["PRSA_TOKEN"] = token
            _update_env_file(self.env_path, {"PRSA_TOKEN": token})
        else:
            os.environ.pop("PRSA_TOKEN", None)
            _update_env_file(self.env_path, {"PRSA_TOKEN": ""})

    def list_keys(self) -> dict[str, Any]:
        with self._lock:
            data = self._load_unlocked()
            active_id = data["active_id"]
            public_keys = [
                {
                    "id": item["id"],
                    "label": item["label"],
                    "masked_token": mask_token(item["token"]),
                    "active": item["id"] == active_id,
                }
                for item in data["keys"]
            ]
            active_entry = next((k for k in data["keys"] if k["id"] == active_id), None)
            return {
                "active_id": active_id,
                "has_active_token": active_entry is not None,
                "active_masked": mask_token(active_entry["token"]) if active_entry else "",
                "keys": public_keys,
            }

    def get_active_token(self) -> str:
        with self._lock:
            data = self._load_unlocked()
            active_id = data["active_id"]
            active_entry = next((k for k in data["keys"] if k["id"] == active_id), None)
            if active_entry:
                return active_entry["token"]
        return _read_env_var(env_path=self.env_path, env_var="PRSA_TOKEN")

    def add_key(self, label: str, token: str) -> dict[str, Any]:
        clean_token = (token or "").strip()
        if not clean_token.startswith("prsa_"):
            raise ValueError("La clé API PR.SOCIAL doit commencer par 'prsa_'.")
        clean_label = (label or "").strip()

        with self._lock:
            data = self._load_unlocked()
            existing = next((k for k in data["keys"] if k["token"] == clean_token), None)
            if existing is not None:
                if clean_label:
                    existing["label"] = clean_label
                data["active_id"] = existing["id"]
                chosen = existing
            else:
                key_id = uuid.uuid4().hex[:12]
                chosen = {
                    "id": key_id,
                    "label": clean_label or f"Clé {len(data['keys']) + 1}",
                    "token": clean_token,
                }
                data["keys"].append(chosen)
                data["active_id"] = key_id

            self._save_unlocked(data)
            self._sync_active_to_env(chosen["token"])
            return {
                "id": chosen["id"],
                "label": chosen["label"],
                "masked_token": mask_token(chosen["token"]),
                "active": True,
            }

    def select_key(self, key_id: str) -> dict[str, Any]:
        with self._lock:
            data = self._load_unlocked()
            match = next((k for k in data["keys"] if k["id"] == key_id), None)
            if match is None:
                raise KeyError(f"Clé introuvable: {key_id}")
            data["active_id"] = match["id"]
            self._save_unlocked(data)
            self._sync_active_to_env(match["token"])
            return {
                "id": match["id"],
                "label": match["label"],
                "masked_token": mask_token(match["token"]),
                "active": True,
            }

    def delete_key(self, key_id: str) -> dict[str, Any]:
        with self._lock:
            data = self._load_unlocked()
            remaining = [k for k in data["keys"] if k["id"] != key_id]
            if len(remaining) == len(data["keys"]):
                raise KeyError(f"Clé introuvable: {key_id}")
            data["keys"] = remaining
            if data["active_id"] == key_id:
                data["active_id"] = remaining[0]["id"] if remaining else ""
            self._save_unlocked(data)
            next_active = next((k for k in remaining if k["id"] == data["active_id"]), None)
            self._sync_active_to_env(next_active["token"] if next_active else None)
            return self.list_keys_from_data(data)

    @staticmethod
    def list_keys_from_data(data: dict[str, Any]) -> dict[str, Any]:
        active_id = data["active_id"]
        active_entry = next((k for k in data["keys"] if k["id"] == active_id), None)
        return {
            "active_id": active_id,
            "has_active_token": active_entry is not None,
            "active_masked": mask_token(active_entry["token"]) if active_entry else "",
            "keys": [
                {
                    "id": item["id"],
                    "label": item["label"],
                    "masked_token": mask_token(item["token"]),
                    "active": item["id"] == active_id,
                }
                for item in data["keys"]
            ],
        }


class ConfigManager:
    """Thread-safe reader/writer for accounts.json and optional PRSA_PROGRAM."""

    def __init__(self, config_path: str | Path = "accounts.json", env_path: str | Path = ".env") -> None:
        self.config_path = Path(config_path)
        self.env_path = Path(env_path)
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            return pr_bot.load_config(self.config_path)

    def _save_unlocked(self, cfg: dict[str, Any]) -> None:
        _atomic_write_json(self.config_path, cfg)

    def get_settings(self) -> dict[str, Any]:
        cfg = self.load()
        program = _read_env_var(env_path=self.env_path, env_var="PRSA_PROGRAM")
        return {
            "headless": bool(cfg.get("headless", True)),
            "prefer_follow_first": bool(cfg.get("prefer_follow_first", True)),
            "batch_size": int(cfg.get("batch_size", 20)),
            "poll_interval_sec": list(cfg.get("poll_interval_sec", [20, 45])),
            "action_jitter_sec": list(cfg.get("action_jitter_sec", [2.0, 6.0])),
            "ttl_safety_sec": int(cfg.get("ttl_safety_sec", 520)),
            "program_header": program,
        }

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cfg = pr_bot.load_config(self.config_path)
            if "headless" in updates:
                cfg["headless"] = bool(updates["headless"])
            if "prefer_follow_first" in updates:
                cfg["prefer_follow_first"] = bool(updates["prefer_follow_first"])
            if "batch_size" in updates:
                batch_size = int(updates["batch_size"])
                if not 1 <= batch_size <= 200:
                    raise ValueError("batch_size doit être compris entre 1 et 200.")
                cfg["batch_size"] = batch_size
            if "ttl_safety_sec" in updates:
                ttl = int(updates["ttl_safety_sec"])
                if not 60 <= ttl <= 590:
                    raise ValueError("ttl_safety_sec doit être compris entre 60 et 590.")
                cfg["ttl_safety_sec"] = ttl
            if "poll_interval_sec" in updates:
                vals = updates["poll_interval_sec"]
                if not isinstance(vals, list) or len(vals) != 2:
                    raise ValueError("poll_interval_sec doit être une paire [min, max].")
                pmin, pmax = float(vals[0]), float(vals[1])
                if pmin < 1 or pmax < pmin:
                    raise ValueError("poll_interval_sec invalide (min >= 1 et max >= min).")
                cfg["poll_interval_sec"] = [int(pmin) if pmin.is_integer() else pmin, int(pmax) if pmax.is_integer() else pmax]
            if "action_jitter_sec" in updates:
                vals = updates["action_jitter_sec"]
                if not isinstance(vals, list) or len(vals) != 2:
                    raise ValueError("action_jitter_sec doit être une paire [min, max].")
                jmin, jmax = float(vals[0]), float(vals[1])
                if jmin < 0 or jmax < jmin:
                    raise ValueError("action_jitter_sec invalide (min >= 0 et max >= min).")
                cfg["action_jitter_sec"] = [jmin, jmax]

            self._save_unlocked(cfg)

            if "program_header" in updates:
                prog = (updates.get("program_header") or "").strip()
                if prog:
                    os.environ["PRSA_PROGRAM"] = prog
                    _update_env_file(self.env_path, {"PRSA_PROGRAM": prog})
                else:
                    os.environ.pop("PRSA_PROGRAM", None)
                    _update_env_file(self.env_path, {"PRSA_PROGRAM": None})

        return self.get_settings()

    def upsert_account(
        self,
        raw_username: str,
        *,
        country: str | None = None,
        proxy: str | None = None,
        enabled: bool | None = None,
        keep_existing_proxy_if_omitted: bool = True,
    ) -> dict[str, Any]:
        uname = normalize_username(raw_username, instagram=True)
        clean_country: str | None = None
        if country is not None:
            c = country.strip().upper()
            if c:
                if len(c) != 2 or not c.isalpha():
                    raise ValueError("Le code pays doit être un code ISO-2 (ex: FR, US).")
                clean_country = c

        clean_proxy: str | None = None
        if proxy is not None and proxy.strip():
            parse_proxy(proxy.strip())
            clean_proxy = proxy.strip()

        with self._lock:
            cfg = pr_bot.load_config(self.config_path)
            entries = list(cfg.get("accounts") or [])
            matched: dict[str, Any] | None = None
            for item in entries:
                if not isinstance(item, dict) or not item.get("username"):
                    continue
                try:
                    if normalize_username(str(item["username"]), instagram=True) == uname:
                        matched = item
                        break
                except ValueError:
                    continue

            if matched is None:
                matched = {
                    "username": uname,
                    "country": clean_country,
                    "proxy": clean_proxy,
                    "enabled": True if enabled is None else bool(enabled),
                }
                entries.append(matched)
            else:
                matched["username"] = uname
                if country is not None:
                    matched["country"] = clean_country
                if proxy is not None:
                    matched["proxy"] = clean_proxy
                elif not keep_existing_proxy_if_omitted:
                    matched["proxy"] = None
                if enabled is not None:
                    matched["enabled"] = bool(enabled)

            cfg["accounts"] = entries
            self._save_unlocked(cfg)
            return dict(matched)

    def remove_account(self, raw_username: str) -> bool:
        uname = normalize_username(raw_username, instagram=True)
        with self._lock:
            cfg = pr_bot.load_config(self.config_path)
            entries = list(cfg.get("accounts") or [])
            kept: list[dict[str, Any]] = []
            removed = False
            for item in entries:
                if isinstance(item, dict) and item.get("username"):
                    try:
                        if normalize_username(str(item["username"]), instagram=True) == uname:
                            removed = True
                            continue
                    except ValueError:
                        pass
                kept.append(item)
            if removed:
                cfg["accounts"] = kept
                self._save_unlocked(cfg)
            return removed


class StatsService:
    """Aggregates earnings_log.csv metrics and daily history for the Web UI."""

    def __init__(self, csv_path: str | Path = "earnings_log.csv") -> None:
        self.csv_path = Path(csv_path)

    def read_rows(self) -> list[dict[str, Any]]:
        if not self.csv_path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        with self.csv_path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for raw in reader:
                try:
                    reward = float(raw.get("reward") or 0.0)
                except ValueError:
                    reward = 0.0
                rows.append({
                    "timestamp_utc": raw.get("timestamp_utc", ""),
                    "order_id": raw.get("order_id", ""),
                    "account": raw.get("account", ""),
                    "service_id": raw.get("service_id", ""),
                    "action": raw.get("action", ""),
                    "status": raw.get("status", ""),
                    "reward": reward,
                })
        return rows

    @staticmethod
    def _is_validated(status: str) -> bool:
        return bool(status) and status != "canceled" and not status.startswith(("ignored", "error:"))

    def compute_summary(
        self,
        *,
        account: str | None = None,
        action: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        all_rows = self.read_rows()
        today_prefix = datetime.now(timezone.utc).date().isoformat()

        total_count = 0
        validated_count = 0
        canceled_count = 0
        ignored_count = 0
        error_count = 0
        total_usd = 0.0

        today_count = 0
        today_validated = 0
        today_usd = 0.0

        by_action: dict[str, dict[str, Any]] = {}
        by_account: dict[str, dict[str, Any]] = {}
        daily_map: dict[str, dict[str, Any]] = {}

        today_dt = datetime.now(timezone.utc).date()
        for offset in range(13, -1, -1):
            day_str = (today_dt - timedelta(days=offset)).isoformat()
            daily_map[day_str] = {"date": day_str, "tasks": 0, "validated": 0, "usd": 0.0}

        for row in all_rows:
            total_count += 1
            st = row["status"]
            act = row["action"] or "unknown"
            acc = row["account"] or "unknown"
            reward = float(row["reward"])
            ts = row["timestamp_utc"]
            day_key = ts[:10]
            ok = self._is_validated(st)

            if ok:
                validated_count += 1
                total_usd += reward
            elif st == "canceled":
                canceled_count += 1
            elif st.startswith("ignored"):
                ignored_count += 1
            else:
                error_count += 1

            if day_key == today_prefix:
                today_count += 1
                if ok:
                    today_validated += 1
                    today_usd += reward

            act_bucket = by_action.setdefault(act, {"action": act, "count": 0, "validated": 0, "usd": 0.0})
            act_bucket["count"] += 1
            if ok:
                act_bucket["validated"] += 1
                act_bucket["usd"] += reward

            acc_bucket = by_account.setdefault(acc, {"account": acc, "count": 0, "validated": 0, "usd": 0.0})
            acc_bucket["count"] += 1
            if ok:
                acc_bucket["validated"] += 1
                acc_bucket["usd"] += reward

            if day_key in daily_map:
                daily_map[day_key]["tasks"] += 1
                if ok:
                    daily_map[day_key]["validated"] += 1
                    daily_map[day_key]["usd"] += reward

        filtered = [
            r for r in reversed(all_rows)
            if (not account or r["account"] == account)
            and (not action or r["action"] == action)
            and (not status or r["status"] == status)
        ]

        success_rate = round((validated_count / total_count) * 100.0, 1) if total_count else 0.0

        return {
            "total_count": total_count,
            "validated_count": validated_count,
            "canceled_count": canceled_count,
            "ignored_count": ignored_count,
            "error_count": error_count,
            "success_rate": success_rate,
            "total_estimated_usd": round(total_usd, 6),
            "today_count": today_count,
            "today_validated": today_validated,
            "today_estimated_usd": round(today_usd, 6),
            "by_action": sorted(by_action.values(), key=lambda x: -x["count"]),
            "by_account": sorted(by_account.values(), key=lambda x: -x["usd"]),
            "daily_series": [
                {**entry, "usd": round(entry["usd"], 6)}
                for entry in daily_map.values()
            ],
            "recent": filtered[: max(1, min(limit, 500))],
        }


class DoctorService:
    """Structured health and local setup diagnostics shared between CLI and Web."""

    @staticmethod
    def run_checks(
        *,
        client: PRSocialClient | None,
        cfg: dict[str, Any],
        config_path: str | Path,
        env_path: str | Path,
        profiles_dir: str | Path,
    ) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []
        ok_all = True

        token_present = client is not None or _read_env_var(env_path=env_path, env_var="PRSA_TOKEN").startswith("prsa_")
        checks.append({
            "name": "api_token",
            "label": "Clé API PR.SOCIAL (.env)",
            "ok": token_present,
            "detail": "Token prsa_... configuré" if token_present else "Token absent ou invalide dans .env",
        })
        if not token_present:
            ok_all = False

        cfg_file = Path(config_path)
        acct_entries = cfg.get("accounts", []) if isinstance(cfg, dict) else []
        checks.append({
            "name": "accounts_config",
            "label": "Fichier accounts.json",
            "ok": cfg_file.is_file(),
            "detail": f"{len(acct_entries)} compte(s) déclaré(s)" if cfg_file.is_file() else f"{config_path} absent",
        })

        if client is not None:
            try:
                health = client.health()
                redis_ok = bool(health.get("redis"))
                checks.append({
                    "name": "api_health",
                    "label": "Santé API PR.SOCIAL (/health)",
                    "ok": bool(health.get("ok")) and redis_ok,
                    "detail": f"version={health.get('version')} | redis={redis_ok}",
                })
                if not redis_ok:
                    ok_all = False
            except Exception as exc:
                checks.append({
                    "name": "api_health",
                    "label": "Santé API PR.SOCIAL (/health)",
                    "ok": False,
                    "detail": str(exc),
                })
                ok_all = False

            try:
                svcs = client.services()
                ig_svcs = [s for s in svcs if s.get("platform") == "instagram"]
                checks.append({
                    "name": "api_services",
                    "label": "Services PR.SOCIAL (/services)",
                    "ok": True,
                    "detail": f"{len(svcs)} service(s) actif(s), {len(ig_svcs)} Instagram",
                })
            except PRSocialError as exc:
                checks.append({
                    "name": "api_services",
                    "label": "Services PR.SOCIAL (/services)",
                    "ok": False,
                    "detail": f"{exc.code}: {exc.payload}",
                })
                ok_all = False
            except Exception as exc:
                checks.append({
                    "name": "api_services",
                    "label": "Services PR.SOCIAL (/services)",
                    "ok": False,
                    "detail": str(exc),
                })
                ok_all = False

        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                exe = Path(p.chromium.executable_path)
            chrome_ok = exe.is_file()
            checks.append({
                "name": "chromium",
                "label": "Navigateur Playwright Chromium",
                "ok": chrome_ok,
                "detail": str(exe) if chrome_ok else f"Binaire absent: {exe}",
            })
            if not chrome_ok:
                ok_all = False
        except Exception as exc:
            checks.append({
                "name": "chromium",
                "label": "Navigateur Playwright Chromium",
                "ok": False,
                "detail": str(exc),
            })
            ok_all = False

        account_sessions: list[dict[str, Any]] = []
        for entry in acct_entries:
            raw_name = entry.get("username", "") if isinstance(entry, dict) else ""
            if not raw_name:
                continue
            try:
                uname = normalize_username(raw_name, instagram=True)
                has_prof = has_local_profile(uname, base_dir=profiles_dir)
                account_sessions.append({
                    "username": uname,
                    "valid": True,
                    "enabled": bool(entry.get("enabled", True)),
                    "has_session": has_prof,
                })
            except ValueError:
                account_sessions.append({
                    "username": raw_name,
                    "valid": False,
                    "enabled": False,
                    "has_session": False,
                })
                ok_all = False

        return {
            "ok": ok_all,
            "checks": checks,
            "accounts": account_sessions,
        }


class _LogStreamWriter(io.TextIOBase):
    """Redirects stdout lines from bot cycles into WorkerRuntime log buffer."""

    def __init__(self, emit_fn) -> None:
        super().__init__()
        self._emit = emit_fn
        self._buf = ""

    def write(self, s: str) -> int:
        if not s:
            return 0
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            clean = line.rstrip()
            if clean:
                self._emit(clean)
        return len(s)

    def flush(self) -> None:
        if self._buf.strip():
            self._emit(self._buf.strip())
            self._buf = ""


@dataclass
class WorkerStatusSnapshot:
    state: str = "idle"  # idle | running | stopping
    dry_run: bool = False
    started_at: str | None = None
    loops_completed: int = 0
    last_cycle_reported: int = 0
    total_reported: int = 0
    last_error: str | None = None


class WorkerRuntime:
    """Thread-safe controller for running automated bot loops and streaming live logs."""

    def __init__(
        self,
        *,
        key_manager: ApiKeyManager,
        config_manager: ConfigManager,
        profiles_dir: str | Path,
        earnings_csv: str | Path,
    ) -> None:
        self.key_manager = key_manager
        self.config_manager = config_manager
        self.profiles_dir = Path(profiles_dir)
        self.earnings_csv = Path(earnings_csv)

        self._lock = threading.Lock()
        self._exec_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._status = WorkerStatusSnapshot()
        self._logs: deque[dict[str, str]] = deque(maxlen=500)
        self._subscribers: set[queue.Queue[dict[str, str]]] = set()

    def _emit_log(self, message: str, level: str = "info") -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "level": level,
            "message": message,
        }
        with self._lock:
            self._logs.append(entry)
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(entry)
            except queue.Full:
                pass

    def get_logs(self, limit: int = 200) -> list[dict[str, str]]:
        with self._lock:
            items = list(self._logs)
        return items[-max(1, min(limit, 500)) :]

    def subscribe(self) -> queue.Queue[dict[str, str]]:
        q: queue.Queue[dict[str, str]] = queue.Queue(maxsize=200)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, str]]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._status.state,
                "dry_run": self._status.dry_run,
                "started_at": self._status.started_at,
                "loops_completed": self._status.loops_completed,
                "last_cycle_reported": self._status.last_cycle_reported,
                "total_reported": self._status.total_reported,
                "last_error": self._status.last_error,
            }

    def start(self, *, dry_run: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Le worker est déjà en cours d'exécution.")
            token = self.key_manager.get_active_token()
            if not token.startswith("prsa_"):
                raise FatalAuthError("api_token_invalid", {"detail": "Aucune clé API active configurée."})
            self._stop_event.clear()
            self._status = WorkerStatusSnapshot(
                state="running",
                dry_run=dry_run,
                started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
            self._thread = threading.Thread(target=self._run_loop, args=(dry_run,), daemon=True, name="prsocial-worker")
            self._thread.start()
        self._emit_log(f"🚀 Worker démarré ({'dry-run' if dry_run else 'production'}).")
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._status.state = "idle"
                return self.status()
            self._status.state = "stopping"
            self._stop_event.set()
        self._emit_log("⏹ Arrêt du worker demandé (attente fin de l'action en cours)...")
        return self.status()

    def run_once(self, *, dry_run: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Arrêtez le worker continu avant de lancer un cycle manuel.")
        token = self.key_manager.get_active_token()
        if not token.startswith("prsa_"):
            raise FatalAuthError("api_token_invalid", {"detail": "Aucune clé API active configurée."})

        if not self._exec_lock.acquire(blocking=False):
            raise RuntimeError("Un cycle est déjà en cours d'exécution.")
        try:
            cfg = self._runtime_cfg()
            client = PRSocialClient(api_token=token, env_path=self.key_manager.env_path)
            state = pr_bot.BotState()
            headless = bool(cfg.get("headless", True))
            writer = _LogStreamWriter(self._emit_log)
            self._emit_log(f"▶ Lancement d'un cycle unique ({'dry-run' if dry_run else 'réel'})...")
            with contextlib.redirect_stdout(writer), InstagramExecutor(
                profiles_dir=self.profiles_dir, headless=headless
            ) as executor:
                api_accounts = client.list_all_accounts(platform="instagram", status="active")
                accounts = pr_bot.merge_accounts(api_accounts, cfg)
                reported = pr_bot.run_production_cycle(client, executor, accounts, state, cfg, dry_run=dry_run)
            writer.flush()
            self._emit_log(f"✔ Cycle terminé ({reported} ordre(s) rapporté(s)).")
            return {"ok": True, "reported": reported, "dry_run": dry_run}
        except Exception as exc:
            self._emit_log(f"❌ Erreur cycle : {exc}", level="error")
            raise
        finally:
            self._exec_lock.release()

    def _runtime_cfg(self) -> dict[str, Any]:
        cfg = self.config_manager.load()
        cfg["profiles_dir"] = str(self.profiles_dir)
        cfg["earnings_csv"] = str(self.earnings_csv)
        return cfg

    def _run_loop(self, dry_run: bool) -> None:
        state = pr_bot.BotState()
        writer = _LogStreamWriter(self._emit_log)
        try:
            with self._exec_lock:
                cfg = self._runtime_cfg()
                headless = bool(cfg.get("headless", True))
                with InstagramExecutor(profiles_dir=self.profiles_dir, headless=headless) as executor:
                    while not self._stop_event.is_set():
                        cfg = self._runtime_cfg()
                        token = self.key_manager.get_active_token()
                        client = PRSocialClient(api_token=token, env_path=self.key_manager.env_path)
                        poll_min, poll_max = cfg.get("poll_interval_sec", [20, 45])

                        try:
                            health = client.health()
                            if not health.get("redis"):
                                self._emit_log("⚠ Redis API indisponible — attente 30s...", level="warn")
                                self._stop_event.wait(30)
                                continue

                            with contextlib.redirect_stdout(writer):
                                api_accounts = client.list_all_accounts(platform="instagram", status="active")
                                accounts = pr_bot.merge_accounts(api_accounts, cfg)
                                reported = pr_bot.run_production_cycle(
                                    client, executor, accounts, state, cfg, dry_run=dry_run
                                )
                            writer.flush()

                            with self._lock:
                                self._status.loops_completed += 1
                                self._status.last_cycle_reported = reported
                                self._status.total_reported += reported
                                self._status.last_error = None
                        except FatalAuthError as exc:
                            msg = f"❌ Erreur fatale API ({exc.code}): {exc.payload}"
                            self._emit_log(msg, level="error")
                            with self._lock:
                                self._status.last_error = exc.code
                            break
                        except TemporaryAPIError as exc:
                            wait = float(exc.retry_after or 30)
                            self._emit_log(f"⏳ Pause temporaire API ({exc.code}) pendant {wait:.0f}s...", level="warn")
                            self._stop_event.wait(wait)
                            continue
                        except Exception as exc:
                            self._emit_log(f"⚠ Erreur inattendue boucle : {exc}", level="error")
                            with self._lock:
                                self._status.last_error = str(exc)
                            self._stop_event.wait(15)
                            continue

                        sleep_sec = random.uniform(float(poll_min), float(poll_max))
                        self._stop_event.wait(sleep_sec)
        finally:
            writer.flush()
            with self._lock:
                self._status.state = "idle"
            self._emit_log("⏹ Worker arrêté.")
