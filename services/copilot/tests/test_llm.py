from __future__ import annotations

import json
import unittest

import httpx

from app.llm import OpenAICompatible, ProviderError
from app.settings import LLMSettings


def settings(**overrides) -> LLMSettings:
    values = {
        "provider": "openai_compatible",
        "base_url": "https://llm.example.com/v1",
        "model": "qwen/tool-model",
        "api_key": "secret-test-key",
        "max_retries": 0,
        "retry_backoff_s": 0.0,
    }
    values.update(overrides)
    return LLMSettings(**values)


class OpenAICompatibleTests(unittest.IsolatedAsyncioTestCase):
    async def test_sends_bearer_key_to_chat_completions(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["authorization"] = request.headers["authorization"]
            seen["idempotency_key"] = request.headers["idempotency-key"]
            seen["payload"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": "OK"}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                },
            )

        llm = OpenAICompatible(
            settings(), transport=httpx.MockTransport(handler)
        )
        try:
            result = await llm.complete(
                [{"role": "user", "content": "test"}],
                tools=[],
            )
        finally:
            await llm.aclose()

        self.assertEqual(seen["url"], "https://llm.example.com/v1/chat/completions")
        self.assertEqual(seen["authorization"], "Bearer secret-test-key")
        self.assertTrue(seen["idempotency_key"])
        self.assertEqual(seen["payload"]["model"], "qwen/tool-model")
        self.assertEqual(seen["payload"]["max_tokens"], 4096)
        self.assertEqual(result.text, "OK")

    async def test_retries_transient_failure(self):
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(503, json={"error": {"message": "busy"}})
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": "recovered"}, "finish_reason": "stop"}
                    ]
                },
            )

        llm = OpenAICompatible(
            settings(max_retries=1),
            transport=httpx.MockTransport(handler),
        )
        try:
            result = await llm.complete(
                [{"role": "user", "content": "test"}],
                tools=[],
            )
        finally:
            await llm.aclose()

        self.assertEqual(calls, 2)
        self.assertEqual(result.text, "recovered")

    async def test_error_never_contains_api_key(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401,
                json={"error": {"message": "bad secret-test-key"}},
            )

        llm = OpenAICompatible(
            settings(), transport=httpx.MockTransport(handler)
        )
        try:
            with self.assertRaises(ProviderError) as caught:
                await llm.complete(
                    [{"role": "user", "content": "test"}],
                    tools=[],
                )
        finally:
            await llm.aclose()

        self.assertNotIn("secret-test-key", str(caught.exception))
        self.assertIn("[redacted]", str(caught.exception))

    async def test_probe_uses_models_endpoint(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), "https://llm.example.com/v1/models")
            return httpx.Response(
                200,
                json={"object": "list", "data": [{"id": "qwen/tool-model"}]},
            )

        llm = OpenAICompatible(
            settings(), transport=httpx.MockTransport(handler)
        )
        try:
            result = await llm.probe()
        finally:
            await llm.aclose()

        self.assertTrue(result.ok)
        self.assertTrue(result.model_available)


if __name__ == "__main__":
    unittest.main()
