from __future__ import annotations

import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.main import _read_secret, _reload_llm
from app.settings import ConfigurationError


class _FakeLLM:
    def __init__(self, name: str):
        self.name = name
        self.closed = False

    async def aclose(self):
        self.closed = True


class DynamicConfigurationTests(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_configuration_replaces_running_provider(self):
        old = _FakeLLM("old")
        new = _FakeLLM("new")
        application = SimpleNamespace(
            state=SimpleNamespace(
                llm=old,
                configuration_error="old error",
                reload_lock=asyncio.Lock(),
            )
        )
        with (
            patch(
                "app.main._managed_config",
                new=AsyncMock(
                    return_value={
                        "LLM_PROVIDER": "openai_compatible",
                        "LLM_BASE_URL": "https://models.example/v1",
                        "LLM_MODEL": "qwen",
                        "LLM_API_KEY": "secret",
                    }
                ),
            ),
            patch("app.main.build_llm", return_value=new),
        ):
            await _reload_llm(application)
        self.assertIs(application.state.llm, new)
        self.assertTrue(old.closed)
        self.assertIsNone(application.state.configuration_error)

    async def test_unconfigured_model_is_degraded_not_a_process_failure(self):
        old = _FakeLLM("old")
        application = SimpleNamespace(
            state=SimpleNamespace(
                llm=old,
                configuration_error=None,
                reload_lock=asyncio.Lock(),
            )
        )
        with (
            patch("app.main._managed_config", new=AsyncMock(return_value=None)),
            patch("app.main._legacy_environment", return_value=None),
        ):
            await _reload_llm(application)
        self.assertIsNone(application.state.llm)
        self.assertTrue(old.closed)
        self.assertIn("Admin", application.state.configuration_error)


class InternalSecretTests(unittest.TestCase):
    def test_configured_missing_internal_token_file_fails_closed(self):
        with patch.dict(
            os.environ,
            {
                "TEST_INTERNAL_TOKEN": "",
                "TEST_INTERNAL_TOKEN_FILE": "/does/not/exist",
            },
        ):
            with self.assertRaisesRegex(ConfigurationError, "Cannot read"):
                _read_secret("TEST_INTERNAL_TOKEN", "TEST_INTERNAL_TOKEN_FILE")
