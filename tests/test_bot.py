"""Unit tests for PR.SOCIAL Worker client, proxy/profile helpers, and bot orchestration."""

from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import requests

from ig_executor import ActionResult, has_local_profile, parse_proxy, profile_dir
import pr_bot
from prsocial_client import (
    FatalAuthError,
    PRSocialClient,
    TemporaryAPIError,
    load_env_token,
    normalize_username,
)


class FakeClock:
    """Deterministic monotonic clock and sleep stub."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, sec: float) -> None:
        self.slept.append(sec)
        self.now += sec


def _make_response(status_code: int, payload: dict, headers: dict | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.headers = headers or {}
    resp.text = str(payload)
    return resp


def _create_fake_profile(profiles_dir: Path, username: str) -> None:
    d = profile_dir(username, base_dir=profiles_dir) / "Default"
    d.mkdir(parents=True, exist_ok=True)
    (d / "Cookies").write_text("stub", encoding="utf-8")


class TestClientAndHelpers(unittest.TestCase):
    def test_load_env_token_and_normalize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("PRSA_TOKEN='prsa_test_12345'\n", encoding="utf-8")
            with patch.dict("os.environ", {}, clear=True):
                self.assertEqual(load_env_token(env_file), "prsa_test_12345")

        self.assertEqual(normalize_username("@Some_User", instagram=True), "some_user")
        self.assertEqual(
            normalize_username("https://www.instagram.com/My.Handle/", instagram=True),
            "my.handle",
        )
        with self.assertRaises(ValueError):
            normalize_username("bad-hyphen-ig", instagram=True)

    def test_parse_proxy(self) -> None:
        self.assertIsNone(parse_proxy(None))
        parsed = parse_proxy("http://user%40name:p%40ss@1.2.3.4:8080")
        self.assertEqual(
            parsed,
            {"server": "http://1.2.3.4:8080", "username": "user@name", "password": "p@ss"},
        )

    def test_cooldown_and_error_classification(self) -> None:
        clock = FakeClock()
        session = MagicMock()
        client = PRSocialClient(api_token="prsa_unit_key", session=session, sleep_fn=clock.sleep, now_fn=clock)

        session.request.return_value = _make_response(200, {"error": "empty", "retry_after": 60})
        with self.assertRaises(TemporaryAPIError) as ctx:
            client.get_orders(1, count=10)
        self.assertEqual(ctx.exception.code, "empty")
        self.assertGreaterEqual(client.service_cooldown_remaining(1), 59.0)

        clock.now += 61.0
        self.assertEqual(client.service_cooldown_remaining(1), 0.0)

        session.request.return_value = _make_response(200, {"error": "platform_not_allowed", "platforms": ["instagram"]})
        with self.assertRaises(FatalAuthError):
            client.services()

        session.request.return_value = _make_response(429, {"error": "flood"}, headers={"Retry-After": "12"})
        with self.assertRaises(TemporaryAPIError) as ctx429:
            client.services()
        self.assertEqual(ctx429.exception.retry_after, 12)

    def test_program_header_chunking_and_report_retry(self) -> None:
        clock = FakeClock()
        session = MagicMock()
        client = PRSocialClient(
            api_token="prsa_unit_key",
            session=session,
            sleep_fn=clock.sleep,
            now_fn=clock,
            program_header="fleetbox/1.3.0",
        )
        session.request.return_value = _make_response(200, {"services": []})
        client.services()
        self.assertEqual(session.request.call_args.kwargs["headers"], {"X-PR-Program": "fleetbox/1.3.0"})

        session.request.side_effect = [
            _make_response(200, {"ok": True, "added": 1000, "taken": ["a"], "total_active": 1000}),
            _make_response(200, {"ok": True, "added": 200, "taken": ["b"], "total_active": 1200}),
        ]
        bulk = client.add_accounts("instagram", [f"u_{i}" for i in range(1200)])
        self.assertEqual(bulk["added"], 1200)
        self.assertEqual(bulk["taken"], ["a", "b"])
        self.assertEqual(bulk["total_active"], 1200)

        session.request.side_effect = [
            _make_response(500, {"error": "server_error"}),
            _make_response(200, {"ok": True, "settled": 1, "results": [{"order_id": 1, "account": "u_0", "ok": True}]}),
        ]
        rep = client.report_with_retry([{"order_id": 1, "account": "u_0"}], max_attempts=3, deadline=clock() + 30)
        self.assertEqual(rep["settled"], 1)

        session.request.side_effect = requests.ConnectionError("secret api_token=prsa_unit_key leaked")
        with self.assertRaises(TemporaryAPIError) as net_ctx:
            client.services()
        self.assertEqual(net_ctx.exception.code, "network_error")
        self.assertNotIn("prsa_unit_key", str(net_ctx.exception))
        self.assertNotIn("prsa_unit_key", str(net_ctx.exception.payload))


class TestBotOrchestration(unittest.TestCase):
    def test_sort_and_select_eligible_accounts(self) -> None:
        svcs = [
            {"service_id": 2, "platform": "instagram", "action": "like", "reward": 0.00036, "available": 2},
            {"service_id": 1, "platform": "instagram", "action": "follow", "reward": 0.00144, "available": 5},
            {"service_id": 9, "platform": "tiktok", "action": "follow", "reward": 0.005, "available": 5},
        ]
        ordered = pr_bot.sort_services_for_profit(svcs, prefer_follow_first=True)
        self.assertEqual([s["service_id"] for s in ordered], [1, 2])

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "profiles"
            _create_fake_profile(pdir, "acc_ok")
            _create_fake_profile(pdir, "acc_unconfirmed")
            _create_fake_profile(pdir, "acc_capped")

            accounts = {
                "acc_ok": pr_bot.AccountConfig("acc_ok", check_status="passed"),
                "acc_unconfirmed": pr_bot.AccountConfig("acc_unconfirmed", check_status="passed"),
                "acc_capped": pr_bot.AccountConfig("acc_capped", check_status="passed"),
                "acc_noprof": pr_bot.AccountConfig("acc_noprof", check_status="passed"),
            }
            limits = {
                "acc_ok": {"follow": {"hour": {"used": 1, "cap": 25}, "day": {"used": 1, "cap": 75}, "wait": 0}},
                "acc_unconfirmed": {"follow": {"hour": {"used": 0, "cap": 25}, "day": {"used": 0, "cap": 75}, "wait": 0}},
                "acc_capped": {"follow": {"hour": {"used": 25, "cap": 25}, "day": {"used": 25, "cap": 75}, "wait": 0}},
            }
            confirms = {
                "acc_ok": {"state": "confirmed"},
                "acc_unconfirmed": {"state": "none"},
                "acc_capped": {"state": "confirmed"},
            }
            eligible = pr_bot.select_eligible_accounts(
                accounts, limits, confirms,
                confirm_required=True, action="follow", delay=15.0,
                state=pr_bot.BotState(), profiles_dir=pdir, now=1000.0,
            )
            self.assertEqual(eligible, ["acc_ok"])

    def test_confirmation_fallback_to_post_1(self) -> None:
        clock = FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "profiles"
            _create_fake_profile(pdir, "first_acount")

            client = MagicMock()
            client.confirm_status.side_effect = [
                {"ok": True, "required": True, "accounts": [{"username": "first_acount", "state": "none", "how": "like_task"}]},
                {"ok": True, "required": True, "accounts": [{"username": "first_acount", "state": "waiting", "post_url": "https://www.instagram.com/p/EXAM123/"}]},
            ]
            client.account_cooldown_remaining.return_value = 0.0
            client.get_order.side_effect = TemporaryAPIError("empty", {"error": "empty", "retry_after": 60})

            executor = MagicMock()
            executor.perform_action.return_value = ActionResult("done", "liked")

            accounts = {"first_acount": pr_bot.AccountConfig("first_acount")}
            state = pr_bot.BotState()
            cfg = {"profiles_dir": str(pdir), "earnings_csv": str(Path(tmp) / "earnings.csv")}

            req, _ = pr_bot.handle_confirmations(client, executor, accounts, state, cfg, now_fn=clock)
            self.assertTrue(req)
            executor.perform_action.assert_called_once_with(
                "first_acount", "like", "https://www.instagram.com/p/EXAM123/", proxy=None
            )
            client.check.assert_not_called()
            self.assertAlmostEqual(state.confirm_retry_until["first_acount"], clock.now + 60.0)

    def test_production_cycle_routing_and_ttl_safety(self) -> None:
        clock = FakeClock(start=2000.0)
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "profiles"
            for u in ("u1", "u2", "u3", "u4"):
                _create_fake_profile(pdir, u)

            csv_path = Path(tmp) / "earnings.csv"
            accounts = {u: pr_bot.AccountConfig(u, check_status="passed") for u in ("u1", "u2", "u3", "u4")}

            client = MagicMock()
            client.confirm_status.return_value = {"ok": True, "required": False, "accounts": []}
            client.services.return_value = [
                {"service_id": 1, "name": "Follow on Instagram", "platform": "instagram", "action": "follow", "reward": 0.00144, "available": 4, "delay": 15}
            ]
            client.all_account_limits.return_value = [
                {"username": u, "follow": {"hour": {"used": 0, "cap": 25}, "day": {"used": 0, "cap": 75}, "wait": 0}}
                for u in ("u1", "u2", "u3", "u4")
            ]
            client.service_cooldown_remaining.return_value = 0.0
            client.get_orders.return_value = {
                "ok": True,
                "ttl": 600,
                "orders": [
                    {"order_id": 101, "url": "https://www.instagram.com/t1/", "account": "u1", "reward": 0.00144},
                    {"order_id": 102, "url": "https://www.instagram.com/t2/", "account": "u2", "reward": 0.00144},
                    {"order_id": 103, "url": "https://www.instagram.com/t3/", "account": "u3", "reward": 0.00144},
                    {"order_id": 104, "url": "https://www.instagram.com/t4/", "account": "u4", "reward": 0.00144},
                ],
            }
            client.report.return_value = {
                "ok": True,
                "settled": 1,
                "results": [{"order_id": 101, "account": "u1", "ok": True, "status": "on_check", "reward": 0.00144}],
            }

            def fake_perform(uname: str, action: str, url: str, proxy=None) -> ActionResult:
                if uname == "u1":
                    return ActionResult("done", "followed")
                if uname == "u2":
                    return ActionResult("broken_link", "unavailable")
                if uname == "u3":
                    clock.now += 530.0  # Push u4 past ttl_safety_sec (520s).
                    return ActionResult("account_blocked", "checkpoint")
                return ActionResult("done", "should_not_run")

            executor = MagicMock()
            executor.perform_action.side_effect = fake_perform

            state = pr_bot.BotState()
            cfg = {
                "profiles_dir": str(pdir),
                "earnings_csv": str(csv_path),
                "batch_size": 20,
                "ttl_safety_sec": 520,
                "action_jitter_sec": [0.0, 0.0],
                "prefer_follow_first": True,
            }
            reported = pr_bot.run_production_cycle(
                client, executor, accounts, state, cfg, now_fn=clock, sleep_fn=clock.sleep
            )

            self.assertEqual(reported, 1)
            client.report.assert_called_once_with([{"order_id": 101, "account": "u1"}])
            client.cancel.assert_called_once_with(102, "u2")
            client.ignore.assert_any_call(103, "u3")
            client.ignore.assert_any_call(104, "u4")
            self.assertGreater(state.paused_until["u3"], clock.now)

            with csv_path.open(encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            statuses = {r["order_id"]: r["status"] for r in rows}
            self.assertEqual(
                statuses,
                {
                    "101": "on_check",
                    "102": "canceled",
                    "103": "ignored_blocked",
                    "104": "ignored_ttl_safety",
                },
            )
            self.assertTrue(has_local_profile("u1", base_dir=pdir))

    def test_confirmation_dynamic_service_and_failed_retry_after(self) -> None:
        clock = FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "profiles"
            _create_fake_profile(pdir, "u_failed")
            _create_fake_profile(pdir, "u_chk_fail")

            client = MagicMock()
            client.confirm_status.return_value = {
                "ok": True,
                "required": True,
                "accounts": [
                    {"username": "u_failed", "state": "failed", "retry_after": 90},
                    {"username": "u_chk_fail", "state": "none"},
                ],
            }
            executor = MagicMock()
            accounts = {
                "u_failed": pr_bot.AccountConfig("u_failed", check_status="passed"),
                "u_chk_fail": pr_bot.AccountConfig("u_chk_fail", check_status="failed"),
            }
            state = pr_bot.BotState()
            cfg = {"profiles_dir": str(pdir), "earnings_csv": str(Path(tmp) / "earnings.csv")}

            svcs = [{"service_id": 42, "platform": "instagram", "action": "like", "available": 5, "reward": 0.0005}]
            self.assertEqual(pr_bot._resolve_instagram_like_service_id(svcs), 42)
            req, _ = pr_bot.handle_confirmations(client, executor, accounts, state, cfg, services=svcs, now_fn=clock)
            self.assertTrue(req)
            executor.perform_action.assert_not_called()
            self.assertAlmostEqual(state.confirm_retry_until["u_failed"], clock.now + 90.0)

    def test_skipped_accounts_apply_pause_and_doctor_ok(self) -> None:
        clock = FakeClock(start=3000.0)
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "profiles"
            _create_fake_profile(pdir, "u1")
            accounts = {"u1": pr_bot.AccountConfig("u1", check_status="passed")}

            client = MagicMock()
            client.confirm_status.return_value = {"ok": True, "required": False, "accounts": []}
            client.services.return_value = [
                {"service_id": 1, "name": "Follow", "platform": "instagram", "action": "follow", "reward": 0.001, "available": 1, "delay": 15}
            ]
            client.all_account_limits.return_value = []
            client.service_cooldown_remaining.return_value = 0.0
            client.get_orders.return_value = {
                "ok": True,
                "ttl": 600,
                "orders": [],
                "skipped": [{"account": "u1", "error": "account_limit", "limit": "pace", "retry_after": 45}],
            }
            executor = MagicMock()
            state = pr_bot.BotState()
            cfg = {"profiles_dir": str(pdir), "earnings_csv": str(Path(tmp) / "earnings.csv"), "action_jitter_sec": [0.0, 0.0]}

            pr_bot.run_production_cycle(client, executor, accounts, state, cfg, now_fn=clock, sleep_fn=clock.sleep)
            self.assertAlmostEqual(state.paused_until["u1"], clock.now + 45.0)

            client.health.return_value = {"ok": True, "version": "2.1.0", "redis": True}
            fake_exe = Path(tmp) / "chrome"
            fake_exe.write_text("bin", encoding="utf-8")
            cfg_path = Path(tmp) / "accounts.json"
            cfg_path.write_text('{"accounts": [{"username": "u1"}]}', encoding="utf-8")
            with patch("playwright.sync_api.sync_playwright") as mock_pw:
                mock_pw.return_value.__enter__.return_value.chromium.executable_path = str(fake_exe)
                rc = pr_bot.cmd_doctor(client, {"accounts": [{"username": "u1"}], "profiles_dir": str(pdir)}, config_path=cfg_path, env_path=".env")
            self.assertEqual(rc, 0)

    def test_cli_web_subcommand_parses(self) -> None:
        parser = pr_bot.build_parser()
        args = parser.parse_args(["web", "--host", "0.0.0.0", "--port", "8080"])
        self.assertEqual(args.command, "web")
        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 8080)


if __name__ == "__main__":
    unittest.main()
