"""The investigation loop.

Deliberately boring: a bounded tool-calling loop with a hard step budget, a
hard wall-clock budget, and a transcript that gets persisted whether the run
succeeds or fails. There is no planner-executor-critic tower here. On a real
page, the thing that matters is that the loop terminates and shows its work.

What makes the output trustworthy is not the loop, it is the contract:
  * every factual claim carries the query that produced it
  * confidence is stated per hypothesis, and "I don't know" is a valid answer
  * remediation is proposed, never executed
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator

from .llm import LLM, ToolCall
from .tools import REGISTRY, schemas

log = logging.getLogger("copilot.agent")

SYSTEM_PROMPT = (Path(__file__).parent.parent / "prompts" / "system.md").read_text()


@dataclass
class Step:
    n: int
    kind: str                 # thought | tool | answer | error
    tool: str | None = None
    args: dict | None = None
    result_summary: str | None = None
    query: str | None = None
    ms: int = 0


@dataclass
class Investigation:
    question: str
    steps: list[Step] = field(default_factory=list)
    answer: str = ""
    evidence: list[dict] = field(default_factory=list)
    prompt_tokens: int = 0
    output_tokens: int = 0
    total_ms: int = 0
    stopped_because: str = "answered"


class Agent:
    def __init__(
        self,
        llm: LLM,
        ctx,
        max_steps: int = 12,
        wall_clock_s: int = 180,
        max_tool_calls: int = 16,
        max_tool_calls_per_step: int = 4,
    ):
        self.llm = llm
        self.ctx = ctx
        self.max_steps = max_steps
        self.wall_clock_s = wall_clock_s
        self.max_tool_calls = max_tool_calls
        self.max_tool_calls_per_step = max_tool_calls_per_step

    async def investigate(self, question: str, context: dict | None = None) -> Investigation:
        run = Investigation(question=question)
        started = time.perf_counter()

        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "system", "content": self._situation(context or {})},
            {"role": "user", "content": question},
        ]
        tools = schemas(
            include_mutating=not self.ctx.read_only or bool(self.ctx.incident_id),
            allowed=getattr(self.ctx, "available_tools", None),
        )
        tool_calls_used = 0

        for n in range(1, self.max_steps + 1):
            remaining = self.wall_clock_s - (time.perf_counter() - started)
            if remaining <= 0:
                run.stopped_because = "wall-clock budget exhausted"
                break

            try:
                completion = await asyncio.wait_for(
                    self.llm.complete(messages, tools),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                run.stopped_because = "wall-clock budget exhausted"
                break
            run.prompt_tokens += completion.prompt_tokens
            run.output_tokens += completion.output_tokens

            if not completion.tool_calls:
                run.answer = completion.text
                run.steps.append(Step(n=n, kind="answer", ms=completion.latency_ms))
                break

            available = self.max_tool_calls - tool_calls_used
            calls = completion.tool_calls[
                : min(self.max_tool_calls_per_step, max(available, 0))
            ]
            if not calls:
                run.stopped_because = "tool-call budget exhausted"
                break
            tool_calls_used += len(calls)

            messages.append({
                "role": "assistant",
                "content": completion.text or None,
                "tool_calls": [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                    for c in calls
                ],
            })

            # Independent tools run concurrently. On a page, ten seconds of
            # sequential round-trips is ten seconds nobody has.
            for call in calls:
                await self._publish(
                    {
                        "type": "tool_start",
                        "step": n,
                        "tool": call.name,
                    }
                )
            remaining = self.wall_clock_s - (time.perf_counter() - started)
            if remaining <= 0:
                run.stopped_because = "wall-clock budget exhausted"
                break
            try:
                results = await asyncio.wait_for(
                    asyncio.gather(
                        *(self._run_tool(call) for call in calls),
                        return_exceptions=True,
                    ),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                run.stopped_because = "wall-clock budget exhausted"
                for call in calls:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(
                            {"error": "Tool execution exceeded the run budget."}
                        ),
                    })
                break

            for call, result in zip(calls, results):
                if isinstance(result, Exception):
                    payload = {"error": f"{type(result).__name__}: {result}"}
                    run.steps.append(Step(n=n, kind="error", tool=call.name, args=call.arguments,
                                          result_summary=payload["error"]))
                    await self._publish(
                        {
                            "type": "tool_result",
                            "step": n,
                            "tool": call.name,
                            "ok": False,
                            "summary": payload["error"],
                        }
                    )
                else:
                    payload = result
                    run.steps.append(Step(
                        n=n, kind="tool", tool=call.name, args=call.arguments,
                        result_summary=_summarise(payload), query=payload.get("query"),
                    ))
                    if payload.get("query"):
                        run.evidence.append({
                            "tool": call.name, "query": payload["query"],
                            "note": payload.get("note"), "rows": payload.get("rows"),
                        })
                    await self._publish(
                        {
                            "type": "tool_result",
                            "step": n,
                            "tool": call.name,
                            "ok": not bool(payload.get("error")),
                            "summary": payload.get("error")
                            or _summarise(payload),
                            "query": payload.get("query"),
                        }
                    )
                messages.append({
                    "role": "tool", "tool_call_id": call.id,
                    "content": json.dumps(payload, default=str)[:12_000],
                })
        else:
            run.stopped_because = "step budget exhausted"

        if not run.answer:
            # Never leave the responder with nothing. Ask for a partial answer
            # using whatever evidence was gathered before the budget ran out.
            remaining = self.wall_clock_s - (time.perf_counter() - started)
            if remaining > 0:
                messages.append({
                    "role": "user",
                    "content": "Budget reached. Summarise what you established, what you ruled "
                               "out, and the single next check you would run. Do not call tools.",
                })
                try:
                    final = await asyncio.wait_for(
                        self.llm.complete(messages, tools=[]),
                        timeout=remaining,
                    )
                    run.answer = final.text
                    run.prompt_tokens += final.prompt_tokens
                    run.output_tokens += final.output_tokens
                except asyncio.TimeoutError:
                    run.stopped_because = "wall-clock budget exhausted"
            if not run.answer:
                run.answer = (
                    "The investigation reached its execution budget before the "
                    "model produced a final answer. Review the evidence below and "
                    "retry with a narrower question."
                )

        run.total_ms = int((time.perf_counter() - started) * 1000)
        await self.ctx.persist_run(run)
        return run

    async def _run_tool(self, call: ToolCall) -> dict:
        allowed = getattr(self.ctx, "available_tools", None)
        if allowed is not None and call.name not in allowed:
            return {"error": f"Tool {call.name} is not available in live investigations."}
        tool = REGISTRY.get(call.name)
        if tool is None:
            return {"error": f"No such tool: {call.name}. Available: {', '.join(REGISTRY)}"}
        if tool.mutating and self.ctx.read_only and not self.ctx.incident_id:
            return {"error": "This tool mutates state and the copilot is in read-only mode."}
        args = {k: v for k, v in call.arguments.items() if k != "_unparsed"}
        return await tool.handler(self.ctx, **args)

    async def _publish(self, event: dict) -> None:
        callback = getattr(self.ctx, "on_step", None)
        if callback is None:
            return
        result = callback(event)
        if inspect.isawaitable(result):
            await result

    def _situation(self, context: dict) -> str:
        """Front-load the facts the model would otherwise burn three tool calls
        discovering: what service, what alert, what the catalog says about it."""
        lines = ["## Situation"]
        if view := context.get("view"):
            lines.append(f"Console view: {view}.")
        if service := context.get("service"):
            lines.append(f"Service under investigation: {service}")
            if spec := context.get("catalog"):
                lines.append(f"Tier {spec.get('tier')}, owned by {spec.get('owner')}.")
                lines.append(f"Depends on: {', '.join(spec.get('dependsOn', [])) or 'nothing recorded'}.")
                if note := spec.get("context"):
                    lines.append(f"Team notes: {note.strip()}")
        if alert := context.get("alert"):
            lines.append(f"Triggering alert: {alert.get('summary')} (severity {alert.get('severity')}, "
                         f"firing since {alert.get('started_at')}).")
        if incident := context.get("incident"):
            lines.append(f"Active incident {incident['ref']} — {incident['title']}.")
            if timeline := incident.get("timeline"):
                lines.append("Timeline so far:")
                lines += [f"  {e['at']} [{e['author']}] {e['body']}" for e in timeline[-15:]]
        lines.append(f"Current time: {context.get('now', 'unknown')}.")
        return "\n".join(lines)

    async def stream(self, question: str, context: dict | None = None) -> AsyncIterator[dict]:
        """SSE for the UI. Emits one event per step so the engineer watches the
        investigation happen and can stop it when it goes somewhere useless."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        previous_callback = getattr(self.ctx, "on_step", None)

        def publish(event: dict) -> None:
            if not queue.full():
                queue.put_nowait(event)

        self.ctx.on_step = publish
        task = asyncio.create_task(self.investigate(question, context))
        try:
            while not task.done() or not queue.empty():
                if not queue.empty():
                    yield queue.get_nowait()
                    continue
                if task.done():
                    break

                queued = asyncio.create_task(queue.get())
                done, _pending = await asyncio.wait(
                    {queued, task},
                    timeout=10,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if queued in done:
                    yield queued.result()
                else:
                    queued.cancel()
                    await asyncio.gather(queued, return_exceptions=True)
                if not done:
                    yield {"type": "heartbeat"}
            run = await task
            yield {"type": "done", "answer": run.answer, "evidence": run.evidence,
                   "steps": len(run.steps), "ms": run.total_ms}
        finally:
            self.ctx.on_step = previous_callback
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def _summarise(payload: dict[str, Any]) -> str:
    if "rows" in payload:
        return f"{payload['rows']} rows"
    if "matches" in payload:
        return f"{len(payload['matches'])} matches"
    return "ok"
