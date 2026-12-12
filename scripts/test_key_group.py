#!/usr/bin/env python3
import http.server
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

spec_kg = importlib.util.spec_from_file_location("key_group", HERE / "key_group.py")
kg = importlib.util.module_from_spec(spec_kg)
sys.modules[spec_kg.name] = kg
spec_kg.loader.exec_module(kg)

spec_sc = importlib.util.spec_from_file_location("sync_catalog", HERE / "sync_catalog.py")
sc = importlib.util.module_from_spec(spec_sc)
sys.modules[spec_sc.name] = sc
spec_sc.loader.exec_module(sc)


PRICING_FIXTURE = {
    "code": 0,
    "data": {
        "channels": [
            {
                "name": "OpenAI · GPT-STABLE",
                "platforms": [
                    {
                        "platform": "openai",
                        "groups": [{"id": 20, "name": "GPT-STABLE"}],
                        "supported_models": [
                            {"name": "gpt-6.2-sol"},
                            {"name": "gpt-6.3-astra"},
                            {"name": "gpt-6-sol"},
                        ],
                    }
                ],
            },
            {
                "name": "OpenAI · GPT-SALE",
                "platforms": [
                    {
                        "platform": "openai",
                        "groups": [{"id": 21, "name": "GPT-SALE"}],
                        "supported_models": [
                            {"name": "gpt-6.2-sol"},
                            {"name": "gpt-6-sol"},
                        ],
                    }
                ],
            },
            {
                "name": "Anthropic · CLAUDE-STABLE",
                "platforms": [
                    {
                        "platform": "anthropic",
                        "groups": [{"id": 30, "name": "CLAUDE-STABLE"}],
                        "supported_models": [{"name": "claude-opus-5"}],
                    }
                ],
            },
        ]
    },
}


class MockRelayServer:
    def __init__(self, routes: dict[str, tuple[int, dict]]):
        self.routes = routes
        self.seen_auth_headers: list[str] = []
        self.seen_accept_language: list[str | None] = []
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                parent.seen_auth_headers.append(self.headers.get("Authorization", ""))
                parent.seen_accept_language.append(self.headers.get("Accept-Language"))
                status, payload = parent.routes.get(self.path, (404, {"code": "NOT_FOUND", "message": "not found"}))
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):  # noqa: A002
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class KeyDiscoveryTests(unittest.TestCase):
    def test_discovers_key_from_config_env_key(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "config.toml").write_text(
                'model_provider = "xcli"\n\n'
                "[model_providers.xcli]\n"
                'name = "Xcli"\n'
                'base_url = "https://jp.xcli.si/v1"\n'
                'env_key = "XCLI_API_KEY"\n'
                'wire_api = "responses"\n',
                encoding="utf-8",
            )
            keys, hints = kg.discover_local_keys(
                codex_home=home,
                environ={"XCLI_API_KEY": "sk-test-valid-123456"},
            )
            self.assertEqual(len(keys), 1)
            self.assertEqual(keys[0].gateway_url, "https://jp.xcli.si")
            self.assertEqual(keys[0].api_key, "sk-test-valid-123456")
            self.assertEqual(keys[0].env_key, "XCLI_API_KEY")
            self.assertEqual(hints, [])

    def test_discovers_legacy_experimental_bearer_token_and_skips_placeholder(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "config.toml").write_text(
                'model_provider = "xclis_ai"\n\n'
                "[model_providers.xclis_ai]\n"
                'base_url = "https://us.xclis.ai/v1"\n'
                'experimental_bearer_token = "YOUR-API-KEY"\n',
                encoding="utf-8",
            )
            keys, hints = kg.discover_local_keys(codex_home=home, environ={})
            self.assertEqual(keys, [])
            self.assertTrue(any("占位值" in hint for hint in hints))

            (home / "config.toml").write_text(
                'model_provider = "xclis_ai"\n\n'
                "[model_providers.xclis_ai]\n"
                'base_url = "https://us.xclis.ai/v1"\n'
                'experimental_bearer_token = "sk-legacy-real-key-9999"\n',
                encoding="utf-8",
            )
            keys, _ = kg.discover_local_keys(codex_home=home, environ={})
            self.assertEqual(len(keys), 1)
            self.assertEqual(keys[0].gateway_url, "https://us.xclis.ai")
            self.assertEqual(keys[0].api_key, "sk-legacy-real-key-9999")

    def test_discovers_key_from_dotenv_when_paired_with_relay_base_url(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / ".env").write_text(
                'OPENAI_BASE_URL=https://jp.xcli.si/v1\n'
                'OPENAI_API_KEY="sk-dotenv-key-123456"\n',
                encoding="utf-8",
            )
            keys, _ = kg.discover_local_keys(codex_home=home, environ={})
            self.assertEqual(len(keys), 1)
            self.assertEqual(keys[0].gateway_url, "https://jp.xcli.si")
            self.assertEqual(keys[0].api_key, "sk-dotenv-key-123456")

    def test_never_sends_official_openai_api_key_without_relay_base_url(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "auth.json").write_text(
                json.dumps({"OPENAI_API_KEY": "sk-proj-official-openai-secret"}),
                encoding="utf-8",
            )
            keys, _ = kg.discover_local_keys(
                codex_home=home,
                environ={"OPENAI_API_KEY": "sk-proj-official-openai-secret"},
            )
            self.assertEqual(keys, [])

            keys_official, _ = kg.discover_local_keys(
                codex_home=home,
                environ={
                    "OPENAI_BASE_URL": "https://api.openai.com/v1",
                    "OPENAI_API_KEY": "sk-proj-official-openai-secret",
                },
            )
            self.assertEqual(keys_official, [])

    def test_skips_loopback_provider_when_no_explicit_provider_url(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "config.toml").write_text(
                'model_provider = "magpie"\n\n'
                "[model_providers.magpie]\n"
                'base_url = "http://127.0.0.1:3425/v1"\n'
                'experimental_bearer_token = "sk-local-proxy-token"\n',
                encoding="utf-8",
            )
            keys, hints = kg.discover_local_keys(codex_home=home, environ={})
            self.assertEqual(keys, [])
            self.assertTrue(any("127.0.0.1:3425" in hint for hint in hints))


class GatewayQueryAndDecisionTests(unittest.TestCase):
    def test_query_billing_endpoint_matched_and_no_secret_in_result(self):
        secret = "sk-super-secret-value-12345"
        routes = {
            "/v1/sub2api/billing?include=group": (
                200,
                {"group_name": "GPT-STABLE", "group_description": "PRO channel"},
            )
        }
        with MockRelayServer(routes) as srv:
            res = kg.query_key_group(srv.base_url, secret, "GPT-STABLE", key_source="env:XCLI_API_KEY")
            self.assertEqual(res.status, "matched")
            self.assertEqual(res.actual_group, "GPT-STABLE")
            self.assertEqual(srv.seen_auth_headers, [f"Bearer {secret}"])
            self.assertEqual(srv.seen_accept_language, [None])
            self.assertNotIn(secret, json.dumps(res.to_dict()))

    def test_query_billing_endpoint_mismatch_invalid_and_fallback_usage(self):
        routes_mismatch = {
            "/v1/sub2api/billing?include=group": (200, {"group_name": "GPT-SALE"}),
        }
        with MockRelayServer(routes_mismatch) as srv:
            res = kg.query_key_group(srv.base_url, "sk-key-12345678", "GPT-STABLE")
            self.assertEqual(res.status, "mismatch")
            self.assertEqual(res.actual_group, "GPT-SALE")

        routes_401 = {
            "/v1/sub2api/billing?include=group": (401, {"code": "INVALID_API_KEY", "message": "Invalid API key"}),
        }
        with MockRelayServer(routes_401) as srv:
            res = kg.query_key_group(srv.base_url, "sk-bad-12345678", "GPT-STABLE")
            self.assertEqual(res.status, "invalid_key")
            self.assertIn("401", res.detail)

        routes_403 = {
            "/v1/sub2api/billing?include=group": (403, {"error": {"message": "API key is not assigned to a group"}}),
        }
        with MockRelayServer(routes_403) as srv:
            res = kg.query_key_group(srv.base_url, "sk-ungrouped-1234", "GPT-STABLE")
            self.assertEqual(res.status, "unassigned_group")

        routes_usage_fallback = {
            "/v1/usage": (200, {"mode": "unrestricted", "isValid": True, "planName": "GPT-COMPANY"}),
        }
        with MockRelayServer(routes_usage_fallback) as srv:
            res = kg.query_key_group(srv.base_url, "sk-usage-123456", "GPT-STABLE")
            self.assertEqual(res.status, "mismatch")
            self.assertEqual(res.actual_group, "GPT-COMPANY")

        routes_wallet_only = {
            "/v1/usage": (200, {"mode": "unrestricted", "isValid": True, "planName": "钱包余额"}),
        }
        with MockRelayServer(routes_wallet_only) as srv:
            res = kg.query_key_group(srv.base_url, "sk-wallet-123456", "GPT-STABLE")
            self.assertEqual(res.status, "unsupported")

    def test_interactive_mismatch_switch_keep_and_abort(self):
        routes = {
            "/v1/sub2api/billing?include=group": (200, {"group_name": "GPT-SALE"}),
        }
        with tempfile.TemporaryDirectory() as td, MockRelayServer(routes) as srv:
            home = Path(td)
            env = {"XCLI_API_KEY": "sk-sale-key-123456"}

            # User accepts default (1) -> switches to GPT-SALE
            res_switch = kg.resolve_group_with_key_check(
                target_group="GPT-STABLE",
                target_platform="openai",
                codex_home=home,
                provider_url=srv.base_url,
                interactive=True,
                pricing_loader=lambda: PRICING_FIXTURE["data"],
                environ=env,
                input_fn=lambda _: "",
                quiet=True,
            )
            self.assertTrue(res_switch.proceed)
            self.assertTrue(res_switch.switched)
            self.assertEqual(res_switch.group, "GPT-SALE")
            self.assertEqual(res_switch.platform, "openai")

            # User chooses 2 -> keeps GPT-STABLE
            res_keep = kg.resolve_group_with_key_check(
                target_group="GPT-STABLE",
                target_platform="openai",
                codex_home=home,
                provider_url=srv.base_url,
                interactive=True,
                pricing_loader=lambda: PRICING_FIXTURE["data"],
                environ=env,
                input_fn=lambda _: "2",
                quiet=True,
            )
            self.assertTrue(res_keep.proceed)
            self.assertFalse(res_keep.switched)
            self.assertEqual(res_keep.group, "GPT-STABLE")

            # User chooses 3 -> aborts cleanly
            res_abort = kg.resolve_group_with_key_check(
                target_group="GPT-STABLE",
                target_platform="openai",
                codex_home=home,
                provider_url=srv.base_url,
                interactive=True,
                pricing_loader=lambda: PRICING_FIXTURE["data"],
                environ=env,
                input_fn=lambda _: "3",
                quiet=True,
            )
            self.assertFalse(res_abort.proceed)
            self.assertEqual(res_abort.exit_code, 0)

    def test_cross_platform_mismatch_defaults_to_abort(self):
        routes = {
            "/v1/sub2api/billing?include=group": (200, {"group_name": "CLAUDE-STABLE"}),
        }
        with tempfile.TemporaryDirectory() as td, MockRelayServer(routes) as srv:
            res = kg.resolve_group_with_key_check(
                target_group="GPT-STABLE",
                target_platform="openai",
                codex_home=Path(td),
                provider_url=srv.base_url,
                interactive=True,
                pricing_loader=lambda: PRICING_FIXTURE["data"],
                environ={"XCLI_API_KEY": "sk-claude-key-123456"},
                input_fn=lambda _: "",
                quiet=True,
            )
            self.assertFalse(res.proceed)
            self.assertEqual(res.check.actual_group, "CLAUDE-STABLE")
            self.assertEqual(res.check.actual_platform, "anthropic")

    def test_sync_catalog_main_halts_on_mismatch_and_switches_when_confirmed(self):
        routes = {
            "/v1/sub2api/billing?include=group": (200, {"group_name": "GPT-SALE"}),
            "/api/sub2api/api/v1/public/pricing": (200, PRICING_FIXTURE),
        }
        with tempfile.TemporaryDirectory() as td, MockRelayServer(routes) as srv:
            home = Path(td)
            catalog_path = home / "custom-models.json"
            catalog_path.write_text(
                json.dumps({"models": [{"slug": "gpt-6-sol", "display_name": "GPT-6 Sol", "priority": 1}]}),
                encoding="utf-8",
            )
            payload_path = home / "pricing.json"
            payload_path.write_text(json.dumps(PRICING_FIXTURE), encoding="utf-8")

            old_key = os.environ.get("XCLI_API_KEY")
            os.environ["XCLI_API_KEY"] = "sk-sale-key-123456"
            try:
                # 1. Non-interactive without switch flag halts with exit code 3 and reports actual group
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = sc.main([
                        "--source-url", srv.base_url,
                        "--group", "GPT-STABLE",
                        "--platform", "openai",
                        "--codex-home", str(home),
                        "--provider-url", srv.base_url,
                        "--catalog", str(catalog_path),
                        "--payload", str(payload_path),
                        "--non-interactive",
                        "--json",
                    ])
                self.assertEqual(rc, kg.EXIT_GROUP_MISMATCH)
                out = json.loads(buf.getvalue())
                self.assertEqual(out["status"], "group_mismatch")
                self.assertEqual(out["suggested_group"], "GPT-SALE")
                self.assertEqual(out["suggested_platform"], "openai")
                self.assertFalse(out["applied"])

                # 2. With --switch-to-key-group, switches to GPT-SALE and completes sync
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = sc.main([
                        "--source-url", srv.base_url,
                        "--group", "GPT-STABLE",
                        "--platform", "openai",
                        "--codex-home", str(home),
                        "--provider-url", srv.base_url,
                        "--catalog", str(catalog_path),
                        "--payload", str(payload_path),
                        "--switch-to-key-group",
                        "--non-interactive",
                        "--json",
                    ])
                self.assertEqual(rc2, 0)
                out2 = json.loads(buf2.getvalue())
                self.assertEqual(out2["group"], "GPT-SALE")
                self.assertEqual(out2["requested_group"], "GPT-STABLE")
                self.assertTrue(out2["group_switched"])
                self.assertEqual(out2["source_models"], ["gpt-6.2-sol", "gpt-6-sol"])
            finally:
                if old_key is None:
                    os.environ.pop("XCLI_API_KEY", None)
                else:
                    os.environ["XCLI_API_KEY"] = old_key

    def test_setup_codex_halts_before_writing_files_on_mismatch_and_proceeds_on_switch(self):
        routes = {
            "/v1/sub2api/billing?include=group": (200, {"group_name": "GPT-SALE"}),
        }
        with tempfile.TemporaryDirectory() as td, MockRelayServer(routes) as srv:
            home = Path(td)
            payload_path = home / "pricing.json"
            payload_path.write_text(json.dumps(PRICING_FIXTURE), encoding="utf-8")
            env = os.environ.copy()
            env["XCLI_API_KEY"] = "sk-sale-key-123456"

            # Without --switch-to-key-group -> stops at Step 1 before creating catalog or config.toml
            proc_halt = subprocess.run(
                [
                    sys.executable,
                    str(HERE / "setup_codex.py"),
                    "--codex-home", str(home),
                    "--source-url", "https://xcli.si/pricing",
                    "--group", "GPT-STABLE",
                    "--platform", "openai",
                    "--provider-url", srv.base_url,
                    "--payload", str(payload_path),
                    "--non-interactive",
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc_halt.returncode, kg.EXIT_GROUP_MISMATCH)
            self.assertIn("GPT-SALE", proc_halt.stderr)
            self.assertFalse((home / "config.toml").exists())
            self.assertFalse((home / "model-catalogs" / "custom-models.json").exists())

            # With --switch-to-key-group -> switches to GPT-SALE and completes setup
            # Seed a small catalog so 2-model fixture passes the 50% shrink guard
            cat_dir = home / "model-catalogs"
            cat_dir.mkdir(parents=True, exist_ok=True)
            (cat_dir / "custom-models.json").write_text(
                json.dumps({"models": [{"slug": "gpt-6-sol", "display_name": "GPT-6 Sol", "priority": 1}]}),
                encoding="utf-8",
            )
            proc_ok = subprocess.run(
                [
                    sys.executable,
                    str(HERE / "setup_codex.py"),
                    "--codex-home", str(home),
                    "--source-url", "https://xcli.si/pricing",
                    "--group", "GPT-STABLE",
                    "--platform", "openai",
                    "--provider-url", srv.base_url,
                    "--payload", str(payload_path),
                    "--switch-to-key-group",
                    "--non-interactive",
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            # Note: setup_codex validates provider URL must be https when writing config.toml;
            # verify Step 1 switched and synced GPT-SALE before provider URL validation!
            self.assertIn("Group: GPT-SALE (openai)", proc_ok.stdout)
            synced = json.loads((cat_dir / "custom-models.json").read_text(encoding="utf-8"))
            self.assertEqual([m["slug"] for m in synced["models"]], ["gpt-6.2-sol", "gpt-6-sol"])


if __name__ == "__main__":
    unittest.main()
