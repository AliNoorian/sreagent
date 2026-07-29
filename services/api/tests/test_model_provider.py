from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.model_provider.models import ModelProviderInput, normalize_model_url
from app.routers.model_provider import internal_config


class ModelProviderTests(unittest.TestCase):
    def test_openai_compatible_url_is_normalized_to_v1(self):
        self.assertEqual(
            normalize_model_url(
                "https://models.example/tenant/chat/completions",
                "openai_compatible",
            ),
            "https://models.example/tenant/v1",
        )
        self.assertEqual(
            normalize_model_url("https://models.example/v1/", "openai"),
            "https://models.example/v1",
        )

    def test_anthropic_keeps_provider_root(self):
        self.assertEqual(
            normalize_model_url("https://api.anthropic.com", "anthropic"),
            "https://api.anthropic.com",
        )
        self.assertEqual(
            normalize_model_url(
                "https://gateway.example/tenant/anthropic/v1/messages",
                "anthropic",
            ),
            "https://gateway.example/tenant/anthropic",
        )

    def test_rejects_credentials_and_query_strings(self):
        for value in (
            "https://user:secret@models.example/v1",
            "https://models.example/v1?key=secret",
            "file:///tmp/model",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_model_url(value, "openai_compatible")

    def test_dashboard_payload_supports_private_cidr_and_redacted_key_update(self):
        value = ModelProviderInput.model_validate(
            {
                "provider": "openai_compatible",
                "base_url": "http://10.1.16.12:8000",
                "model": "qwen",
                "api_key": "secret",
                "allowed_cidrs": ["10.1.16.12/32"],
            }
        )
        self.assertEqual(value.base_url, "http://10.1.16.12:8000/v1")
        self.assertEqual(value.allowed_cidrs, ["10.1.16.12/32"])

    def test_rejects_metadata_network_allowlist(self):
        with self.assertRaises(ValidationError):
            ModelProviderInput.model_validate(
                {
                    "provider": "openai_compatible",
                    "base_url": "http://models.internal",
                    "model": "qwen",
                    "allowed_cidrs": ["169.254.0.0/16"],
                }
            )


class ModelProviderRunSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_investigation_retries_when_provider_changes_during_start(self):
        settings = SimpleNamespace(internal_token="internal-secret")
        row = {"slug": "main", "provider": "openai", "model": "gpt-old"}
        config = {
            "LLM_PROVIDER": "openai",
            "LLM_MODEL": "gpt-new",
            "LLM_BASE_URL": "https://models.example/v1",
            "LLM_API_KEY": "secret",
        }
        with (
            patch("app.routers.model_provider.settings", settings),
            patch(
                "app.routers.model_provider.postgres.fetchrow",
                new=AsyncMock(return_value=row),
            ),
            patch(
                "app.routers.model_provider.internal_provider_config",
                new=AsyncMock(return_value=config),
            ),
        ):
            with self.assertRaisesRegex(HTTPException, "provider changed"):
                await internal_config(
                    authorization="Bearer internal-secret",
                    run_id="33333333-3333-3333-3333-333333333333",
                )
