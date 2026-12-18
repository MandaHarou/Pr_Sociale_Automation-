"""FastAPI Web Dashboard & REST/SSE API for PR.SOCIAL Worker Bot."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
from pathlib import Path
import queue
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from bot_service import (
    ApiKeyManager,
    ConfigManager,
    DoctorService,
    StatsService,
    WorkerRuntime,
    mask_proxy,
    resolve_paths,
)
from ig_executor import InstagramExecutor, has_local_profile, import_sessionid
import pr_bot
from prsocial_client import (
    FatalAuthError,
    PRSocialClient,
    PRSocialError,
    TemporaryAPIError,
    _read_env_var,
    normalize_username,
)

STATIC_DIR = Path(__file__).resolve().parent / "web" / "static"
_basic_security = HTTPBasic(auto_error=False)


class AddKeyRequest(BaseModel):
    label: str = ""
    token: str = Field(..., min_length=5)


class AddAccountRequest(BaseModel):
    username: str = Field(..., min_length=1)
    country: str | None = None
    proxy: str | None = None
    enabled: bool = True
    sync_remote: bool = True


class UpdateAccountRequest(BaseModel):
    country: str | None = None
    proxy: str | None = None
    enabled: bool | None = None


class UnlinkAccountRequest(BaseModel):
    remove_local: bool = False


class ImportSessionRequest(BaseModel):
    sessionid: str = Field(..., min_length=3)
    verify: bool = True


class WorkerStartRequest(BaseModel):
    dry_run: bool = False


class SettingsUpdateRequest(BaseModel):
    headless: bool | None = None
    prefer_follow_first: bool | None = None
    batch_size: int | None = None
    poll_interval_sec: list[float] | None = None
    action_jitter_sec: list[float] | None = None
    ttl_safety_sec: int | None = None
    program_header: str | None = None


def _api_error_http(exc: Exception) -> HTTPException:
    if isinstance(exc, FatalAuthError):
        return HTTPException(status_code=401, detail={"code": exc.code, "message": "Clé API PR.SOCIAL invalide ou absente."})
    if isinstance(exc, TemporaryAPIError):
        return HTTPException(
            status_code=503,
            detail={"code": exc.code, "retry_after": exc.retry_after, "message": f"API temporairement indisponible ({exc.code})."},
        )
    if isinstance(exc, PRSocialError):
        return HTTPException(status_code=400, detail={"code": exc.code, "payload": exc.payload, "message": f"Erreur PR.SOCIAL: {exc.code}"})
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail={"code": "validation_error", "message": str(exc)})
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)})
    if isinstance(exc, RuntimeError):
        return HTTPException(status_code=409, detail={"code": "conflict", "message": str(exc)})
    return HTTPException(status_code=500, detail={"code": "internal_error", "message": str(exc)})


def create_app(
    *,
    env_path: str | Path | None = None,
    config_path: str | Path | None = None,
    profiles_dir: str | Path | None = None,
    earnings_csv: str | Path | None = None,
    keys_path: str | Path | None = None,
    client_factory: Callable[[str], PRSocialClient] | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    defaults = resolve_paths()
    eff_env = Path(env_path) if env_path is not None else defaults["env_path"]
    eff_cfg = Path(config_path) if config_path is not None else defaults["config_path"]
    eff_prof = Path(profiles_dir) if profiles_dir is not None else defaults["profiles_dir"]
    eff_csv = Path(earnings_csv) if earnings_csv is not None else defaults["earnings_csv"]
    eff_keys = Path(keys_path) if keys_path is not None else defaults["keys_path"]

    key_manager = ApiKeyManager(keys_path=eff_keys, env_path=eff_env)
    config_manager = ConfigManager(config_path=eff_cfg, env_path=eff_env)
    stats_service = StatsService(csv_path=eff_csv)
    worker_runtime = WorkerRuntime(
        key_manager=key_manager,
        config_manager=config_manager,
        profiles_dir=eff_prof,
        earnings_csv=eff_csv,
    )

    def make_client(*, require_token: bool = True) -> PRSocialClient:
        token = key_manager.get_active_token()
        if require_token and not token.startswith("prsa_"):
            raise FatalAuthError("api_token_invalid", {"detail": "Aucune clé API configurée"})
        if client_factory is not None:
            return client_factory(token)
        return PRSocialClient(api_token=token or "prsa_unauthenticated_health", env_path=eff_env)

    def verify_optional_auth(credentials: HTTPBasicCredentials | None = Depends(_basic_security)) -> None:
        configured_pass = os.environ.get("PRSA_WEB_PASS") or _read_env_var(env_path=eff_env, env_var="PRSA_WEB_PASS")
        if not configured_pass:
            return
        if credentials is None or not hmac.compare_digest(credentials.password.encode("utf-8"), configured_pass.encode("utf-8")):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentification requise",
                headers={"WWW-Authenticate": "Basic"},
            )

    application = FastAPI(title="PR.SOCIAL Worker Console", version="1.0.0")
    if STATIC_DIR.is_dir():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/", include_in_schema=False)
    def index(_auth: None = Depends(verify_optional_auth)):
        index_file = STATIC_DIR / "index.html"
        if not index_file.is_file():
            return JSONResponse({"ok": True, "message": "PR.SOCIAL Worker API ready"})
        return FileResponse(index_file)

    @application.get("/api/health")
    def api_health(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        keys_info = key_manager.list_keys()
        api_status: dict[str, Any] | None = None
        api_error: str | None = None
        try:
            client = make_client(require_token=False)
            api_status = client.health()
        except Exception as exc:
            api_error = str(exc)
        return {
            "ok": True,
            "has_api_key": keys_info["has_active_token"],
            "active_key_masked": keys_info["active_masked"],
            "api_health": api_status,
            "api_error": api_error,
            "worker_state": worker_runtime.status()["state"],
        }

    @application.get("/api/dashboard")
    def api_dashboard(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        keys_info = key_manager.list_keys()
        settings = config_manager.get_settings()
        cfg = config_manager.load()
        stats = stats_service.compute_summary(limit=15)
        worker = worker_runtime.status()

        api_block: dict[str, Any] = {
            "connected": False,
            "error": None,
            "health": None,
            "services": [],
            "accounts_total": 0,
            "confirmed_count": 0,
            "ready_count": 0,
            "daily_potential_usd": 0.0,
        }

        if keys_info["has_active_token"]:
            try:
                client = make_client(require_token=True)
                health = client.health()
                services = client.services()
                ig_services = pr_bot.sort_services_for_profit(
                    services,
                    prefer_follow_first=bool(cfg.get("prefer_follow_first", True)),
                )
                api_accounts = client.list_all_accounts(platform="instagram", status="active")
                merged = pr_bot.merge_accounts(api_accounts, cfg)
                confirm_data = client.confirm_status()
                confirm_map = {a["username"]: a for a in confirm_data.get("accounts", [])}
                limits_map = {a["username"]: a for a in client.all_account_limits()}

                follow_rate = max((float(s.get("reward", 0.0)) for s in ig_services if s.get("action") == "follow"), default=0.0)
                like_rate = max((float(s.get("reward", 0.0)) for s in ig_services if s.get("action") == "like"), default=0.0)

                confirmed_count = 0
                ready_count = 0
                daily_potential = 0.0
                confirm_required = bool(confirm_data.get("required", False))

                for uname, acc in merged.items():
                    cstate = (confirm_map.get(uname) or {}).get("state", acc.confirm_state)
                    if not confirm_required or cstate == "confirmed":
                        confirmed_count += 1
                    has_prof = has_local_profile(uname, base_dir=eff_prof)
                    if acc.enabled and acc.check_status != "failed" and has_prof and (not confirm_required or cstate == "confirmed"):
                        ready_count += 1
                    lim = limits_map.get(uname, {})
                    f_cap = int(((lim.get("follow") or {}).get("day") or {}).get("cap", 0))
                    l_cap = int(((lim.get("like") or {}).get("day") or {}).get("cap", 0))
                    daily_potential += f_cap * follow_rate + l_cap * like_rate

                api_block = {
                    "connected": True,
                    "error": None,
                    "health": health,
                    "services": ig_services,
                    "accounts_total": len(merged),
                    "confirmed_count": confirmed_count,
                    "ready_count": ready_count,
                    "daily_potential_usd": round(daily_potential, 5),
                }
            except PRSocialError as exc:
                api_block["error"] = exc.code
            except Exception as exc:
                api_block["error"] = str(exc)
        else:
            api_block["error"] = "missing_api_key"

        return {
            "keys": keys_info,
            "settings": settings,
            "worker": worker,
            "stats": stats,
            "api": api_block,
        }

    # ─── API Keys ─────────────────────────────────────────────
    @application.get("/api/keys")
    def get_keys(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        return key_manager.list_keys()

    @application.post("/api/keys")
    def add_key(body: AddKeyRequest, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            created = key_manager.add_key(body.label, body.token)
            return {"ok": True, "key": created, **key_manager.list_keys()}
        except Exception as exc:
            raise _api_error_http(exc)

    @application.post("/api/keys/{key_id}/select")
    def select_key(key_id: str, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            chosen = key_manager.select_key(key_id)
            return {"ok": True, "key": chosen, **key_manager.list_keys()}
        except Exception as exc:
            raise _api_error_http(exc)

    @application.delete("/api/keys/{key_id}")
    def delete_key(key_id: str, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            res = key_manager.delete_key(key_id)
            return {"ok": True, **res}
        except Exception as exc:
            raise _api_error_http(exc)

    # ─── Settings ─────────────────────────────────────────────
    @application.get("/api/settings")
    def get_settings(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        return config_manager.get_settings()

    @application.put("/api/settings")
    def put_settings(body: SettingsUpdateRequest, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            payload = body.model_dump(exclude_none=True)
            updated = config_manager.update_settings(payload)
            return {"ok": True, "settings": updated}
        except Exception as exc:
            raise _api_error_http(exc)

    # ─── Instagram Accounts ───────────────────────────────────
    @application.get("/api/accounts")
    def list_accounts(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        cfg = config_manager.load()
        api_accounts: list[dict[str, Any]] = []
        confirm_required = True
        confirm_map: dict[str, dict[str, Any]] = {}
        limits_map: dict[str, dict[str, Any]] = {}
        api_error: str | None = None

        if key_manager.get_active_token().startswith("prsa_"):
            try:
                client = make_client(require_token=True)
                api_accounts = client.list_all_accounts(platform="instagram", status="active")
                confirm_data = client.confirm_status()
                confirm_required = bool(confirm_data.get("required", False))
                confirm_map = {a["username"]: a for a in confirm_data.get("accounts", [])}
                limits_map = {a["username"]: a for a in client.all_account_limits()}
            except PRSocialError as exc:
                api_error = exc.code
            except Exception as exc:
                api_error = str(exc)
        else:
            api_error = "missing_api_key"

        api_by_user = {a.get("username"): a for a in api_accounts if a.get("platform") == "instagram"}
        merged = pr_bot.merge_accounts(api_accounts, cfg)

        items: list[dict[str, Any]] = []
        for uname, acc in merged.items():
            raw_api = api_by_user.get(uname, {})
            conf = confirm_map.get(uname, {})
            lim = limits_map.get(uname)
            items.append({
                "username": uname,
                "linked_on_api": uname in api_by_user,
                "enabled": acc.enabled,
                "country": acc.country,
                "has_proxy": bool(acc.proxy),
                "masked_proxy": mask_proxy(acc.proxy),
                "has_local_session": has_local_profile(uname, base_dir=eff_prof),
                "check_status": raw_api.get("check_status", acc.check_status),
                "check_reason": raw_api.get("check_reason"),
                "tasks_completed": raw_api.get("tasks_completed", 0),
                "followers": raw_api.get("followers"),
                "posts": raw_api.get("posts"),
                "confirm_required": confirm_required,
                "confirm_state": conf.get("state", acc.confirm_state),
                "confirm_how": conf.get("how"),
                "confirm_retry_after": conf.get("retry_after"),
                "limits": lim,
            })

        return {
            "accounts": items,
            "confirm_required": confirm_required,
            "api_error": api_error,
        }

    @application.post("/api/accounts")
    def add_account(body: AddAccountRequest, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            saved = config_manager.upsert_account(
                body.username,
                country=body.country,
                proxy=body.proxy,
                enabled=body.enabled,
                keep_existing_proxy_if_omitted=False,
            )
            uname = saved["username"]
            sync_result: dict[str, Any] | None = None
            sync_error: str | None = None
            if body.sync_remote and key_manager.get_active_token().startswith("prsa_"):
                try:
                    client = make_client(require_token=True)
                    payload_item: str | dict[str, str] = (
                        {"username": uname, "country": saved["country"]} if saved.get("country") else uname
                    )
                    sync_result = client.add_accounts("instagram", [payload_item])
                except PRSocialError as exc:
                    sync_error = exc.code
            return {
                "ok": True,
                "account": {**saved, "proxy": mask_proxy(saved.get("proxy"))},
                "sync_result": sync_result,
                "sync_error": sync_error,
            }
        except Exception as exc:
            raise _api_error_http(exc)

    @application.patch("/api/accounts/{username}")
    def update_account(username: str, body: UpdateAccountRequest, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            saved = config_manager.upsert_account(
                username,
                country=body.country,
                proxy=body.proxy,
                enabled=body.enabled,
                keep_existing_proxy_if_omitted=body.proxy is None,
            )
            return {"ok": True, "account": {**saved, "proxy": mask_proxy(saved.get("proxy"))}}
        except Exception as exc:
            raise _api_error_http(exc)

    @application.post("/api/accounts/sync")
    def sync_accounts(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            client = make_client(require_token=True)
            cfg = config_manager.load()
            payload: list[str | dict[str, str]] = []
            for entry in cfg.get("accounts", []):
                if not entry.get("username"):
                    continue
                uname = normalize_username(entry["username"], instagram=True)
                if entry.get("country"):
                    payload.append({"username": uname, "country": str(entry["country"]).upper()})
                else:
                    payload.append(uname)
            if not payload:
                existing = client.list_all_accounts(platform="instagram", status="active")
                payload = [a["username"] for a in existing]
            if not payload:
                return {"ok": True, "message": "Aucun compte à synchroniser.", "result": {}}
            res = client.add_accounts("instagram", payload)
            return {"ok": True, "result": res}
        except Exception as exc:
            raise _api_error_http(exc)

    @application.post("/api/accounts/{username}/unlink")
    def unlink_account(
        username: str,
        body: UnlinkAccountRequest | None = None,
        _auth: None = Depends(verify_optional_auth),
    ) -> dict[str, Any]:
        try:
            uname = normalize_username(username, instagram=True)
            client = make_client(require_token=True)
            res = client.unlink_accounts("instagram", [uname])
            removed_local = False
            if body and body.remove_local and int(res.get("unlinked", 0)) > 0:
                removed_local = config_manager.remove_account(uname)
            return {"ok": True, "result": res, "removed_local": removed_local}
        except Exception as exc:
            raise _api_error_http(exc)

    @application.post("/api/accounts/{username}/session")
    def import_account_session(
        username: str,
        body: ImportSessionRequest,
        _auth: None = Depends(verify_optional_auth),
    ) -> dict[str, Any]:
        try:
            uname = normalize_username(username, instagram=True)
            cfg = config_manager.load()
            proxy = None
            for entry in cfg.get("accounts", []):
                if entry.get("username"):
                    try:
                        if normalize_username(entry["username"], instagram=True) == uname:
                            proxy = entry.get("proxy")
                            break
                    except ValueError:
                        pass
            ok = import_sessionid(
                uname,
                body.sessionid,
                proxy=proxy,
                profiles_dir=eff_prof,
                verify=body.verify,
            )
            return {
                "ok": ok,
                "username": uname,
                "has_local_session": has_local_profile(uname, base_dir=eff_prof),
                "message": (
                    f"Session Instagram validée et enregistrée pour @{uname}."
                    if ok
                    else f"Cookie sessionid refusé ou expiré par Instagram pour @{uname}."
                ),
            }
        except Exception as exc:
            raise _api_error_http(exc)

    @application.post("/api/accounts/{username}/confirm")
    def confirm_account(username: str, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            uname = normalize_username(username, instagram=True)
            client = make_client(require_token=True)
            cfg = config_manager.load()
            cfg["profiles_dir"] = str(eff_prof)
            cfg["earnings_csv"] = str(eff_csv)
            api_accounts = client.list_all_accounts(platform="instagram", status="active")
            merged = pr_bot.merge_accounts(api_accounts, cfg)
            if uname not in merged:
                raise KeyError(f"Compte @{uname} introuvable dans la flotte.")
            subset = {uname: merged[uname]}
            services = client.services()
            state = pr_bot.BotState()
            headless = bool(cfg.get("headless", True))
            with InstagramExecutor(profiles_dir=eff_prof, headless=headless) as executor:
                required, by_user = pr_bot.handle_confirmations(
                    client,
                    executor,
                    subset,
                    state,
                    cfg,
                    services=services,
                    dry_run=False,
                )
            return {
                "ok": True,
                "required": required,
                "confirm": by_user.get(uname, {}),
                "retry_until": state.confirm_retry_until.get(uname),
            }
        except Exception as exc:
            raise _api_error_http(exc)

    # ─── Stats & Doctor ───────────────────────────────────────
    @application.get("/api/stats")
    def get_stats(
        account: str | None = None,
        action: str | None = None,
        status_filter: str | None = None,
        limit: int = 100,
        _auth: None = Depends(verify_optional_auth),
    ) -> dict[str, Any]:
        return stats_service.compute_summary(account=account, action=action, status=status_filter, limit=limit)

    @application.get("/api/doctor")
    def run_doctor(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        cfg = config_manager.load()
        client: PRSocialClient | None = None
        if key_manager.get_active_token().startswith("prsa_"):
            try:
                client = make_client(require_token=True)
            except FatalAuthError:
                client = None
        return DoctorService.run_checks(
            client=client,
            cfg=cfg,
            config_path=eff_cfg,
            env_path=eff_env,
            profiles_dir=eff_prof,
        )

    # ─── Worker Control & Live Logs ───────────────────────────
    @application.get("/api/worker/status")
    def worker_status(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        return worker_runtime.status()

    @application.post("/api/worker/start")
    def worker_start(body: WorkerStartRequest | None = None, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            st = worker_runtime.start(dry_run=bool(body and body.dry_run))
            return {"ok": True, "worker": st}
        except Exception as exc:
            raise _api_error_http(exc)

    @application.post("/api/worker/stop")
    def worker_stop(_auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        return {"ok": True, "worker": worker_runtime.stop()}

    @application.post("/api/worker/once")
    def worker_once(body: WorkerStartRequest | None = None, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        try:
            return worker_runtime.run_once(dry_run=bool(body and body.dry_run))
        except Exception as exc:
            raise _api_error_http(exc)

    @application.get("/api/worker/logs")
    def worker_logs(limit: int = 200, _auth: None = Depends(verify_optional_auth)) -> dict[str, Any]:
        return {"logs": worker_runtime.get_logs(limit=limit)}

    @application.get("/api/worker/logs/stream")
    async def worker_logs_stream(request: Request, _auth: None = Depends(verify_optional_auth)):
        sub_q = worker_runtime.subscribe()

        async def event_gen():
            try:
                for item in worker_runtime.get_logs(limit=50):
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = sub_q.get_nowait()
                        yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                    except queue.Empty:
                        yield ": keepalive\n\n"
                        await asyncio.sleep(0.6)
            finally:
                worker_runtime.unsubscribe(sub_q)

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    return application


app = create_app()
