from __future__ import annotations

import unittest
from dataclasses import dataclass, field

import httpx

from app.context import ContextError, LiveContext


@dataclass
class _Run:
    answer: str = "Evidence-backed answer"
    steps: list = field(default_factory=list)
    prompt_tokens: int = 10
    output_tokens: int = 5
    total_ms: int = 42
    stopped_because: str = "answered"


class LiveContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_tools_and_persistence_use_internal_token_and_run_id(self):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if request.url.path.endswith("/tool"):
                return httpx.Response(
                    200,
                    json={"query": "fleet snapshot", "rows": 1},
                )
            return httpx.Response(200, json={"persisted": True})

        context = LiveContext(
            "11111111-1111-1111-1111-111111111111",
            "internal-secret",
            api_url="https://api.example",
            transport=httpx.MockTransport(handler),
        )
        try:
            result = await context.invoke("get_fleet_status", {})
            await context.persist_run(_Run())
        finally:
            await context.aclose()

        self.assertEqual(result["rows"], 1)
        self.assertEqual(len(seen), 2)
        for request in seen:
            self.assertEqual(
                request.headers["authorization"], "Bearer internal-secret"
            )
            self.assertIn(
                "11111111-1111-1111-1111-111111111111",
                request.content.decode(),
            )

    async def test_control_plane_error_is_actionable_and_bounded(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(409, json={"detail": "Run is no longer active."})

        context = LiveContext(
            "11111111-1111-1111-1111-111111111111",
            "internal-secret",
            api_url="https://api.example",
            transport=httpx.MockTransport(handler),
        )
        try:
            with self.assertRaisesRegex(ContextError, "no longer active"):
                await context.invoke("get_fleet_status", {})
        finally:
            await context.aclose()


if __name__ == "__main__":
    unittest.main()
