"""PR.SOCIAL Public Worker API v1 client with pacing and cooldown management."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import re
import time
from typing import Any
from urllib.parse import urlparse

import requests

BASE_URL = "https://api.pr.social/api/v1"
COMPLETION_ENDPOINTS = frozenset({"/check", "/report", "/ignore", "/cancel"})
ASSIGNMENT_TTL_SECONDS = 600


class PRSocialError(Exception):
    """Base exception for PR.SOCIAL Worker API errors."""

    def __init__(self, code: str, payload: dict[str, Any] | None = None, status_code: int = 200):
        self.code = code
        self.payload = payload or {}
        self.status_code = status_code
        self.retry_after = self.payload.get("retry_after")
        super().__init__(f"PR.SOCIAL API error '{code}' (HTTP {status_code})")


class FatalAuthError(PRSocialError):
    """Raised when the API token is missing/invalid or key permissions block the platform."""


class TemporaryAPIError(PRSocialError):
    """Raised on transient rate-limit, empty pool, or server-side unavailability."""


@dataclass
class RateLimiter:
    """Sliding-window per-minute rate limiter."""

    max_per_minute: int = 58  # Slight safety margin under the 60/min documented cap.
    window_seconds: float = 60.0

    def __post_init__(self) -> None:
        self._timestamps: deque[float] = deque()

    def wait_if_needed(self, sleep_fn=time.sleep, now_fn=time.monotonic) -> float:
        """Sleep if the current minute window is full; returns seconds slept."""
        now = now_fn()
        cutoff = now - self.window_seconds
        while self._timestamps and self._timestamps[0] <= cutoff:
            self._timestamps.popleft()

        slept = 0.0
        if len(self._timestamps) >= self.max_per_minute:
            wait = self._timestamps[0] + self.window_seconds - now + 0.05
            if wait > 0:
                sleep_fn(wait)
                slept = wait
                now = now_fn()
                cutoff = now - self.window_seconds
                while self._timestamps and self._timestamps[0] <= cutoff:
                    self._timestamps.popleft()

        self._timestamps.append(now)
        return slept


def _read_env_var(env_path: str | Path = ".env", env_var: str = "PRSA_TOKEN") -> str:
    """Read an optional variable from os.environ or a local .env file without exposing it."""
    val = os.environ.get(env_var, "").strip()
    if val:
        return val
    path = Path(env_path)
    if path.is_file():
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() == env_var:
                return value.strip().strip("'\"")
    return ""


def load_env_token(env_path: str | Path = ".env", env_var: str = "PRSA_TOKEN") -> str:
    """Load PRSA_TOKEN from environment or a local .env file without exposing it."""
    token = _read_env_var(env_path=env_path, env_var=env_var)
    if not token or not token.startswith("prsa_"):
        raise FatalAuthError("api_token_invalid", {"detail": "Missing or invalid prsa_ token"})
    return token


def normalize_username(raw: str, instagram: bool = False) -> str:
    """Normalize a username, @handle, or profile URL according to PR.SOCIAL rules."""
    value = (raw or "").strip()
    if value.startswith(("http://", "https://")):
        parsed = urlparse(value)
        segments = [seg for seg in parsed.path.split("/") if seg]
        if not segments:
            raise ValueError(f"Invalid profile URL: {raw!r}")
        value = segments[-1]
    value = value.lstrip("@").lower()
    max_len = 30 if instagram else 100
    pattern = r"^[a-z0-9][a-z0-9._]{0,29}$" if instagram else r"^[a-z0-9][a-z0-9._-]{0,99}$"
    if not value or len(value) > max_len or not re.match(pattern, value):
        raise ValueError(f"Invalid normalized username: {raw!r}")
    return value


class PRSocialClient:
    """HTTP client for PR.SOCIAL Worker API v1 with separate pacing queues and cooldowns."""

    def __init__(
        self,
        api_token: str | None = None,
        env_path: str | Path = ".env",
        base_url: str = BASE_URL,
        timeout: float = 30.0,
        session: requests.Session | None = None,
        sleep_fn=time.sleep,
        now_fn=time.monotonic,
        program_header: str | None = None,
    ) -> None:
        self.api_token = api_token or load_env_token(env_path=env_path)
        self.program_header = (
            program_header if program_header is not None else _read_env_var(env_path=env_path, env_var="PRSA_PROGRAM")
        ) or None
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()
        self.sleep_fn = sleep_fn
        self.now_fn = now_fn
        # Completion/release endpoints have a separate per-minute bucket in PR.SOCIAL.
        self._work_limiter = RateLimiter()
        self._report_limiter = RateLimiter()
        self._service_cooldowns: dict[int, float] = {}
        self._account_service_cooldowns: dict[tuple[int, str], float] = {}

    def service_cooldown_remaining(self, service_id: int) -> float:
        """Seconds remaining before polling a service again after an empty/flood response."""
        until = self._service_cooldowns.get(service_id, 0.0)
        return max(0.0, until - self.now_fn())

    def account_cooldown_remaining(self, service_id: int, account: str) -> float:
        """Seconds remaining before polling /getOrder for a specific (service_id, account)."""
        until = self._account_service_cooldowns.get((service_id, account), 0.0)
        return max(0.0, until - self.now_fn())

    def set_service_cooldown(self, service_id: int, seconds: float) -> None:
        """Record a cooldown until now + seconds for a service."""
        if seconds > 0:
            self._service_cooldowns[service_id] = max(
                self._service_cooldowns.get(service_id, 0.0),
                self.now_fn() + seconds,
            )

    def set_account_cooldown(self, service_id: int, account: str, seconds: float) -> None:
        """Record a cooldown until now + seconds for a specific account on a service."""
        if seconds > 0:
            key = (service_id, account)
            self._account_service_cooldowns[key] = max(
                self._account_service_cooldowns.get(key, 0.0),
                self.now_fn() + seconds,
            )

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        auth: bool = True,
    ) -> dict[str, Any]:
        limiter = self._report_limiter if endpoint in COMPLETION_ENDPOINTS else self._work_limiter
        limiter.wait_if_needed(sleep_fn=self.sleep_fn, now_fn=self.now_fn)

        query = dict(params or {})
        if auth:
            query["api_token"] = self.api_token

        url = f"{self.base_url}{endpoint}"
        headers = {"X-PR-Program": self.program_header} if self.program_header else None
        req_kwargs: dict[str, Any] = {"params": query, "json": json_body, "timeout": self.timeout}
        if headers:
            req_kwargs["headers"] = headers
        try:
            resp = self.session.request(method, url, **req_kwargs)
        except requests.RequestException as exc:
            raise TemporaryAPIError(
                "network_error",
                {"detail": type(exc).__name__, "endpoint": endpoint},
                status_code=0,
            ) from None

        try:
            data = resp.json()
        except ValueError as exc:
            raise TemporaryAPIError(
                "invalid_json_response",
                {"text": resp.text[:300]},
                status_code=resp.status_code,
            ) from exc

        if resp.status_code == 429:
            retry_after = data.get("retry_after") or resp.headers.get("Retry-After") or 5
            data["retry_after"] = int(float(retry_after))
            raise TemporaryAPIError(data.get("error", "flood"), data, status_code=429)

        if resp.status_code >= 500:
            raise TemporaryAPIError(data.get("error", "server_error"), data, status_code=resp.status_code)

        if resp.status_code >= 400:
            raise PRSocialError(data.get("error", "http_error"), data, status_code=resp.status_code)

        err = data.get("error")
        if err:
            if err in ("api_token_invalid", "platform_not_allowed"):
                raise FatalAuthError(err, data, status_code=resp.status_code)
            if err in ("flood", "empty", "service_unavailable", "server_error"):
                raise TemporaryAPIError(err, data, status_code=resp.status_code)
            raise PRSocialError(err, data, status_code=resp.status_code)

        return data

    # ─── Health & Services ───────────────────────────────────
    def health(self) -> dict[str, Any]:
        """Check API and Redis liveness (no auth required)."""
        return self._request("GET", "/health", auth=False)

    def services(self) -> list[dict[str, Any]]:
        """Return active services available to this API key."""
        return self._request("GET", "/services").get("services", [])

    # ─── Fleet Management ────────────────────────────────────
    def list_accounts(
        self,
        *,
        platform: str | None = None,
        status: str | None = None,
        page: int = 1,
        limit: int = 500,
    ) -> dict[str, Any]:
        """List linked accounts for a single page."""
        params: dict[str, Any] = {"page": page, "limit": min(limit, 500)}
        if platform:
            params["platform"] = platform
        if status:
            params["status"] = status
        return self._request("GET", "/accounts", params=params)

    def list_all_accounts(self, *, platform: str | None = None, status: str = "active") -> list[dict[str, Any]]:
        """Paginate through all linked accounts matching filters."""
        all_accounts: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self.list_accounts(platform=platform, status=status, page=page, limit=500)
            batch = data.get("accounts", [])
            all_accounts.extend(batch)
            total = int(data.get("total", len(all_accounts)))
            if not batch or len(all_accounts) >= total:
                break
            page += 1
        return all_accounts

    @staticmethod
    def _merge_bulk_responses(
        responses: list[dict[str, Any]],
        *,
        int_keys: tuple[str, ...],
        list_keys: tuple[str, ...],
    ) -> dict[str, Any]:
        merged: dict[str, Any] = dict(responses[-1])
        for key in int_keys:
            if any(key in r for r in responses):
                merged[key] = sum(int(r.get(key, 0)) for r in responses)
        for key in list_keys:
            if any(key in r for r in responses):
                combined: list[Any] = []
                for r in responses:
                    combined.extend(r.get(key) or [])
                merged[key] = combined
        return merged

    def add_accounts(self, platform: str, usernames: list[str | dict[str, str]]) -> dict[str, Any]:
        """Link accounts in chunks of up to 1000 (or re-queue checks for unchecked accounts)."""
        if not usernames:
            raise ValueError("usernames must not be empty")
        if len(usernames) <= 1000:
            return self._request("POST", "/accounts/add", json_body={"platform": platform, "usernames": usernames})
        responses = [
            self._request("POST", "/accounts/add", json_body={"platform": platform, "usernames": usernames[i : i + 1000]})
            for i in range(0, len(usernames), 1000)
        ]
        return self._merge_bulk_responses(
            responses,
            int_keys=("added", "reactivated", "already_yours", "check_queued"),
            list_keys=("taken", "invalid", "limit_reached", "on_site", "confirm"),
        )

    def unlink_accounts(self, platform: str, usernames: list[str]) -> dict[str, Any]:
        """Unlink accounts from this API key in chunks of up to 1000."""
        if not usernames:
            raise ValueError("usernames must not be empty")
        if len(usernames) <= 1000:
            return self._request("POST", "/accounts/unlink", json_body={"platform": platform, "usernames": usernames})
        responses = [
            self._request(
                "POST",
                "/accounts/unlink",
                json_body={"platform": platform, "usernames": usernames[i : i + 1000]},
            )
            for i in range(0, len(usernames), 1000)
        ]
        return self._merge_bulk_responses(
            responses,
            int_keys=("unlinked",),
            list_keys=("not_found", "checking", "return_needed"),
        )

    def confirm_status(
        self,
        *,
        usernames: list[str] | None = None,
        post: bool = False,
        fresh: bool = False,
    ) -> dict[str, Any]:
        """Fetch Instagram account confirmation states (optionally requesting a confirmation post)."""
        params: dict[str, Any] = {}
        if usernames:
            params["usernames"] = ",".join(usernames[:500])
        if post:
            params["post"] = "1"
        if fresh:
            params["fresh"] = "1"
        return self._request("GET", "/accounts/confirm", params=params)

    def account_limits(self, *, usernames: list[str] | None = None, page: int = 1) -> dict[str, Any]:
        """Fetch hourly/daily caps and wait times for Instagram accounts."""
        params: dict[str, Any] = {}
        if usernames:
            params["usernames"] = ",".join(usernames[:500])
        else:
            params["page"] = page
        return self._request("GET", "/accounts/limits", params=params)

    def all_account_limits(self) -> list[dict[str, Any]]:
        """Paginate through /accounts/limits for the full Instagram fleet."""
        accounts: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self.account_limits(page=page)
            accounts.extend(data.get("accounts", []))
            if not data.get("more"):
                break
            page += 1
        return accounts

    # ─── Order Lifecycle (Batch & Single) ────────────────────
    def get_orders(self, service_id: int, count: int = 50) -> dict[str, Any]:
        """Take up to 200 orders in batch, updating service cooldowns on empty/flood."""
        clamped = max(1, min(int(count), 200))
        try:
            return self._request("POST", "/getOrders", json_body={"service_id": service_id, "count": clamped})
        except TemporaryAPIError as exc:
            if exc.code in ("empty", "flood") and exc.retry_after:
                self.set_service_cooldown(service_id, float(exc.retry_after))
            raise

    def report(self, reports: list[dict[str, Any]]) -> dict[str, Any]:
        """Confirm up to 500 completed {order_id, account} pairs in one call."""
        if not reports:
            return {"ok": True, "settled": 0, "results": []}
        return self._request("POST", "/report", json_body={"reports": reports[:500]})

    def report_with_retry(
        self,
        reports: list[dict[str, Any]],
        *,
        max_attempts: int = 3,
        deadline: float | None = None,
    ) -> dict[str, Any]:
        """Confirm completed orders, retrying transient errors safely (idempotent endpoint)."""
        if not reports:
            return {"ok": True, "settled": 0, "results": []}
        attempt = 0
        while True:
            attempt += 1
            try:
                return self.report(reports)
            except TemporaryAPIError as exc:
                if attempt >= max_attempts:
                    raise
                wait = float(exc.retry_after or (5 * attempt))
                if deadline is not None:
                    remaining = deadline - self.now_fn()
                    if remaining <= 1.0:
                        raise
                    wait = min(wait, max(0.5, remaining - 1.0))
                self.sleep_fn(wait)

    def get_order(self, service_id: int, account_identity: str) -> dict[str, Any]:
        """Take one order for a single account, tracking cooldown on empty/flood."""
        try:
            return self._request(
                "GET",
                "/getOrder",
                params={"service_id": service_id, "account_identity": account_identity},
            )
        except TemporaryAPIError as exc:
            if exc.code in ("empty", "flood") and exc.retry_after:
                self.set_account_cooldown(service_id, account_identity, float(exc.retry_after))
            raise

    def check(self, order_id: int, account_identity: str) -> dict[str, Any]:
        """Confirm a single order taken via /getOrder."""
        return self._request(
            "GET",
            "/check",
            params={"order_id": order_id, "account_identity": account_identity},
        )

    def ignore(self, order_id: int, account_identity: str) -> dict[str, Any]:
        """Release an assignment without completing it (hides order for this account ~24h)."""
        return self._request(
            "GET",
            "/ignore",
            params={"order_id": order_id, "account_identity": account_identity},
        )

    def cancel(self, order_id: int, account_identity: str) -> dict[str, Any]:
        """Release an assignment because the target link is dead/broken/unavailable."""
        return self._request(
            "GET",
            "/cancel",
            params={"order_id": order_id, "account_identity": account_identity},
        )
