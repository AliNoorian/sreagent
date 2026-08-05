from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app.llm import Completion
from app.main import (
    InvestigationRequest,
    app,
    internal_investigation_stream,
)


class _LLM:
    def __init__(self):
        self.closed = False

    async def complete(self, _messages, _tools, temperature=None):
        return Completion(text="IMPACT Healthy.\nNEXT No action.")

    async def aclose(self):
        self.closed = True


class _Context:
    read_only = True
    incident_id = None
    available_tools = set()

    def __init__(self):
        self.on_step = None
        self.persisted = None
        self.closed = False

    async def persist_run(self, run):
        self.persisted = run

    async def persist_failure(self, _message, status="failed"):
        return None

    async def aclose(self):
        self.closed = True


class InvestigationEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app.state.investigation_slots = asyncio.Semaphore(1)

    async def test_stream_runs_agent_closes_clients_and_releases_capacity(self):
        llm = _LLM()
        context = _Context()
        request = InvestigationRequest(
            run_id="11111111-1111-1111-1111-111111111111",
            question="Is the fleet healthy?",
            context={"view": "one-shot"},
        )
        with (
            patch.dict(os.environ, {"SREAGENT_INTERNAL_TOKEN": "internal-secret"}),
            patch("app.main._investigation_llm", new=AsyncMock(return_value=llm)),
            patch("app.main.LiveContext", return_value=context),
        ):
            response = await internal_investigation_stream(
                request,
                authorization="Bearer internal-secret",
            )
            events = [event async for event in response.body_iterator]

        self.assertEqual(events[-1]["event"], "done")
        self.assertIsNotNone(context.persisted)
        self.assertTrue(context.closed)
        self.assertTrue(llm.closed)
        self.assertEqual(app.state.investigation_slots._value, 1)

    async def test_stream_rejects_work_when_capacity_is_full(self):
        await app.state.investigation_slots.acquire()
        request = InvestigationRequest(
            run_id="11111111-1111-1111-1111-111111111111",
            question="Is the fleet healthy?",
        )
        with patch.dict(
            os.environ,
            {"SREAGENT_INTERNAL_TOKEN": "internal-secret"},
        ):
            with self.assertRaises(HTTPException) as raised:
                await internal_investigation_stream(
                    request,
                    authorization="Bearer internal-secret",
                )
        self.assertEqual(raised.exception.status_code, 429)


if __name__ == "__main__":
    unittest.main()
