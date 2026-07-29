"""Production context for the bounded investigation agent.

The copilot process never receives datasource credentials or a user session.
It presents the internal service token and the already-created run id to the
control plane. The control plane derives organisation and tenancy from that
run, validates tool arguments, executes bounded read-only queries, and returns
redacted evidence.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from typing import Any

import httpx


class ContextError(RuntimeError):
    pass


class LiveContext:
    read_only = True
    incident_id = None
    available_tools = {
        "get_fleet_status",
        "get_connection_health",
        "get_active_alerts",
        "get_runtime_health",
        "get_slo_status",
        "compare_window",
        "search_logs",
        "search_runbooks",
        "propose_action",
    }

    def __init__(
        self,
        run_id: str,
        internal_token: str,
        *,
        api_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not internal_token:
            raise ContextError("The internal service token is not configured.")
        self.run_id = run_id
        self.internal_token = internal_token
        self.api_url = (
            api_url or os.getenv("SREAGENT_API_URL", "http://api:8080")
        ).rstrip("/")
        self.on_step = None
        self.proposals: list[dict[str, Any]] = []
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(70, connect=5),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    async def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.post(
            f"{self.api_url}/v1/internal/copilot/tool",
            headers=self._headers(),
            json={
                "run_id": self.run_id,
                "name": name,
                "arguments": arguments,
            },
        )
        return self._payload(response, operation=f"tool {name}")

    async def persist_run(self, run) -> None:
        tool_calls = [
            asdict(step)
            for step in run.steps
            if step.kind in {"tool", "error"}
        ]
        response = await self._client.post(
            f"{self.api_url}/v1/internal/copilot/complete",
            headers=self._headers(),
            json={
                "run_id": self.run_id,
                "status": "completed",
                "answer": run.answer,
                "tool_calls": tool_calls,
                "prompt_tokens": run.prompt_tokens,
                "output_tokens": run.output_tokens,
                "latency_ms": run.total_ms,
                "stopped_because": run.stopped_because,
                "error": None,
            },
        )
        self._payload(response, operation="persist investigation")

    async def persist_failure(
        self,
        message: str,
        *,
        status: str = "failed",
    ) -> None:
        response = await self._client.post(
            f"{self.api_url}/v1/internal/copilot/complete",
            headers=self._headers(),
            json={
                "run_id": self.run_id,
                "status": status,
                "answer": "",
                "tool_calls": [],
                "prompt_tokens": 0,
                "output_tokens": 0,
                "latency_ms": 0,
                "stopped_because": status,
                "error": message[:2000],
            },
        )
        # A disconnected browser may already have marked the run cancelled.
        # Treat that idempotent race as success.
        if response.status_code == 409:
            return
        self._payload(response, operation="persist investigation failure")

    async def timeline(
        self, kind: str, body: str, evidence: dict | None = None
    ) -> None:
        # Ask SREAgent is read-only. Proposed actions are retained in the run's
        # tool-call transcript and only become incident timeline entries after
        # a human explicitly attaches them to an incident.
        self.proposals.append(
            {"kind": kind, "body": body, "evidence": evidence or {}}
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.internal_token}",
            "Accept": "application/json",
        }

    @staticmethod
    def _payload(response: httpx.Response, *, operation: str) -> dict[str, Any]:
        if len(response.content) > 2 * 1024 * 1024:
            raise ContextError(
                f"The control plane returned an oversized response while trying to {operation}."
            )
        try:
            payload = response.json()
        except (ValueError, UnicodeDecodeError) as exc:
            raise ContextError(
                f"The control plane returned invalid JSON while trying to {operation}."
            ) from exc
        if response.status_code < 200 or response.status_code >= 300:
            detail = (
                payload.get("detail")
                if isinstance(payload, dict)
                else None
            )
            raise ContextError(
                str(detail)[:1000]
                if isinstance(detail, str) and detail
                else f"The control plane rejected {operation} with HTTP {response.status_code}."
            )
        if not isinstance(payload, dict):
            raise ContextError(
                f"The control plane returned an invalid object while trying to {operation}."
            )
        # Round-trip through JSON to guarantee tools cannot return custom
        # objects that bypass the model transcript's size and serialization
        # boundaries.
        return json.loads(json.dumps(payload, default=str))
