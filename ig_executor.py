"""Playwright-based Instagram executor using persistent per-account browser profiles."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import random
import re
import time
from typing import Any
from urllib.parse import unquote, urlparse

from playwright.sync_api import BrowserContext, Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

INSTAGRAM_HOME = "https://www.instagram.com/"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

UNAVAILABLE_TEXTS = (
    "sorry, this page isn't available",
    "the link you followed may be broken",
    "page isn't available",
    "cette page n’est malheureusement pas disponible",
    "cette page n'est malheureusement pas disponible",
    "le lien que vous avez suivi est peut-être incorrect",
)

ACTION_BLOCK_TEXTS = (
    "try again later",
    "we restrict certain activity",
    "action blocked",
    "réessayez plus tard",
    "nous limitons certaines activités",
    "confirm it's you",
    "help us confirm",
    "suspended your account",
)


@dataclass(frozen=True)
class ActionResult:
    """Outcome of a single Instagram browser action."""

    status: str  # "done" | "broken_link" | "account_blocked" | "transient_error"
    reason: str = ""


def parse_proxy(proxy_url: str | None) -> dict[str, str] | None:
    """Convert a proxy URL (optionally with user:pass) into Playwright's proxy dict."""
    if not proxy_url:
        return None
    parsed = urlparse(proxy_url.strip())
    if not parsed.scheme or not parsed.hostname:
        raise ValueError(f"Invalid proxy URL: {proxy_url!r}")
    port = f":{parsed.port}" if parsed.port else ""
    result: dict[str, str] = {"server": f"{parsed.scheme}://{parsed.hostname}{port}"}
    if parsed.username:
        result["username"] = unquote(parsed.username)
    if parsed.password:
        result["password"] = unquote(parsed.password)
    return result


def profile_dir(username: str, base_dir: str | Path = "profiles") -> Path:
    """Return the persistent Chromium profile directory for a normalized username."""
    clean = re.sub(r"[^a-zA-Z0-9._-]", "_", username.lower().lstrip("@"))
    return Path(base_dir) / clean


def has_local_profile(username: str, base_dir: str | Path = "profiles") -> bool:
    """Check whether a persistent browser profile already exists on disk."""
    pdir = profile_dir(username, base_dir=base_dir)
    if not pdir.is_dir():
        return False
    # Chromium creates Default/ (with Cookies / Local Storage) after first launch.
    default_dir = pdir / "Default"
    return default_dir.is_dir() and any(default_dir.iterdir())


def _has_sessionid(context: BrowserContext) -> bool:
    """Return True if an Instagram sessionid cookie is present in the browser context."""
    try:
        cookies = context.cookies(INSTAGRAM_HOME)
    except Exception:
        return False
    return any(c.get("name") == "sessionid" and bool(c.get("value")) for c in cookies)


def _chromium_launch_args() -> list[str]:
    """Return Chromium launch flags tuned for both desktop and container environments."""
    args = ["--disable-dev-shm-usage"]
    no_sandbox = os.environ.get("PRSA_CHROMIUM_NO_SANDBOX", "").strip().lower() in ("1", "true", "yes")
    if no_sandbox or Path("/.dockerenv").exists():
        args.extend(["--no-sandbox", "--disable-setuid-sandbox"])
    return args


def interactive_login(
    username: str,
    *,
    proxy: str | None = None,
    profiles_dir: str | Path = "profiles",
    timeout_sec: int = 300,
    force: bool = False,
) -> bool:
    """Launch visible Chromium so the user can sign in once to Instagram and persist cookies."""
    pdir = profile_dir(username, base_dir=profiles_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    proxy_cfg = parse_proxy(proxy)

    print(f"Ouverture du navigateur pour '{username}' ({pdir})...")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(pdir),
            headless=False,
            proxy=proxy_cfg,
            locale="en-US",
            user_agent=USER_AGENT,
            viewport={"width": 1280, "height": 840},
            args=_chromium_launch_args(),
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            if not force and _has_sessionid(ctx):
                page.goto(INSTAGRAM_HOME, wait_until="domcontentloaded", timeout=45000)
                time.sleep(1.5)
                if _has_sessionid(ctx) and "/accounts/login" not in page.url:
                    print(f"Session Instagram déjà active pour '{username}' (aucune saisie requise).")
                    return True

            print("Connectez-vous à Instagram dans la fenêtre (2FA inclus), le profil sera sauvegardé automatiquement.")
            page.goto(f"{INSTAGRAM_HOME}accounts/login/", wait_until="domcontentloaded", timeout=45000)

            deadline = time.monotonic() + timeout_sec
            while time.monotonic() < deadline:
                if _has_sessionid(ctx) and "/accounts/login" not in page.url:
                    time.sleep(2.5)  # Allow Chromium to flush session storage to disk.
                    print(f"Session Instagram détectée et sauvegardée pour '{username}'.")
                    return True
                if not ctx.pages:
                    break
                time.sleep(1.0)

            return _has_sessionid(ctx)
        finally:
            ctx.close()


def import_sessionid(
    username: str,
    sessionid: str,
    *,
    proxy: str | None = None,
    profiles_dir: str | Path = "profiles",
    verify: bool = True,
) -> bool:
    """Inject an Instagram sessionid cookie directly into a persistent profile without UI login."""
    clean_sid = unquote((sessionid or "").strip())
    if not clean_sid:
        raise ValueError("sessionid must not be empty")

    pdir = profile_dir(username, base_dir=profiles_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    proxy_cfg = parse_proxy(proxy)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(pdir),
            headless=True,
            proxy=proxy_cfg,
            locale="en-US",
            user_agent=USER_AGENT,
            viewport={"width": 1280, "height": 840},
            args=_chromium_launch_args(),
        )
        try:
            ctx.add_cookies([
                {
                    "name": "sessionid",
                    "value": clean_sid,
                    "domain": ".instagram.com",
                    "path": "/",
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "Lax",
                }
            ])
            if verify:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(INSTAGRAM_HOME, wait_until="domcontentloaded", timeout=45000)
                time.sleep(2.0)
                if "/accounts/login" in page.url or not _has_sessionid(ctx):
                    print(f"⚠ Cookie sessionid refusé ou expiré par Instagram pour '{username}'.")
                    return False
            time.sleep(1.0)
            print(f"Cookie sessionid importé et sauvegardé pour '{username}'.")
            return _has_sessionid(ctx)
        finally:
            ctx.close()


class InstagramExecutor:
    """Manages persistent Playwright browser contexts and executes like/follow tasks."""

    def __init__(
        self,
        *,
        profiles_dir: str | Path = "profiles",
        headless: bool = True,
        nav_timeout_ms: int = 35000,
    ) -> None:
        self.profiles_dir = Path(profiles_dir)
        self.headless = headless
        self.nav_timeout_ms = nav_timeout_ms
        self._playwright = None
        self._active_key: tuple[str, str | None] | None = None
        self._active_ctx: BrowserContext | None = None

    def __enter__(self) -> InstagramExecutor:
        self._playwright = sync_playwright().start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        """Close any active browser context and stop Playwright."""
        if self._active_ctx is not None:
            try:
                self._active_ctx.close()
            except Exception:
                pass
            self._active_ctx = None
            self._active_key = None
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    def _get_context(self, username: str, proxy: str | None) -> BrowserContext:
        if self._playwright is None:
            self._playwright = sync_playwright().start()

        key = (username, proxy)
        if self._active_ctx is not None and self._active_key == key:
            return self._active_ctx

        if self._active_ctx is not None:
            try:
                self._active_ctx.close()
            except Exception:
                pass
            self._active_ctx = None
            self._active_key = None

        pdir = profile_dir(username, base_dir=self.profiles_dir)
        pdir.mkdir(parents=True, exist_ok=True)
        ctx = self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(pdir),
            headless=self.headless,
            proxy=parse_proxy(proxy),
            locale="en-US",
            user_agent=USER_AGENT,
            viewport={"width": 1280, "height": 840},
            args=_chromium_launch_args(),
        )
        self._active_ctx = ctx
        self._active_key = key
        return ctx

    def perform_action(
        self,
        username: str,
        action: str,
        url: str,
        *,
        proxy: str | None = None,
    ) -> ActionResult:
        """Execute a 'like' or 'follow' action on Instagram and classify the outcome."""
        if action not in ("like", "follow"):
            return ActionResult("transient_error", f"unsupported_action:{action}")

        if not has_local_profile(username, base_dir=self.profiles_dir):
            return ActionResult("account_blocked", "no_local_session")

        try:
            ctx = self._get_context(username, proxy)
            if not _has_sessionid(ctx):
                return ActionResult("account_blocked", "session_expired")

            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=self.nav_timeout_ms)
            time.sleep(random.uniform(2.0, 3.8))

            status_err = self._inspect_page_state(ctx, page)
            if status_err is not None:
                return status_err

            self._dismiss_popups(page)

            if action == "like":
                return self._do_like(page)
            return self._do_follow(page)
        except PlaywrightTimeoutError as exc:
            return ActionResult("transient_error", f"timeout:{exc}")
        except Exception as exc:
            return ActionResult("transient_error", f"playwright_error:{exc}")

    def _inspect_page_state(self, ctx: BrowserContext, page: Page) -> ActionResult | None:
        current_url = page.url.lower()
        if "/accounts/login" in current_url or "/challenge" in current_url or "/accounts/suspended" in current_url:
            return ActionResult("account_blocked", f"redirect:{current_url}")

        if not _has_sessionid(ctx):
            return ActionResult("account_blocked", "session_lost")

        body_text = self._safe_body_text(page)
        for marker in ACTION_BLOCK_TEXTS:
            if marker in body_text:
                return ActionResult("account_blocked", f"ig_block:{marker}")
        for marker in UNAVAILABLE_TEXTS:
            if marker in body_text:
                return ActionResult("broken_link", f"unavailable:{marker}")
        return None

    @staticmethod
    def _safe_body_text(page: Page) -> str:
        try:
            return (page.locator("body").inner_text(timeout=4000) or "").lower()
        except Exception:
            return ""

    def _check_post_click_block(self, page: Page) -> ActionResult | None:
        body_text = self._safe_body_text(page)
        for marker in ACTION_BLOCK_TEXTS:
            if marker in body_text:
                return ActionResult("account_blocked", f"ig_block:{marker}")
        return None

    def _dismiss_popups(self, page: Page) -> None:
        """Dismiss common cookie/save-login/notification dialogs inside Instagram modals."""
        dismiss_pattern = re.compile(
            r"^(Allow all cookies|Decline optional cookies|Autoriser tous les cookies|"
            r"Refuser les cookies optionnels|Not Now|Plus tard)$",
            re.I,
        )
        dialogs = page.locator("div[role='dialog']")
        try:
            if dialogs.count() == 0:
                return
            btn = dialogs.locator("button").filter(has_text=dismiss_pattern).first
            if self._is_visible(btn, timeout=1000):
                btn.click(timeout=2000)
                time.sleep(0.6)
        except Exception:
            pass

    def _do_like(self, page: Page) -> ActionResult:
        unlike_loc = page.locator(
            'main svg[aria-label="Unlike"], main svg[aria-label="Je n’aime plus"], '
            'main svg[aria-label="Je n\'aime plus"], article svg[aria-label="Unlike"]'
        ).first
        if self._is_visible(unlike_loc, timeout=1500):
            return ActionResult("done", "already_liked")

        like_svg = page.locator(
            'main section svg[aria-label="Like"], main section svg[aria-label="J’aime"], '
            'main section svg[aria-label="J\'aime"], article section svg[aria-label="Like"]'
        ).first
        if not self._is_visible(like_svg, timeout=6000):
            # Fallback to any main Like icon (excluding tiny comment hearts when section matches first).
            like_svg = page.locator('main svg[aria-label="Like"], main svg[aria-label="J’aime"]').first
            if not self._is_visible(like_svg, timeout=3000):
                return ActionResult("broken_link", "like_button_not_found")

        # Click the enclosing button/role=button around the SVG icon.
        clickable = like_svg.locator("xpath=ancestor::*[@role='button' or self::button][1]")
        if clickable.count() > 0:
            clickable.first.click(timeout=5000)
        else:
            like_svg.click(timeout=5000)

        time.sleep(random.uniform(2.2, 3.6))
        block = self._check_post_click_block(page)
        if block is not None:
            return block

        if self._is_visible(unlike_loc, timeout=4000):
            return ActionResult("done", "liked")
        return ActionResult("transient_error", "like_not_confirmed_in_ui")

    def _do_follow(self, page: Page) -> ActionResult:
        header = page.locator("header").first
        if not self._is_visible(header, timeout=6000):
            return ActionResult("broken_link", "profile_header_not_found")

        already_btn = header.locator("button, [role='button']").filter(
            has_text=re.compile(r"^(Following|Requested|Abonné\(e\)|Suivi\(e\)|En attente)$", re.I)
        ).first
        if self._is_visible(already_btn, timeout=1200):
            return ActionResult("done", "already_following")

        follow_btn = header.locator("button, [role='button']").filter(
            has_text=re.compile(r"^(Follow|Follow Back|Suivre|S’abonner|S'abonner)$", re.I)
        ).first
        if not self._is_visible(follow_btn, timeout=5000):
            return ActionResult("broken_link", "follow_button_not_found")

        follow_btn.click(timeout=5000)
        time.sleep(random.uniform(2.2, 3.8))

        block = self._check_post_click_block(page)
        if block is not None:
            return block

        if self._is_visible(already_btn, timeout=4000):
            return ActionResult("done", "followed")
        return ActionResult("transient_error", "follow_not_confirmed_in_ui")

    @staticmethod
    def _is_visible(locator: Any, timeout: int = 1500) -> bool:
        try:
            locator.wait_for(state="visible", timeout=timeout)
            return True
        except Exception:
            return False
