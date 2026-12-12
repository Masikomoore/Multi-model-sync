#!/usr/bin/env python3
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("setup_codex", HERE / "setup_codex.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class SetupCodexTests(unittest.TestCase):
    def test_load_catalog_models_skips_hidden_entries(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "catalog.json"
            path.write_text(
                json.dumps({
                    "models": [
                        {"slug": "gpt-6.2-sol", "visibility": "list"},
                        {"slug": "old-retired", "visibility": "hide"},
                        {"slug": "gemini-4-neon"},
                    ]
                }),
                encoding="utf-8",
            )
            self.assertEqual(mod.load_catalog_models(path), ["gpt-6.2-sol", "gemini-4-neon"])

    def test_choose_model_uses_requested_model(self):
        self.assertEqual(mod.choose_model(["gpt-6.2-sol", "gemini-4-neon"], "gemini-4-neon", False), "gemini-4-neon")

    def test_choose_model_prefers_default_model(self):
        self.assertEqual(mod.choose_model(["gpt-6.3-astra", "gpt-6.2-sol"], None, False), "gpt-6.2-sol")

    def test_choose_model_rejects_unknown_model(self):
        with self.assertRaises(RuntimeError):
            mod.choose_model(["gpt-6.2-sol"], "missing", False)

    def test_region_selection(self):
        args_jp = type("Args", (), {"provider_url": None, "provider_region": "jp"})()
        self.assertEqual(mod.resolve_provider(args_jp, False), ("jp", "https://jp.xcli.si"))
        args_us = type("Args", (), {"provider_url": None, "provider_region": "us"})()
        self.assertEqual(mod.resolve_provider(args_us, False), ("us", "https://us.xcli.si"))

    def test_provider_url_validation(self):
        mod.validate_provider_url("https://relay.example.com")
        with self.assertRaises(RuntimeError):
            mod.validate_provider_url("http://relay.example.com")
        with self.assertRaises(RuntimeError):
            mod.validate_provider_url("https://relay.example.com/?token=secret")

    def test_resolve_env_key(self):
        args = type("Args", (), {"env_key": None})()
        self.assertEqual(mod.resolve_env_key(args, False), "XCLI_API_KEY")
        custom = type("Args", (), {"env_key": "MY_RELAY_KEY"})()
        self.assertEqual(mod.resolve_env_key(custom, False), "MY_RELAY_KEY")
        invalid = type("Args", (), {"env_key": "bad-name"})()
        with self.assertRaises(RuntimeError):
            mod.resolve_env_key(invalid, False)

    def test_existing_xcli_and_legacy_xclis_config_detection(self):
        self.assertTrue(mod.is_xclis_configured('model_provider = "xcli"\n[model_providers.xcli]\n'))
        self.assertTrue(mod.is_xclis_configured('model_provider = "xclis_ai"\n[model_providers.xclis_ai]\n'))
        self.assertFalse(mod.is_xclis_configured('model_provider = "openai"\n'))


if __name__ == "__main__":
    unittest.main()
