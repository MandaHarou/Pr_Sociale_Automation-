"""Unit tests for shared services (bot_service) and FastAPI Web API (web_app)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from bot_service import ApiKeyManager, ConfigManager, StatsService, mask_proxy, mask_token
from web_app import create_app


class TestBotServicesAndWebApi(unittest.TestCase):
    def test_masking_helpers(self) -> None:
        self.assertEqual(mask_token("prsa_1234567890abcd"), "prsa_...abcd")
        self.assertEqual(mask_token("prsa_short"), "prsa_***")
        self.assertEqual(mask_proxy("http://secretuser:secretpass@10.0.0.1:8080"), "http://***@10.0.0.1:8080")
        self.assertEqual(mask_proxy("http://10.0.0.1:8080"), "http://10.0.0.1:8080")

    def test_api_key_manager_syncs_env_and_never_exposes_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_path = tmp_path / ".env"
            keys_path = tmp_path / "data" / "api_keys.json"
            env_path.write_text('PRSA_TOKEN="prsa_initial_key_0001"\nPRSA_WEB_PASS="keepme"\n', encoding="utf-8")

            with patch.dict("os.environ", {}, clear=True):
                mgr = ApiKeyManager(keys_path=keys_path, env_path=env_path)
                listed = mgr.list_keys()
                self.assertTrue(listed["has_active_token"])
                self.assertEqual(listed["active_masked"], "prsa_...0001")
                self.assertNotIn("prsa_initial_key_0001", json.dumps(listed))

                added = mgr.add_key("Secondaire", "prsa_second_key_9999")
                self.assertEqual(added["masked_token"], "prsa_...9999")
                self.assertEqual(mgr.get_active_token(), "prsa_second_key_9999")
                env_text = env_path.read_text(encoding="utf-8")
                self.assertIn('PRSA_TOKEN="prsa_second_key_9999"', env_text)
                self.assertIn('PRSA_WEB_PASS="keepme"', env_text)

                mgr.select_key("default")
                self.assertEqual(mgr.get_active_token(), "prsa_initial_key_0001")

                mgr.delete_key("default")
                self.assertEqual(mgr.get_active_token(), "prsa_second_key_9999")

    def test_config_and_stats_services(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_path = tmp_path / "accounts.json"
            env_path = tmp_path / ".env"
            csv_path = tmp_path / "earnings_log.csv"

            cm = ConfigManager(config_path=cfg_path, env_path=env_path)
            cm.upsert_account("@Test_User", country="fr", proxy="http://u:p@1.2.3.4:8080", enabled=True)
            # Partial update without proxy preserves existing proxy credentials.
            updated = cm.upsert_account("test_user", enabled=False, keep_existing_proxy_if_omitted=True)
            self.assertEqual(updated["proxy"], "http://u:p@1.2.3.4:8080")
            self.assertFalse(updated["enabled"])

            settings = cm.update_settings({"batch_size": 35, "ttl_safety_sec": 500, "prefer_follow_first": False})
            self.assertEqual(settings["batch_size"], 35)
            self.assertFalse(settings["prefer_follow_first"])

            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["timestamp_utc", "order_id", "account", "service_id", "action", "status", "reward"])
                w.writerow(["2026-12-18T01:00:00+00:00", "1", "test_user", "1", "follow", "on_check", "0.0014"])
                w.writerow(["2026-12-18T01:05:00+00:00", "2", "test_user", "2", "like", "canceled", "0"])

            stats = StatsService(csv_path=csv_path).compute_summary()
            self.assertEqual(stats["total_count"], 2)
            self.assertEqual(stats["validated_count"], 1)
            self.assertEqual(stats["canceled_count"], 1)
            self.assertAlmostEqual(stats["total_estimated_usd"], 0.0014, places=6)

    def test_fastapi_endpoints_without_secret_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_path = tmp_path / ".env"
            cfg_path = tmp_path / "accounts.json"
            keys_path = tmp_path / "data" / "api_keys.json"
            prof_dir = tmp_path / "profiles"
            csv_path = tmp_path / "earnings_log.csv"

            fake_client = MagicMock()
            fake_client.health.return_value = {"ok": True, "version": "2.1.0", "redis": True}
            fake_client.services.return_value = [
                {"service_id": 1, "name": "Follow IG", "platform": "instagram", "action": "follow", "reward": 0.0014, "available": 10, "delay": 15}
            ]
            fake_client.list_all_accounts.return_value = [
                {"username": "insta_one", "platform": "instagram", "status": "active", "check_status": "passed", "tasks_completed": 3}
            ]
            fake_client.confirm_status.return_value = {"ok": True, "required": True, "accounts": [{"username": "insta_one", "state": "confirmed"}]}
            fake_client.all_account_limits.return_value = [
                {"username": "insta_one", "follow": {"hour": {"used": 0, "cap": 20}, "day": {"used": 0, "cap": 60}}, "like": {"hour": {"used": 0, "cap": 30}, "day": {"used": 0, "cap": 90}}}
            ]
            fake_client.add_accounts.return_value = {"ok": True, "added": 1, "already_yours": 0, "check_queued": 1}

            with patch.dict("os.environ", {}, clear=True):
                app = create_app(
                    env_path=env_path,
                    config_path=cfg_path,
                    profiles_dir=prof_dir,
                    earnings_csv=csv_path,
                    keys_path=keys_path,
                    client_factory=lambda _tok: fake_client,
                )
                client = TestClient(app)

                r_index = client.get("/")
                self.assertEqual(r_index.status_code, 200)

                r_key = client.post("/api/keys", json={"label": "Test", "token": "prsa_secret_token_9876"})
                self.assertEqual(r_key.status_code, 200)
                self.assertNotIn("prsa_secret_token_9876", r_key.text)
                self.assertIn("prsa_...9876", r_key.text)

                r_add = client.post(
                    "/api/accounts",
                    json={"username": "@Insta_One", "country": "fr", "proxy": "http://myuser:mypassword@9.9.9.9:3128"},
                )
                self.assertEqual(r_add.status_code, 200)
                self.assertNotIn("mypassword", r_add.text)

                r_accs = client.get("/api/accounts")
                self.assertEqual(r_accs.status_code, 200)
                accs_json = r_accs.json()
                self.assertEqual(len(accs_json["accounts"]), 1)
                self.assertEqual(accs_json["accounts"][0]["masked_proxy"], "http://***@9.9.9.9:3128")
                self.assertNotIn("mypassword", r_accs.text)

                r_dash = client.get("/api/dashboard")
                self.assertEqual(r_dash.status_code, 200)
                self.assertTrue(r_dash.json()["api"]["connected"])
                self.assertAlmostEqual(r_dash.json()["api"]["daily_potential_usd"], 60 * 0.0014, places=5)

                r_wk = client.get("/api/worker/status")
                self.assertEqual(r_wk.status_code, 200)
                self.assertEqual(r_wk.json()["state"], "idle")


if __name__ == "__main__":
    unittest.main()
