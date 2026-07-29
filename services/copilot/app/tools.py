"""Tools available to the copilot.

Design rules, learned the hard way:

  * Read-only by default. Anything that mutates production is a *proposal*
    the model writes and a human clicks. `COPILOT_READ_ONLY=false` is not a
    supported production setting; it exists for lab work.
  * Narrow, opinionated tools beat one generic `run_sql`. A model given raw
    SQL will write a table scan across 15 days and time out. A model given
    `compare_window` will answer the question you actually had.
  * Every tool returns its own query string. The UI renders it next to the
    answer, so a reviewer can re-run it and disagree.
  * Every tool truncates. `COPILOT_MAX_ROWS_PER_TOOL` is enforced here, not
    suggested in the prompt.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable, Awaitable

MAX_ROWS = int(os.environ.get("COPILOT_MAX_ROWS_PER_TOOL", 200))
READ_ONLY = os.environ.get("COPILOT_READ_ONLY", "true").lower() == "true"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Awaitable[dict]]
    mutating: bool = False

    def schema(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, parameters: dict, mutating: bool = False):
    def wrap(fn):
        REGISTRY[name] = Tool(name, description, parameters, fn, mutating)
        return fn
    return wrap


def _obj(**props) -> dict:
    required = [k for k, v in props.items() if v.pop("_required", False)]
    return {"type": "object", "properties": props, "required": required}


def _str(desc: str, required: bool = False, enum: list[str] | None = None) -> dict:
    d: dict[str, Any] = {"type": "string", "description": desc, "_required": required}
    if enum:
        d["enum"] = enum
    return d


def _int(desc: str, default: int) -> dict:
    return {"type": "integer", "description": desc, "default": default, "_required": False}


# ---------------------------------------------------------------------------
# Fleet, alerting, and managed connections
# ---------------------------------------------------------------------------

@tool(
    "get_fleet_status",
    "Current heartbeat status for every registered server and agent. Start here "
    "for fleet-wide questions or when a server, collector, exporter, or agent "
    "may be offline.",
    _obj(server=_str("Optional server UID, hostname, or exact display name")),
)
async def get_fleet_status(ctx, server: str | None = None) -> dict:
    return await ctx.invoke(
        "get_fleet_status",
        {"server": server} if server else {},
    )


@tool(
    "get_connection_health",
    "Health and last probe result for configured Prometheus, Loki, Tempo, "
    "Alertmanager, ClickHouse, and Grafana connections. Use this when evidence "
    "is missing or a telemetry backend may be unreachable.",
    _obj(),
)
async def get_connection_health(ctx) -> dict:
    return await ctx.invoke("get_connection_health", {})


@tool(
    "get_active_alerts",
    "Current live Alertmanager alerts, optionally restricted to one service or "
    "runtime target. Use this before assuming an observed symptom is isolated.",
    _obj(
        service=_str("Optional service name"),
        target=_str("Optional registered runtime target"),
    ),
)
async def get_active_alerts(
    ctx, service: str | None = None, target: str | None = None
) -> dict:
    arguments = {}
    if service:
        arguments["service"] = service
    if target:
        arguments["target"] = target
    return await ctx.invoke("get_active_alerts", arguments)


@tool(
    "get_runtime_health",
    "Current exporter availability, CPU, memory, maximum filesystem usage, and "
    "recent container OOM events for one registered target.",
    _obj(
        target=_str("Target UID returned by get_fleet_status", required=True),
        minutes=_int("Lookback for recent events", 30),
    ),
)
async def get_runtime_health(ctx, target: str, minutes: int = 30) -> dict:
    return await ctx.invoke(
        "get_runtime_health", {"target": target, "minutes": minutes}
    )


# ---------------------------------------------------------------------------
# Service telemetry
# ---------------------------------------------------------------------------

@tool(
    "get_slo_status",
    "Current error budget, burn rates and firing rules for a service. Start "
    "here for any 'is X healthy' question — it is one row, not a time series.",
    _obj(service=_str("Service name from the catalog", required=True),
         env=_str("Environment", enum=["prod", "staging"])),
)
async def get_slo_status(ctx, service: str, env: str = "prod") -> dict:
    # The generated SLO recording rules already carry environment/tenant
    # scoping. `env` remains accepted for prompt compatibility but is never
    # interpolated into a query by the model.
    return await ctx.invoke("get_slo_status", {"service": service})


@tool(
    "compare_window",
    "Compare a metric between the incident window and the same window 24h and "
    "7d earlier, broken down by an attribute. This is the single most useful "
    "tool for 'what is different right now' — prefer it over raw time series.",
    _obj(service=_str("Service name", required=True),
         signal=_str("Signal", required=True, enum=["error_rate", "latency_p99", "throughput", "saturation"]),
         minutes=_int("Length of the window in minutes", 30)),
)
async def compare_window(
    ctx, service: str, signal: str, minutes: int = 30
) -> dict:
    return await ctx.invoke(
        "compare_window",
        {"service": service, "signal": signal, "minutes": minutes},
    )


@tool(
    "list_changes",
    "Deploys, rollbacks, feature-flag flips, config pushes and scaling events "
    "for a service and its dependencies in a time range. Check this before "
    "forming any hypothesis — most incidents are caused by a change.",
    _obj(service=_str("Service name", required=True),
         include_dependencies={"type": "boolean", "default": True, "_required": False},
         hours=_int("Lookback in hours", 6)),
)
async def list_changes(ctx, service: str, include_dependencies: bool = True, hours: int = 6) -> dict:
    scope = await ctx.dependency_scope(service) if include_dependencies else [service]
    services = ", ".join(f"'{s}'" for s in scope)
    sql = f"""
        SELECT ts, service, kind, version, actor, summary, url
        FROM sreagent.changes
        WHERE service IN ({services}) AND ts > now() - INTERVAL {hours} HOUR
        ORDER BY ts DESC LIMIT {MAX_ROWS}
    """
    return await ctx.query(sql, note=f"changes for {service} + dependencies, last {hours}h")


@tool(
    "search_logs",
    "Search error and warning logs, clustered into patterns so you see 12 "
    "distinct failures rather than 40,000 lines of the same one.",
    _obj(service=_str("Service name"),
         target=_str("Runtime target UID"),
         contains=_str("Substring or token to match in the log body"),
         severity=_str("Minimum severity", enum=["warn", "error", "fatal"]),
         minutes=_int("Lookback in minutes", 30)),
)
async def search_logs(
    ctx,
    service: str | None = None,
    target: str | None = None,
    contains: str = "",
    severity: str = "error",
    minutes: int = 30,
) -> dict:
    arguments = {
        "contains": contains,
        "severity": severity,
        "minutes": minutes,
    }
    if service:
        arguments["service"] = service
    if target:
        arguments["target"] = target
    return await ctx.invoke("search_logs", arguments)


@tool(
    "get_trace",
    "Full span tree for one trace id, with the critical path marked. Use this "
    "to turn a statistical claim into a concrete example a human can read.",
    _obj(trace_id=_str("Trace id, usually taken from search_logs output", required=True)),
)
async def get_trace(ctx, trace_id: str) -> dict:
    sql = f"""
        SELECT ts, service, name, span_id, parent_span_id, duration_ms, status, http_status, attrs
        FROM sreagent.spans WHERE trace_id = '{trace_id}' ORDER BY ts LIMIT 500
    """
    return await ctx.query(sql, note=f"span tree for {trace_id}")


@tool(
    "get_dependency_health",
    "Error rate and latency for every downstream a service calls. Answers "
    "'is this us or is it something we depend on' in one call.",
    _obj(service=_str("Service name", required=True), minutes=_int("Lookback in minutes", 30)),
)
async def get_dependency_health(ctx, service: str, minutes: int = 30) -> dict:
    sql = f"""
        SELECT server AS dependency,
               countMerge(calls) AS calls,
               sumMerge(errors) / countMerge(calls) AS error_rate,
               quantilesMerge(0.5, 0.99)(latency) AS latency_p50_p99
        FROM sreagent.service_edges
        WHERE client = '{service}' AND ts > now() - INTERVAL {minutes} MINUTE
        GROUP BY server ORDER BY error_rate DESC LIMIT {MAX_ROWS}
    """
    return await ctx.query(sql, note=f"downstream health for {service}")


# ---------------------------------------------------------------------------
# Institutional memory
# ---------------------------------------------------------------------------

@tool(
    "search_runbooks",
    "Ranked lexical search over mounted Markdown runbooks. Cite the "
    "source ref in your answer; an uncited procedure is a guess.",
    _obj(question=_str("What you need to know", required=True),
         service=_str("Restrict to one service if you know it")),
)
async def search_runbooks(ctx, question: str, service: str | None = None) -> dict:
    arguments = {"question": question}
    if service:
        arguments["service"] = service
    return await ctx.invoke("search_runbooks", arguments)


@tool(
    "find_similar_incidents",
    "Past incidents with a similar signature, with their root cause and what "
    "actually fixed them. Check this before proposing anything novel.",
    _obj(symptom=_str("One-line description of the current symptom", required=True),
         service=_str("Service name")),
)
async def find_similar_incidents(ctx, symptom: str, service: str | None = None) -> dict:
    return await ctx.rag.search(symptom, service=service, kinds=["postmortem"], k=4)


# ---------------------------------------------------------------------------
# Write path — proposals only
# ---------------------------------------------------------------------------

@tool(
    "propose_action",
    "Record a remediation the on-call engineer should consider. This does not "
    "execute anything. State the command, the expected effect, the blast "
    "radius, and how to verify it worked.",
    _obj(title=_str("Short imperative title, e.g. 'Roll back checkout to v482'", required=True),
         command=_str("Exact command or console steps", required=True),
         rationale=_str("Why this follows from the evidence", required=True),
         blast_radius=_str("What else this touches", required=True),
         verification=_str("The query or check that confirms it worked", required=True)),
    mutating=False,
)
async def propose_action(ctx, **kwargs) -> dict:
    await ctx.timeline("hypothesis" if not ctx.incident_id else "action", kwargs["title"], evidence=kwargs)
    return {"recorded": True, "awaiting": "human approval", **kwargs}


@tool(
    "post_timeline_note",
    "Append a finding to the incident timeline so the postmortem writes "
    "itself and the next responder does not repeat your work.",
    _obj(body=_str("The finding, in one or two sentences", required=True),
         evidence_ref=_str("Tool call id or query this came from")),
    mutating=True,
)
async def post_timeline_note(ctx, body: str, evidence_ref: str | None = None) -> dict:
    if READ_ONLY and not ctx.incident_id:
        return {"skipped": "read-only mode and no active incident"}
    await ctx.timeline("evidence", body, evidence={"ref": evidence_ref})
    return {"appended": True}


def schemas(
    include_mutating: bool = True,
    allowed: set[str] | None = None,
) -> list[dict]:
    return [
        t.schema() for t in REGISTRY.values()
        if (include_mutating or not t.mutating)
        and (allowed is None or t.name in allowed)
    ]
