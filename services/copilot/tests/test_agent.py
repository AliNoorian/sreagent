from __future__ import annotations

import asyncio
import unittest

from app.agent import Agent
from app.llm import Completion, ToolCall


class _LLM:
    def __init__(self):
        self.calls = 0

    async def complete(self, _messages, tools, temperature=None):
        self.calls += 1
        if self.calls == 1:
            names = {tool["name"] for tool in tools}
            assert "get_fleet_status" in names
            assert "list_changes" not in names
            return Completion(
                text="",
                tool_calls=[
                    ToolCall("call-1", "get_fleet_status", {})
                ],
                prompt_tokens=3,
                output_tokens=1,
            )
        return Completion(
            text="IMPACT Healthy fleet.\nNEXT No action.",
            prompt_tokens=4,
            output_tokens=5,
        )


class _Context:
    read_only = True
    incident_id = None
    available_tools = {"get_fleet_status"}

    def __init__(self):
        self.on_step = None
        self.persisted = None

    async def invoke(self, name, arguments):
        self.assertions = (name, arguments)
        return {"query": "fleet snapshot", "rows": 1}

    async def persist_run(self, run):
        self.persisted = run


class _ManyToolsLLM:
    def __init__(self):
        self.calls = 0

    async def complete(self, _messages, _tools, temperature=None):
        self.calls += 1
        if self.calls == 1:
            return Completion(
                text="",
                tool_calls=[
                    ToolCall(f"call-{index}", "get_fleet_status", {})
                    for index in range(10)
                ],
            )
        return Completion(text="Bounded answer.")


class _CountingContext(_Context):
    def __init__(self):
        super().__init__()
        self.invocations = 0

    async def invoke(self, name, arguments):
        self.invocations += 1
        return await super().invoke(name, arguments)


class _SlowLLM:
    async def complete(self, _messages, _tools, temperature=None):
        await asyncio.sleep(0.05)
        return Completion(text="Too late.")


class AgentStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_agent_streams_tool_progress_and_persists_answer(self):
        context = _Context()
        events = [
            event
            async for event in Agent(_LLM(), context).stream(
                "Is the fleet healthy?", {"view": "one-shot"}
            )
        ]
        kinds = [event["type"] for event in events]
        self.assertIn("tool_start", kinds)
        self.assertIn("tool_result", kinds)
        self.assertEqual(kinds[-1], "done")
        self.assertEqual(events[-1]["evidence"][0]["query"], "fleet snapshot")
        self.assertIsNotNone(context.persisted)

    async def test_tool_calls_are_bounded_per_model_turn(self):
        context = _CountingContext()
        run = await Agent(
            _ManyToolsLLM(),
            context,
            max_tool_calls_per_step=4,
        ).investigate("Check the fleet.")
        self.assertEqual(context.invocations, 4)
        self.assertEqual(len(run.steps), 5)
        self.assertEqual(run.answer, "Bounded answer.")

    async def test_wall_clock_budget_returns_a_persisted_bounded_answer(self):
        context = _Context()
        run = await Agent(
            _SlowLLM(),
            context,
            wall_clock_s=0.01,
        ).investigate("Check the fleet.")
        self.assertEqual(run.stopped_because, "wall-clock budget exhausted")
        self.assertIn("execution budget", run.answer)
        self.assertIs(context.persisted, run)


if __name__ == "__main__":
    unittest.main()
