from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.settings import ConfigurationError, LLMSettings, normalize_base_url


class NormalizeBaseUrlTests(unittest.TestCase):
    def test_appends_v1_to_origin(self):
        self.assertEqual(
            normalize_base_url("https://llm.example.com/"),
            "https://llm.example.com/v1",
        )

    def test_preserves_gateway_prefix(self):
        self.assertEqual(
            normalize_base_url("https://gateway.example.com/tenant/openai/v1/"),
            "https://gateway.example.com/tenant/openai/v1",
        )

    def test_accepts_full_chat_completions_endpoint(self):
        self.assertEqual(
            normalize_base_url(
                "https://gateway.example.com/openai/v1/chat/completions"
            ),
            "https://gateway.example.com/openai/v1",
        )

    def test_rejects_url_credentials(self):
        with self.assertRaisesRegex(ConfigurationError, "must not contain credentials"):
            normalize_base_url("https://user:secret@llm.example.com/v1")

    def test_rejects_query_string(self):
        with self.assertRaisesRegex(ConfigurationError, "query or fragment"):
            normalize_base_url("https://llm.example.com/v1?api_key=secret")

    def test_rejects_whitespace(self):
        with self.assertRaisesRegex(ConfigurationError, "whitespace"):
            normalize_base_url("https://llm example.com/v1")


class SettingsTests(unittest.TestCase):
    def base_env(self) -> dict[str, str]:
        return {
            "LLM_PROVIDER": "openai_compatible",
            "LLM_BASE_URL": "https://llm.example.com",
            "LLM_MODEL": "qwen/tool-model",
            "LLM_API_KEY": "test-key-that-must-not-leak",
        }

    def test_loads_and_redacts_inline_key(self):
        settings = LLMSettings.from_env(self.base_env())
        self.assertEqual(settings.base_url, "https://llm.example.com/v1")
        self.assertTrue(settings.redacted()["api_key_configured"])
        self.assertNotIn(settings.api_key, repr(settings))
        self.assertNotIn(settings.api_key, str(settings.redacted()))

    def test_reads_key_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret_file = Path(tmp) / "llm-key"
            secret_file.write_text("file-secret\n", encoding="utf-8")
            env = self.base_env()
            env["LLM_API_KEY"] = ""
            env["LLM_API_KEY_FILE"] = str(secret_file)
            self.assertEqual(LLMSettings.from_env(env).api_key, "file-secret")

    def test_rejects_two_key_sources(self):
        env = self.base_env()
        env["LLM_API_KEY_FILE"] = "/run/secrets/llm_api_key"
        with self.assertRaisesRegex(ConfigurationError, "only one"):
            LLMSettings.from_env(env)

    def test_requires_model_and_key(self):
        env = self.base_env()
        env["LLM_MODEL"] = ""
        with self.assertRaisesRegex(ConfigurationError, "LLM_MODEL"):
            LLMSettings.from_env(env)

        env = self.base_env()
        env["LLM_API_KEY"] = ""
        with self.assertRaisesRegex(ConfigurationError, "LLM_API_KEY"):
            LLMSettings.from_env(env)

    def test_validates_limits(self):
        env = self.base_env()
        env["LLM_MAX_RETRIES"] = "11"
        with self.assertRaisesRegex(ConfigurationError, "at most 10"):
            LLMSettings.from_env(env)


if __name__ == "__main__":
    unittest.main()
