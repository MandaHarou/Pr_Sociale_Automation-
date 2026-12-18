#!/usr/bin/env python3
"""PR.SOCIAL Worker Bot (Instagram) — automates account sync, confirmation, batch execution, and reporting."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import shutil
import sys
import time
from typing import Any

from ig_executor import ActionResult, InstagramExecutor, has_local_profile, import_sessionid, interactive_login
from prsocial_client import (
    ASSIGNMENT_TTL_SECONDS,
    FatalAuthError,
    PRSocialClient,
    PRSocialError,
    TemporaryAPIError,
    normalize_username,
)

DEFAULT_CONFIG: dict[str, Any] = {
    "accounts": [],
    "headless": True,
    "prefer_follow_first": True,
    "batch_size": 20,
    "poll_interval_sec": [20, 45],
    "action_jitter_sec": [2.0, 6.0],
    "ttl_safety_sec": 520,
    "profiles_dir": "profiles",
    "earnings_csv": "earnings_log.csv",
}


@dataclass
class AccountConfig:
    """Merged local + API representation of an Instagram worker account."""

    username: str
    proxy: str | None = None
    country: str | None = None
    enabled: bool = True
    check_status: str = "none"
    confirm_state: str = "none"


@dataclass
class BotState:
    """Runtime pacing, cooldown, and pause tracking across loops."""

    last_action_at: dict[str, float] = field(default_factory=dict)
    paused_until: dict[str, float] = field(default_factory=dict)
    confirm_retry_until: dict[str, float] = field(default_factory=dict)


def load_config(config_path: str | Path = "accounts.json") -> dict[str, Any]:
    """Load optional accounts.json merged over DEFAULT_CONFIG."""
    cfg = dict(DEFAULT_CONFIG)
    path = Path(config_path)
    if path.is_file():
        user_cfg = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(user_cfg, dict):
            cfg.update(user_cfg)
    return cfg


def merge_accounts(api_accounts: list[dict[str, Any]], cfg: dict[str, Any]) -> dict[str, AccountConfig]:
    """Merge active accounts returned by GET /accounts with local overrides in accounts.json."""
    merged: dict[str, AccountConfig] = {}

    for acc in api_accounts:
        if acc.get("platform") != "instagram" or acc.get("status") != "active":
            continue
        uname = acc["username"]
        confirm = acc.get("confirm") or {}
        merged[uname] = AccountConfig(
            username=uname,
            check_status=acc.get("check_status", "none"),
            confirm_state=confirm.get("state", "none"),
        )

    for entry in cfg.get("accounts", []):
        raw_name = entry.get("username", "")
        if not raw_name:
            continue
        try:
            uname = normalize_username(raw_name, instagram=True)
        except ValueError:
            continue
        if uname not in merged:
            merged[uname] = AccountConfig(username=uname)
        merged[uname].proxy = entry.get("proxy")
        merged[uname].country = entry.get("country")
        if "enabled" in entry:
            merged[uname].enabled = bool(entry["enabled"])

    return merged


def append_earning_log(
    csv_path: str | Path,
    *,
    order_id: int | str,
    account: str,
    service_id: int,
    action: str,
    status: str,
    reward: float | str,
) -> None:
    """Append a task outcome row to earnings_log.csv."""
    path = Path(csv_path)
    is_new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        if is_new:
            writer.writerow(["timestamp_utc", "order_id", "account", "service_id", "action", "status", "reward"])
        writer.writerow([
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
            order_id,
            account,
            service_id,
            action,
            status,
            reward,
        ])


def _is_action_quota_open(limit_info: dict[str, Any], action: str) -> bool:
    """Return True if an account has remaining hourly/daily quota and wait == 0 for action."""
    if limit_info.get("rest_until"):
        return False
    block = limit_info.get(action)
    if not isinstance(block, dict):
        return False
    if int(block.get("wait", 0)) > 0:
        return False
    hour = block.get("hour", {})
    day = block.get("day", {})
    return int(hour.get("used", 0)) < int(hour.get("cap", 0)) and int(day.get("used", 0)) < int(day.get("cap", 0))


def select_eligible_accounts(
    accounts: dict[str, AccountConfig],
    limits_by_user: dict[str, dict[str, Any]],
    confirm_by_user: dict[str, dict[str, Any]],
    *,
    confirm_required: bool,
    action: str,
    delay: float,
    state: BotState,
    profiles_dir: str | Path,
    now: float,
    busy_accounts: set[str] | None = None,
) -> list[str]:
    """Filter accounts eligible to execute a batch of `action` orders right now."""
    busy = busy_accounts or set()
    eligible: list[str] = []

    for uname, acc in accounts.items():
        if not acc.enabled or uname in busy:
            continue
        if acc.check_status == "failed":
            continue
        if state.paused_until.get(uname, 0.0) > now:
            continue
        if not has_local_profile(uname, base_dir=profiles_dir):
            continue
        if confirm_required:
            cstate = (confirm_by_user.get(uname) or {}).get("state", acc.confirm_state)
            if cstate != "confirmed":
                continue

        limit_info = limits_by_user.get(uname)
        if limit_info is not None and not _is_action_quota_open(limit_info, action):
            continue

        last_at = state.last_action_at.get(uname, 0.0)
        if last_at and (now - last_at) < delay:
            continue

        eligible.append(uname)

    return eligible


def sort_services_for_profit(services: list[dict[str, Any]], *, prefer_follow_first: bool = True) -> list[dict[str, Any]]:
    """Order active Instagram services by profitability (highest reward / follow first)."""
    ig_services = [s for s in services if s.get("platform") == "instagram" and int(s.get("available", 0)) > 0]
    return sorted(
        ig_services,
        key=lambda s: (
            0 if (prefer_follow_first and s.get("action") == "follow") else 1,
            -float(s.get("reward", 0.0)),
        ),
    )


def _resolve_instagram_like_service_id(
    services: list[dict[str, Any]] | None,
    fallback: int = 2,
) -> int:
    """Pick the active Instagram like service_id from /services, falling back to default."""
    if not services:
        return fallback
    candidates = [
        s for s in services
        if s.get("platform") == "instagram" and s.get("action") == "like"
    ]
    if not candidates:
        return fallback
    candidates.sort(key=lambda s: (0 if int(s.get("available", 0)) > 0 else 1, -float(s.get("reward", 0.0))))
    return int(candidates[0]["service_id"])


def _is_until_expired(until_val: Any) -> bool:
    """Return True when a confirmation 'until' timestamp is clearly in the past."""
    if not until_val:
        return False
    if isinstance(until_val, (int, float)):
        return datetime.now(timezone.utc).timestamp() > float(until_val)
    if isinstance(until_val, str):
        raw = until_val.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return False
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) > dt
    return False


def handle_confirmations(
    client: PRSocialClient,
    executor: InstagramExecutor,
    accounts: dict[str, AccountConfig],
    state: BotState,
    cfg: dict[str, Any],
    *,
    services: list[dict[str, Any]] | None = None,
    like_service_id: int | None = None,
    dry_run: bool = False,
    now_fn=time.monotonic,
) -> tuple[bool, dict[str, dict[str, Any]]]:
    """Advance confirmation for any unconfirmed Instagram accounts with local sessions."""
    confirm_data = client.confirm_status()
    required = bool(confirm_data.get("required", False))
    by_user = {item["username"]: item for item in confirm_data.get("accounts", [])}

    if not required:
        return False, by_user

    resolved_like_sid = (
        like_service_id
        if like_service_id is not None
        else _resolve_instagram_like_service_id(services, fallback=2)
    )
    profiles_dir = cfg.get("profiles_dir", "profiles")
    csv_path = cfg.get("earnings_csv", "earnings_log.csv")
    now = now_fn()

    for uname, info in by_user.items():
        acc = accounts.get(uname)
        if not acc or not acc.enabled or acc.check_status == "failed":
            continue
        if state.paused_until.get(uname, 0.0) > now:
            continue
        if not has_local_profile(uname, base_dir=profiles_dir):
            continue

        cstate = info.get("state", "none")
        if cstate == "confirmed":
            continue
        if cstate == "checking":
            retry = int(info.get("retry_after") or 60)
            state.confirm_retry_until[uname] = max(state.confirm_retry_until.get(uname, 0.0), now + retry)
            continue
        if cstate == "failed" and int(info.get("retry_after") or 0) > 0:
            retry = int(info["retry_after"])
            state.confirm_retry_until[uname] = max(state.confirm_retry_until.get(uname, 0.0), now + retry)
            continue
        if state.confirm_retry_until.get(uname, 0.0) > now:
            continue

        if dry_run:
            print(f"[dry-run] Confirmation requise pour {uname} (state={cstate}, how={info.get('how')})")
            continue

        order_id: int | None = None
        waiting_expired = cstate == "waiting" and _is_until_expired(info.get("until"))
        target_url: str | None = info.get("post_url") if (cstate == "waiting" and not waiting_expired) else None

        if target_url is None:
            try:
                if client.account_cooldown_remaining(resolved_like_sid, uname) == 0:
                    order_resp = client.get_order(resolved_like_sid, uname).get("response", {})
                    order_id = order_resp.get("id")
                    target_url = order_resp.get("url")
            except TemporaryAPIError as exc:
                if exc.code != "empty":
                    print(f"  ⏳ Confirmation {uname}: {exc.code} (retry_after={exc.retry_after})")
                    if exc.retry_after:
                        state.confirm_retry_until[uname] = now + float(exc.retry_after)
                    continue
            except PRSocialError as exc:
                if exc.code == "account_not_confirmed":
                    c_info = exc.payload.get("confirm") or {}
                    target_url = c_info.get("post_url")
                elif exc.code in ("account_check_pending", "account_check_failed"):
                    print(f"  ⏸ {uname}: {exc.code}")
                    state.confirm_retry_until[uname] = now + 120
                    continue
                else:
                    print(f"  ⚠ Confirmation {uname}: {exc.code}")
                    continue

        if target_url is None:
            try:
                post_resp = client.confirm_status(usernames=[uname], post=True, fresh=waiting_expired)
                for item in post_resp.get("accounts", []):
                    if item.get("username") == uname:
                        target_url = item.get("post_url")
                        break
            except PRSocialError as exc:
                print(f"  ⚠ /accounts/confirm?post=1 ({uname}): {exc.code}")
                state.confirm_retry_until[uname] = now + 120
                continue

        if not target_url:
            state.confirm_retry_until[uname] = now + 60
            continue

        print(f"🔐 Confirmation '{uname}' : like sur {target_url}")
        result = executor.perform_action(uname, "like", target_url, proxy=acc.proxy)
        state.last_action_at[uname] = now_fn()

        if result.status == "done":
            if order_id is not None:
                chk = client.check(order_id, uname)
                append_earning_log(
                    csv_path,
                    order_id=order_id,
                    account=uname,
                    service_id=resolved_like_sid,
                    action="like_confirm",
                    status=chk.get("status", "ok"),
                    reward=chk.get("reward", 0),
                )
            print(f"  ✅ Like de confirmation envoyé pour '{uname}' (vérification en cours ~60s).")
            state.confirm_retry_until[uname] = now_fn() + 60
        elif result.status == "broken_link":
            if order_id is not None:
                client.cancel(order_id, uname)
            print(f"  ⚠ Lien de confirmation invalide ({result.reason}).")
        elif result.status == "account_blocked":
            if order_id is not None:
                client.ignore(order_id, uname)
            state.paused_until[uname] = now_fn() + 3600
            print(f"  🛑 Compte '{uname}' bloqué/déconnecté ({result.reason}) — mis en pause 1h.")
        else:
            if order_id is not None:
                client.ignore(order_id, uname)
            state.confirm_retry_until[uname] = now_fn() + 60
            print(f"  ⚠ Échec transitoire confirmation '{uname}': {result.reason}")

    return required, by_user


def _handle_failed_execution(
    client: PRSocialClient,
    *,
    order_id: int,
    account: str,
    service_id: int,
    action: str,
    result: ActionResult,
    state: BotState,
    csv_path: str | Path,
    now: float,
) -> None:
    if result.status == "broken_link":
        client.cancel(order_id, account)
        append_earning_log(
            csv_path, order_id=order_id, account=account, service_id=service_id,
            action=action, status="canceled", reward=0,
        )
        print(f"  🗑 Order {order_id} ({account}) annulé (/cancel): {result.reason}")
        return

    client.ignore(order_id, account)
    status_label = "ignored_blocked" if result.status == "account_blocked" else "ignored_transient"
    append_earning_log(
        csv_path, order_id=order_id, account=account, service_id=service_id,
        action=action, status=status_label, reward=0,
    )
    if result.status == "account_blocked":
        state.paused_until[account] = now + 3600
        print(f"  🛑 Order {order_id} ({account}) libéré (/ignore) et compte en pause 1h: {result.reason}")
    else:
        print(f"  ↩ Order {order_id} ({account}) libéré (/ignore): {result.reason}")


def _flush_reports(
    client: PRSocialClient,
    pending_reports: list[dict[str, Any]],
    *,
    service_id: int,
    action: str,
    state: BotState,
    csv_path: str | Path,
    now: float,
    deadline: float | None = None,
) -> int:
    settled_count = 0
    use_retry = isinstance(client, PRSocialClient)
    for start in range(0, len(pending_reports), 500):
        chunk = pending_reports[start : start + 500]
        payload = [{"order_id": item["order_id"], "account": item["account"]} for item in chunk]
        resp = client.report_with_retry(payload, deadline=deadline) if use_retry else client.report(payload)
        rewards_by_order = {item["order_id"]: item.get("reward", 0) for item in chunk}

        for res in resp.get("results", []):
            oid = res.get("order_id")
            acc = res.get("account", "")
            if res.get("ok"):
                settled_count += 1
                status = res.get("status", "settled")
                reward = res.get("reward", rewards_by_order.get(oid, 0))
                append_earning_log(
                    csv_path, order_id=oid, account=acc, service_id=service_id,
                    action=action, status=status, reward=reward,
                )
                print(f"  💰 Order {oid} ({acc}) -> {status} (${reward})")
            else:
                err = res.get("error", "unknown")
                append_earning_log(
                    csv_path, order_id=oid, account=acc, service_id=service_id,
                    action=action, status=f"error:{err}", reward=0,
                )
                if err == "account_not_linked":
                    state.paused_until[acc] = now + 86400
                print(f"  ⚠ Report {oid} ({acc}) -> {err}")
    return settled_count


def run_production_cycle(
    client: PRSocialClient,
    executor: InstagramExecutor,
    accounts: dict[str, AccountConfig],
    state: BotState,
    cfg: dict[str, Any],
    *,
    dry_run: bool = False,
    now_fn=time.monotonic,
    sleep_fn=time.sleep,
) -> int:
    """Run one full prioritization, batch-fetch, execution, and reporting cycle."""
    raw_services = client.services()
    confirm_required, confirm_by_user = handle_confirmations(
        client, executor, accounts, state, cfg, services=raw_services, dry_run=dry_run, now_fn=now_fn,
    )

    services = sort_services_for_profit(
        raw_services,
        prefer_follow_first=bool(cfg.get("prefer_follow_first", True)),
    )
    if not services:
        print("Aucun service Instagram ouvert actuellement.")
        return 0

    limits_list = client.all_account_limits()
    limits_by_user = {item["username"]: item for item in limits_list}

    profiles_dir = cfg.get("profiles_dir", "profiles")
    csv_path = cfg.get("earnings_csv", "earnings_log.csv")
    batch_size = int(cfg.get("batch_size", 20))
    ttl_safety_sec = float(cfg.get("ttl_safety_sec", 520))
    jitter_min, jitter_max = cfg.get("action_jitter_sec", [2.0, 6.0])

    busy_accounts: set[str] = set()
    total_reported = 0

    for svc in services:
        sid = int(svc["service_id"])
        action = svc["action"]
        delay = float(svc.get("delay", 15))
        if client.service_cooldown_remaining(sid) > 0:
            continue

        eligible = select_eligible_accounts(
            accounts, limits_by_user, confirm_by_user,
            confirm_required=confirm_required, action=action, delay=delay,
            state=state, profiles_dir=profiles_dir, now=now_fn(), busy_accounts=busy_accounts,
        )
        if not eligible:
            continue

        want = min(len(eligible), batch_size, 200)
        if dry_run:
            print(f"[dry-run] Service #{sid} ({svc['name']}, ${svc['reward']}): {want} compte(s) éligible(s): {eligible}")
            busy_accounts.update(eligible[:want])
            continue

        try:
            batch = client.get_orders(sid, count=want)
        except TemporaryAPIError as exc:
            print(f"  ⏳ Service #{sid} ({action}): {exc.code} (retry_after={exc.retry_after}s)")
            continue
        except PRSocialError as exc:
            print(f"  ⚠ Service #{sid} ({action}): {exc.code}")
            continue

        now_after_batch = now_fn()
        for skip in batch.get("skipped", []) or []:
            skip_user = skip.get("account")
            skip_retry = float(skip.get("retry_after") or 0)
            if skip_user and skip_retry > 0:
                state.paused_until[skip_user] = max(state.paused_until.get(skip_user, 0.0), now_after_batch + skip_retry)

        orders = batch.get("orders", [])
        if not orders:
            continue

        assigned_at = now_after_batch
        ttl_deadline = assigned_at + float(batch.get("ttl") or ASSIGNMENT_TTL_SECONDS)
        pending_reports: list[dict[str, Any]] = []
        print(f"📦 Reçu {len(orders)} ordre(s) pour service #{sid} ({action})")

        for order in orders:
            oid = int(order["order_id"])
            uname = order["account"]
            url = order["url"]
            reward = order.get("reward", svc.get("reward", 0))
            busy_accounts.add(uname)

            if (now_fn() - assigned_at) >= ttl_safety_sec:
                client.ignore(oid, uname)
                append_earning_log(
                    csv_path, order_id=oid, account=uname, service_id=sid,
                    action=action, status="ignored_ttl_safety", reward=0,
                )
                print(f"  ⏱ Order {oid} ({uname}) libéré avant expiration TTL 600s.")
                continue

            last_at = state.last_action_at.get(uname, 0.0)
            needed_wait = (last_at + delay + random.uniform(jitter_min, jitter_max)) - now_fn() if last_at else 0.0
            if needed_wait > 0:
                sleep_fn(needed_wait)

            acc_cfg = accounts.get(uname)
            proxy = acc_cfg.proxy if acc_cfg else None
            result = executor.perform_action(uname, action, url, proxy=proxy)
            state.last_action_at[uname] = now_fn()

            if result.status == "done":
                pending_reports.append({"order_id": oid, "account": uname, "reward": reward})
            else:
                _handle_failed_execution(
                    client, order_id=oid, account=uname, service_id=sid,
                    action=action, result=result, state=state, csv_path=csv_path, now=now_fn(),
                )

        if pending_reports:
            total_reported += _flush_reports(
                client, pending_reports, service_id=sid, action=action,
                state=state, csv_path=csv_path, now=now_fn(), deadline=ttl_deadline,
            )

    return total_reported


# ─── CLI Commands ────────────────────────────────────────────
def cmd_status(client: PRSocialClient, cfg: dict[str, Any]) -> int:
    """Display health, active services, linked accounts, limits, and earning potential."""
    health = client.health()
    print(f"API Health : ok={health.get('ok')} version={health.get('version')} redis={health.get('redis')}")

    services = client.services()
    ig_services = sort_services_for_profit(services, prefer_follow_first=True)
    follow_rate = max((float(s.get("reward", 0.0)) for s in ig_services if s.get("action") == "follow"), default=0.0)
    like_rate = max((float(s.get("reward", 0.0)) for s in ig_services if s.get("action") == "like"), default=0.0)

    print("\nServices actifs :")
    for svc in ig_services:
        print(
            f"  #{svc['service_id']} {svc['name']} ({svc['action']}) — "
            f"${svc['reward']}/action | open={svc.get('available')} | delay={svc.get('delay')}s"
        )

    api_accounts = client.list_all_accounts(platform="instagram", status="active")
    merged = merge_accounts(api_accounts, cfg)
    confirm_data = client.confirm_status()
    confirm_map = {a["username"]: a for a in confirm_data.get("accounts", [])}
    limits_map = {a["username"]: a for a in client.all_account_limits()}
    profiles_dir = cfg.get("profiles_dir", "profiles")

    print(f"\nComptes Instagram ({len(merged)}) — confirmation requise: {confirm_data.get('required')}:")
    daily_potential = 0.0
    for uname, acc in merged.items():
        c_state = (confirm_map.get(uname) or {}).get("state", acc.confirm_state)
        has_prof = has_local_profile(uname, base_dir=profiles_dir)
        lim = limits_map.get(uname, {})
        like_lim = lim.get("like", {})
        follow_lim = lim.get("follow", {})
        f_cap = int((follow_lim.get("day") or {}).get("cap", 0))
        l_cap = int((like_lim.get("day") or {}).get("cap", 0))
        daily_potential += f_cap * follow_rate + l_cap * like_rate
        print(
            f"  - {uname}: check={acc.check_status} | confirm={c_state} | "
            f"session_locale={'OUI' if has_prof else 'NON (lancez login)'} | warmup={lim.get('warmup')}"
        )
        if lim:
            print(
                f"      follow: {follow_lim.get('hour', {}).get('used', 0)}/{follow_lim.get('hour', {}).get('cap', 0)} h, "
                f"{follow_lim.get('day', {}).get('used', 0)}/{f_cap} j | "
                f"like: {like_lim.get('hour', {}).get('used', 0)}/{like_lim.get('hour', {}).get('cap', 0)} h, "
                f"{like_lim.get('day', {}).get('used', 0)}/{l_cap} j"
            )

    print(f"\nPotentiel théorique max/jour (flotte actuelle, selon quotas API) : ~${daily_potential:.4f}/jour")
    return 0


def cmd_sync(client: PRSocialClient, cfg: dict[str, Any], add_list: str | None, unlink_list: str | None) -> int:
    """Sync local accounts.json or CLI usernames with PR.SOCIAL."""
    if unlink_list:
        names = [normalize_username(x, instagram=True) for x in unlink_list.split(",") if x.strip()]
        res = client.unlink_accounts("instagram", names)
        print("Unlink:", json.dumps(res, ensure_ascii=False))

    payload: list[str | dict[str, str]] = []
    if add_list:
        for raw in add_list.split(","):
            if raw.strip():
                payload.append(normalize_username(raw, instagram=True))
    else:
        for entry in cfg.get("accounts", []):
            if not entry.get("username"):
                continue
            uname = normalize_username(entry["username"], instagram=True)
            if entry.get("country"):
                payload.append({"username": uname, "country": str(entry["country"]).upper()})
            else:
                payload.append(uname)
        if not payload:
            # Re-queue check_status='none' for accounts already on the key.
            existing = client.list_all_accounts(platform="instagram", status="active")
            payload = [a["username"] for a in existing]

    if not payload:
        print("Aucun compte à synchroniser.")
        return 0

    res = client.add_accounts("instagram", payload)
    print("Sync (/accounts/add):", json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_doctor(
    client: PRSocialClient,
    cfg: dict[str, Any],
    *,
    config_path: str | Path,
    env_path: str | Path,
    init_config: bool = False,
) -> int:
    """Validate local configuration, API connectivity, Chromium binary, and local sessions."""
    ok_all = True
    print("=== PR.SOCIAL Bot Doctor ===")
    print(f"Token (.env={env_path}) : OK (prsa_... configuré)")

    cfg_file = Path(config_path)
    example_file = Path("accounts.example.json")
    if not cfg_file.is_file():
        if init_config and example_file.is_file():
            shutil.copyfile(example_file, cfg_file)
            print(f"Config ({config_path}) : CRÉÉ depuis {example_file}")
            cfg = load_config(config_path)
        else:
            print(f"Config ({config_path}) : ABSENT (lancez avec --init ou copiez accounts.example.json)")
    else:
        print(f"Config ({config_path}) : OK ({len(cfg.get('accounts', []))} compte(s) déclaré(s))")

    try:
        health = client.health()
        redis_ok = bool(health.get("redis"))
        print(f"API /health : ok={health.get('ok')} version={health.get('version')} redis={redis_ok}")
        if not redis_ok:
            ok_all = False
    except Exception as exc:
        print(f"API /health : ÉCHEC ({exc})")
        ok_all = False

    try:
        svcs = client.services()
        ig_svcs = [s for s in svcs if s.get("platform") == "instagram"]
        print(f"API /services : OK ({len(svcs)} total, {len(ig_svcs)} Instagram)")
    except PRSocialError as exc:
        print(f"API /services : ÉCHEC ({exc.code}: {exc.payload})")
        ok_all = False
    except Exception as exc:
        print(f"API /services : ÉCHEC ({exc})")
        ok_all = False

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = Path(p.chromium.executable_path)
        if exe.is_file():
            print(f"Playwright Chromium : OK ({exe})")
        else:
            print(f"Playwright Chromium : ABSENT ({exe}) -> lancez `playwright install chromium`")
            ok_all = False
    except Exception as exc:
        print(f"Playwright Chromium : ÉCHEC ({exc})")
        ok_all = False

    profiles_dir = cfg.get("profiles_dir", "profiles")
    for entry in cfg.get("accounts", []):
        raw_name = entry.get("username", "")
        if not raw_name:
            continue
        try:
            uname = normalize_username(raw_name, instagram=True)
        except ValueError:
            print(f"  ⚠ Compte invalide dans {config_path}: {raw_name!r}")
            ok_all = False
            continue
        has_prof = has_local_profile(uname, base_dir=profiles_dir)
        print(f"  - {uname} (enabled={entry.get('enabled', True)}) : session_locale={'OUI' if has_prof else 'NON'}")

    return 0 if ok_all else 1


def cmd_login(
    client: PRSocialClient,
    cfg: dict[str, Any],
    username: str | None,
    *,
    sessionid: str | None = None,
    force: bool = False,
) -> int:
    """Launch interactive Playwright login or import a sessionid cookie for an account."""
    api_accounts = client.list_all_accounts(platform="instagram", status="active")
    merged = merge_accounts(api_accounts, cfg)

    if not username:
        if len(merged) == 1:
            username = next(iter(merged))
        else:
            print("Précisez le compte : python pr_bot.py login <username>")
            print("Comptes disponibles :", list(merged.keys()))
            return 1
    else:
        username = normalize_username(username, instagram=True)

    proxy = merged[username].proxy if username in merged else None
    profiles_dir = cfg.get("profiles_dir", "profiles")
    if sessionid:
        ok = import_sessionid(username, sessionid, proxy=proxy, profiles_dir=profiles_dir)
    else:
        ok = interactive_login(username, proxy=proxy, profiles_dir=profiles_dir, force=force)
    return 0 if ok else 1


def cmd_run(
    client: PRSocialClient,
    cfg: dict[str, Any],
    *,
    once: bool,
    headed: bool,
    dry_run: bool,
    max_loops: int | None,
) -> int:
    """Run the main automated worker loop."""
    headless = False if headed else bool(cfg.get("headless", True))
    state = BotState()
    poll_min, poll_max = cfg.get("poll_interval_sec", [20, 45])

    with InstagramExecutor(profiles_dir=cfg.get("profiles_dir", "profiles"), headless=headless) as executor:
        loop_idx = 0
        while True:
            loop_idx += 1
            try:
                health = client.health()
                if not health.get("redis"):
                    print("⚠ Order engine (redis) indisponible — attente 30s...")
                    if once:
                        return 1
                    time.sleep(30)
                    continue

                api_accounts = client.list_all_accounts(platform="instagram", status="active")
                accounts = merge_accounts(api_accounts, cfg)
                missing_sessions = [
                    u for u, a in accounts.items()
                    if a.enabled and not has_local_profile(u, base_dir=cfg.get("profiles_dir", "profiles"))
                ]
                if missing_sessions and loop_idx == 1:
                    print(
                        f"⚠ Comptes sans session Playwright locale : {missing_sessions}. "
                        "Lancez `python pr_bot.py login <username>` pour activer l'exécution réelle."
                    )

                run_production_cycle(client, executor, accounts, state, cfg, dry_run=dry_run)
            except FatalAuthError as exc:
                print(f"❌ Erreur fatale API ({exc.code}): {exc.payload}")
                return 1
            except TemporaryAPIError as exc:
                wait = float(exc.retry_after or 30)
                print(f"⏳ Pause temporaire API ({exc.code}) pendant {wait}s...")
                if once:
                    return 0
                time.sleep(wait)
                continue
            except KeyboardInterrupt:
                print("\nArrêt demandé par l'utilisateur.")
                return 0

            if once or (max_loops is not None and loop_idx >= max_loops):
                return 0

            sleep_sec = random.uniform(poll_min, poll_max)
            time.sleep(sleep_sec)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    default_config = os.environ.get("PRSA_CONFIG_PATH", "accounts.json")
    default_env = os.environ.get("PRSA_ENV_PATH", ".env")
    parser = argparse.ArgumentParser(description="PR.SOCIAL Instagram Worker Bot")
    parser.add_argument("--config", default=default_config, help="Chemin vers accounts.json (optionnel)")
    parser.add_argument("--env", default=default_env, help="Chemin vers .env contenant PRSA_TOKEN")

    sub = parser.add_subparsers(dest="command", required=True)
    p_doc = sub.add_parser("doctor", help="Vérifie .env, API, Chromium et sessions locales")
    p_doc.add_argument("--init", action="store_true", help="Crée accounts.json depuis accounts.example.json si absent")

    sub.add_parser("status", help="Affiche l'état API, les services et les quotas des comptes")

    p_sync = sub.add_parser("sync", help="Synchronise les comptes via /accounts/add ou /accounts/unlink")
    p_sync.add_argument("--add", help="Liste de comptes séparés par virgule")
    p_sync.add_argument("--unlink", help="Liste de comptes à délier séparés par virgule")

    p_login = sub.add_parser("login", help="Connecte un compte Instagram dans son profil navigateur persistant")
    p_login.add_argument("username", nargs="?", help="Nom du compte Instagram")
    p_login.add_argument("--sessionid", help="Importe directement le cookie Instagram sessionid sans login UI")
    p_login.add_argument("--force", action="store_true", help="Force la page de connexion même si une session existe")

    p_run = sub.add_parser("run", help="Lance le bot de tâches automatisées")
    p_run.add_argument("--once", action="store_true", help="Exécute un seul cycle puis quitte")
    p_run.add_argument("--headed", action="store_true", help="Affiche le navigateur Chromium")
    p_run.add_argument("--dry-run", action="store_true", help="Simule le cycle sans prendre ni exécuter d'ordres")
    p_run.add_argument("--max-loops", type=int, default=None, help="Nombre maximal d'itérations")

    p_web = sub.add_parser("web", help="Démarre l'interface Web (FastAPI + Uvicorn)")
    p_web.add_argument("--host", default=os.environ.get("PRSA_WEB_HOST", "127.0.0.1"), help="Adresse d'écoute HTTP")
    p_web.add_argument("--port", type=int, default=int(os.environ.get("PRSA_WEB_PORT", "8000")), help="Port HTTP")
    p_web.add_argument("--reload", action="store_true", help="Rechargement automatique en développement")
    return parser


def cmd_web(host: str, port: int, *, reload: bool = False, config_path: str, env_path: str) -> int:
    """Start the FastAPI web server while keeping configured env/config paths."""
    import uvicorn

    os.environ["PRSA_CONFIG_PATH"] = config_path
    os.environ["PRSA_ENV_PATH"] = env_path
    uvicorn.run("web_app:app", host=host, port=port, reload=reload)
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "web":
        return cmd_web(args.host, args.port, reload=args.reload, config_path=args.config, env_path=args.env)

    cfg = load_config(args.config)
    if os.environ.get("PRSA_PROFILES_DIR"):
        cfg["profiles_dir"] = os.environ["PRSA_PROFILES_DIR"]
    if os.environ.get("PRSA_EARNINGS_CSV"):
        cfg["earnings_csv"] = os.environ["PRSA_EARNINGS_CSV"]

    try:
        client = PRSocialClient(env_path=args.env)
    except FatalAuthError as exc:
        print(f"❌ Configuration token invalide: {exc.payload}")
        return 1

    if args.command == "doctor":
        return cmd_doctor(client, cfg, config_path=args.config, env_path=args.env, init_config=args.init)
    if args.command == "status":
        return cmd_status(client, cfg)
    if args.command == "sync":
        return cmd_sync(client, cfg, args.add, args.unlink)
    if args.command == "login":
        return cmd_login(client, cfg, args.username, sessionid=args.sessionid, force=args.force)
    if args.command == "run":
        return cmd_run(client, cfg, once=args.once, headed=args.headed, dry_run=args.dry_run, max_loops=args.max_loops)
    return 1


if __name__ == "__main__":
    sys.exit(main())
