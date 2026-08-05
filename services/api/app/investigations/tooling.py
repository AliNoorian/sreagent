from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..alerting import alertmanager
from ..config import settings
from ..connections.store import (
    get_default_connection,
    list_connections,
)
from ..datasources.base import (
    DatasourceError,
    QueryRequest,
    Tenancy,
)
from ..datasources.loki import LokiDatasource
from ..datasources.prometheus import PrometheusDatasource
from ..fleet.store import fleet_snapshot
from ..security.outbound import OutboundPolicyError, validate_outbound_target

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/ -]{0,127}$")
_WORD = re.compile(r"[A-Za-z0-9_.:/-]{3,}")
_MAX_TOOL_RESULT_BYTES = 1_500_000


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FleetArguments(_Arguments):
    server: str | None = Field(default=None, max_length=128)


class AlertArguments(_Arguments):
    service: str | None = Field(default=None, max_length=128)
    target: str | None = Field(default=None, max_length=128)


class RuntimeArguments(_Arguments):
    target: str = Field(min_length=1, max_length=128)
    minutes: int = Field(default=30, ge=5, le=24 * 60)


class ServiceArguments(_Arguments):
    service: str = Field(min_length=1, max_length=128)


class CompareArguments(ServiceArguments):
    signal: Literal["error_rate", "latency_p99", "throughput", "saturation"]
    minutes: int = Field(default=30, ge=5, le=24 * 60)


class LogArguments(_Arguments):
    service: str | None = Field(default=None, max_length=128)
    target: str | None = Field(default=None, max_length=128)
    contains: str = Field(default="", max_length=256)
    severity: Literal["warn", "error", "fatal"] = "error"
    minutes: int = Field(default=30, ge=5, le=24 * 60)

    @model_validator(mode="after")
    def has_scope(self):
        if not self.service and not self.target:
            raise ValueError("Choose a service or target before searching logs.")
        return self


class RunbookArguments(_Arguments):
    question: str = Field(min_length=3, max_length=500)
    service: str | None = Field(default=None, max_length=128)


def _safe_name(value: str, label: str) -> str:
    clean = value.strip()
    if not _NAME.fullmatch(clean):
        raise ValueError(f"{label} contains unsupported characters.")
    return clean


def _label(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


async def execute_tool(run, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute one bounded, read-only tool in the run's organisation.

    The model chooses a tool and validated arguments. It never supplies a
    datasource URL, credentials, tenant, SQL statement, or arbitrary PromQL.
    """
    org_id = str(run["org_id"])
    tenancy = Tenancy(run["tenant_label"], run["tenant_value"])
    handlers = {
        "get_fleet_status": lambda: _fleet(org_id, FleetArguments.model_validate(arguments)),
        "get_connection_health": lambda: _connections(org_id, _Arguments.model_validate(arguments)),
        "get_active_alerts": lambda: _alerts(
            org_id, tenancy, AlertArguments.model_validate(arguments)
        ),
        "get_runtime_health": lambda: _runtime(
            org_id, tenancy, RuntimeArguments.model_validate(arguments)
        ),
        "get_slo_status": lambda: _slo(
            org_id, tenancy, ServiceArguments.model_validate(arguments)
        ),
        "compare_window": lambda: _compare(
            org_id, tenancy, CompareArguments.model_validate(arguments)
        ),
        "search_logs": lambda: _logs(
            org_id, tenancy, LogArguments.model_validate(arguments)
        ),
        "search_runbooks": lambda: _runbooks(
            RunbookArguments.model_validate(arguments)
        ),
    }
    handler = handlers.get(name)
    if handler is None:
        return {"error": f"Unsupported investigation tool: {name}"}
    try:
        return _bounded_tool_result(await handler())
    except (ValueError, DatasourceError, OutboundPolicyError) as exc:
        return {"error": str(exc)}
    except alertmanager.AlertmanagerError as exc:
        return {"error": str(exc)}


async def _fleet(org_id: str, value: FleetArguments) -> dict[str, Any]:
    snapshot = await fleet_snapshot(org_id)
    wanted = value.server.lower() if value.server else None
    servers = []
    for server in snapshot.servers:
        if wanted and wanted not in {
            server.uid.lower(),
            (server.name or "").lower(),
            (server.hostname or "").lower(),
        }:
            continue
        servers.append(
            {
                "uid": server.uid,
                "name": server.name,
                "hostname": server.hostname,
                "environment": server.environment,
                "site": server.site,
                "status": server.status,
                "message": server.message,
                "last_heartbeat_at": server.last_heartbeat_at,
                "agents": [
                    {
                        "uid": agent.uid,
                        "name": agent.name,
                        "kind": agent.kind,
                        "status": agent.status,
                        "message": agent.message,
                        "last_seen_at": agent.last_seen_at,
                    }
                    for agent in server.agents[:50]
                ],
            }
        )
        if len(servers) >= 100:
            break
    return {
        "query": "PostgreSQL fleet snapshot scoped to the investigation organisation",
        "note": "Current heartbeat state; offline is derived from heartbeat age.",
        "rows": len(servers),
        "generated_at": snapshot.generated_at,
        "stale_after_seconds": snapshot.stale_after_seconds,
        "summary": snapshot.summary.model_dump(mode="json"),
        "servers": servers,
        "truncated": len(snapshot.servers) > len(servers) and not wanted,
    }


async def _connections(org_id: str, _value: _Arguments) -> dict[str, Any]:
    connections = await list_connections(org_id)
    values = [
        {
            "uid": item.uid,
            "kind": item.kind,
            "name": item.name,
            "enabled": item.enabled,
            "default": item.is_default,
            "status": item.health_status,
            "message": item.health_message,
            "last_checked_at": item.last_checked_at,
            "latency_ms": item.last_latency_ms,
        }
        for item in connections[:100]
    ]
    return {
        "query": "PostgreSQL managed datasource health scoped to the investigation organisation",
        "rows": len(values),
        "connections": values,
        "truncated": len(connections) > len(values),
    }


async def _alerts(
    org_id: str, tenancy: Tenancy, value: AlertArguments
) -> dict[str, Any]:
    connection = await get_default_connection(org_id, "alertmanager")
    if connection is None:
        return {"error": "No enabled Alertmanager connection is configured."}
    raw = await alertmanager.list_alerts(connection)
    if not isinstance(raw, list):
        return {"error": "Alertmanager returned an unexpected alerts response."}
    service = _safe_name(value.service, "service") if value.service else None
    target = _safe_name(value.target, "target") if value.target else None
    selected = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        labels = _string_map(item.get("labels"))
        if tenancy.enforced and labels.get(tenancy.label) != tenancy.value:
            continue
        if service and service not in {
            labels.get("service"),
            labels.get("service_name"),
            labels.get("job"),
        }:
            continue
        if target and target not in {
            labels.get("target"),
            labels.get("instance"),
            labels.get("server"),
        }:
            continue
        selected.append(
            {
                "status": item.get("status", {}).get("state")
                if isinstance(item.get("status"), dict)
                else item.get("status"),
                "starts_at": item.get("startsAt"),
                "ends_at": item.get("endsAt"),
                "labels": labels,
                "annotations": _string_map(item.get("annotations")),
                "fingerprint": str(item.get("fingerprint", ""))[:256],
            }
        )
        if len(selected) >= 50:
            break
    scope = []
    if service:
        scope.append(f"service={service}")
    if target:
        scope.append(f"target={target}")
    return {
        "query": "Alertmanager GET /api/v2/alerts"
        + (
            f" filtered locally by tenant {tenancy.label}={tenancy.value}"
            + (f", {', '.join(scope)}" if scope else "")
        ),
        "rows": len(selected),
        "alerts": selected,
        "truncated": len(selected) == 50,
    }


async def _runtime(
    org_id: str, tenancy: Tenancy, value: RuntimeArguments
) -> dict[str, Any]:
    target = _safe_name(value.target, "target")
    q = _label(target)
    expressions = {
        "exporters_up": f'min(up{{target={q}}})',
        "cpu_percent": (
            f'100 * (1 - avg(rate(node_cpu_seconds_total{{target={q},mode="idle"}}[5m])))'
        ),
        "memory_percent": (
            f"100 * (1 - node_memory_MemAvailable_bytes{{target={q}}} "
            f"/ node_memory_MemTotal_bytes{{target={q}}})"
        ),
        "disk_max_percent": (
            "100 * max(1 - "
            f'node_filesystem_avail_bytes{{target={q},fstype!~"tmpfs|overlay|squashfs|nsfs|tracefs"}} '
            "/ "
            f'node_filesystem_size_bytes{{target={q},fstype!~"tmpfs|overlay|squashfs|nsfs|tracefs"}})'
        ),
        "oom_events": (
            f"sum(increase(container_oom_events_total{{target={q}}}"
            f"[{value.minutes}m]))"
        ),
    }
    results = await _prometheus_many(
        org_id, tenancy, expressions, value.minutes, instant=True
    )
    return {
        "query": "; ".join(
            result.get("query", expressions[name])
            for name, result in results.items()
        ),
        "note": f"Current runtime health for target {target}.",
        "rows": len(results),
        "signals": results,
    }


async def _slo(
    org_id: str, tenancy: Tenancy, value: ServiceArguments
) -> dict[str, Any]:
    service = _safe_name(value.service, "service")
    q = _label(service)
    expression = (
        f'slo:burn_rate{{service={q}}} or '
        f'slo:budget_remaining{{service={q}}} or '
        f'slo:objective{{service={q}}}'
    )
    frame = await _prometheus(
        org_id,
        tenancy,
        expression,
        minutes=30,
        instant=True,
    )
    return {
        **_compact_frame(frame),
        "note": f"Recorded SLO state for {service}. Empty data means no generated SLO series exist.",
    }


async def _compare(
    org_id: str, tenancy: Tenancy, value: CompareArguments
) -> dict[str, Any]:
    service = _safe_name(value.service, "service")
    q = _label(service)
    expressions = {
        "error_rate": (
            "sum(rate(http_server_request_duration_seconds_count"
            f'{{service_name={q},http_response_status_code=~"5.."}}[5m])) '
            "/ clamp_min(sum(rate(http_server_request_duration_seconds_count"
            f"{{service_name={q}}}[5m])), 0.000000001)"
        ),
        "latency_p99": (
            "histogram_quantile(0.99, sum by (le) "
            "(rate(http_server_request_duration_seconds_bucket"
            f"{{service_name={q}}}[5m])))"
        ),
        "throughput": (
            "sum(rate(http_server_request_duration_seconds_count"
            f"{{service_name={q}}}[5m]))"
        ),
        "saturation": (
            f"max(process_cpu_usage{{service_name={q}}})"
        ),
    }
    expression = expressions[value.signal]
    now = datetime.now(timezone.utc)
    windows = {
        "current": now,
        "previous_day": now - timedelta(hours=24),
        "previous_week": now - timedelta(days=7),
    }
    frames = await asyncio.gather(
        *(
            _prometheus_at(
                org_id,
                tenancy,
                expression,
                minutes=value.minutes,
                instant=False,
                end=end,
            )
            for end in windows.values()
        )
    )
    compact = {
        name: {
            **_compact_frame(frame),
            "start": (end - timedelta(minutes=value.minutes)).isoformat(),
            "end": end.isoformat(),
        }
        for (name, end), frame in zip(windows.items(), frames)
    }
    return {
        "query": compact["current"]["query"],
        "rows": sum(frame["rows"] for frame in compact.values()),
        "windows": compact,
        "note": (
            f"{value.signal} for {service}: the current {value.minutes}-minute "
            "window compared with the same window 24 hours and 7 days earlier."
        ),
    }


async def _logs(
    org_id: str, tenancy: Tenancy, value: LogArguments
) -> dict[str, Any]:
    matchers = []
    if value.service:
        matchers.append(f"service_name={_label(_safe_name(value.service, 'service'))}")
    if value.target:
        matchers.append(f"target={_label(_safe_name(value.target, 'target'))}")
    expression = "{" + ",".join(matchers) + "}"
    if value.contains.strip():
        expression += f" |= {_label(value.contains.strip())}"
    else:
        pattern = {
            "warn": r"(?i)(warn|error|exception|fatal|panic)",
            "error": r"(?i)(error|exception|fatal|panic)",
            "fatal": r"(?i)(fatal|panic)",
        }[value.severity]
        expression += f" |~ {_label(pattern)}"

    connection = await _connection(org_id, "loki")
    datasource = LokiDatasource(
        connection["uid"],
        connection["name"],
        connection["url"],
        connection["settings"],
        connection["secret_values"],
    )
    now = datetime.now(timezone.utc)
    request = QueryRequest(
        ref_id="copilot",
        expr=expression,
        start=now - timedelta(minutes=value.minutes),
        end=now,
        limit=200,
    )
    try:
        frame = await datasource.patterns(expression, request, tenancy)
    finally:
        await datasource.aclose()
    return {
        **_compact_frame(frame),
        "note": f"Clustered Loki patterns over the last {value.minutes} minutes.",
    }


async def _runbooks(value: RunbookArguments) -> dict[str, Any]:
    root = Path(settings.runbooks_dir).resolve()
    if not root.is_dir():
        return {"error": "The runbook directory is not mounted in the API service."}
    service = _safe_name(value.service, "service") if value.service else None
    terms = set(
        list(
            dict.fromkeys(
                word.lower() for word in _WORD.findall(value.question)
            )
        )[:20]
    )
    if service:
        terms.add(service.lower())
    matches = []
    for index, candidate in enumerate(root.rglob("*.md")):
        if index >= 500:
            break
        try:
            path = candidate.resolve(strict=True)
            if root not in path.parents:
                continue
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if len(text) > 1_000_000:
            continue
        lower = text.lower()
        score = sum(min(lower.count(term), 8) for term in terms)
        if service and service.lower() in path.stem.lower():
            score += 12
        if score <= 0:
            continue
        positions = [lower.find(term) for term in terms if lower.find(term) >= 0]
        start = max(0, (min(positions) if positions else 0) - 220)
        excerpt = text[start : start + 1400].strip()
        matches.append(
            {
                "source": str(path.relative_to(root)),
                "score": score,
                "excerpt": excerpt,
            }
        )
    matches.sort(key=lambda item: (-item["score"], item["source"]))
    return {
        "query": "Bounded lexical search over the mounted Markdown runbooks",
        "rows": min(len(matches), 6),
        "matches": matches[:6],
    }


async def _connection(org_id: str, kind: str) -> dict[str, Any]:
    connection = await get_default_connection(org_id, kind)
    if connection is None:
        raise ValueError(f"No enabled {kind.title()} connection is configured.")
    await validate_outbound_target(
        connection["url"],
        list(connection["settings"].get("allowed_cidrs") or []),
    )
    return connection


async def _prometheus(
    org_id: str,
    tenancy: Tenancy,
    expression: str,
    *,
    minutes: int,
    instant: bool,
):
    return await _prometheus_at(
        org_id,
        tenancy,
        expression,
        minutes=minutes,
        instant=instant,
        end=datetime.now(timezone.utc),
    )


async def _prometheus_at(
    org_id: str,
    tenancy: Tenancy,
    expression: str,
    *,
    minutes: int,
    instant: bool,
    end: datetime,
):
    connection = await _connection(org_id, "prometheus")
    datasource = PrometheusDatasource(
        connection["uid"],
        connection["name"],
        connection["url"],
        connection["settings"],
        connection["secret_values"],
    )
    request = QueryRequest(
        ref_id="copilot",
        expr=expression,
        start=end - timedelta(minutes=minutes),
        end=end,
        limit=200,
        instant=instant,
    )
    try:
        return await datasource.query_range(request, tenancy)
    finally:
        await datasource.aclose()


async def _prometheus_many(
    org_id: str,
    tenancy: Tenancy,
    expressions: dict[str, str],
    minutes: int,
    *,
    instant: bool,
) -> dict[str, Any]:
    async def run(name: str, expression: str):
        try:
            frame = await _prometheus(
                org_id,
                tenancy,
                expression,
                minutes=minutes,
                instant=instant,
            )
            return name, _compact_frame(frame)
        except (ValueError, DatasourceError, OutboundPolicyError) as exc:
            return name, {"error": str(exc), "query": expression}

    pairs = await asyncio.gather(
        *(run(name, expression) for name, expression in expressions.items())
    )
    return dict(pairs)


def _compact_frame(frame) -> dict[str, Any]:
    query = str(frame.meta.get("executed_query", ""))[:50_000]
    if not frame.fields:
        return {"query": query, "rows": 0, "series": []}
    if frame.meta.get("view") == "patterns":
        columns = {field.name: field.values for field in frame.fields}
        counts = columns.get("count", [])
        patterns = columns.get("pattern", [])
        rows = [
            {"count": counts[index], "pattern": str(patterns[index])[:2000]}
            for index in range(min(len(counts), len(patterns), 50))
        ]
        return {"query": query, "rows": len(rows), "patterns": rows}

    series = []
    for field in frame.fields:
        if field.type != "number":
            continue
        numeric = [number for number in field.values if isinstance(number, (int, float))]
        series.append(
            {
                "name": field.name,
                "labels": dict(list(field.labels.items())[:30]),
                "latest": numeric[-1] if numeric else None,
                "min": min(numeric) if numeric else None,
                "max": max(numeric) if numeric else None,
                "samples": field.values[-40:],
            }
        )
        if len(series) >= 50:
            break
    return {
        "query": query,
        "rows": frame.rows,
        "series": series,
        "warnings": list(frame.meta.get("warnings") or [])[:20],
    }


def _bounded_tool_result(value: dict[str, Any]) -> dict[str, Any]:
    encoded = json.dumps(
        value,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode()
    if len(encoded) <= _MAX_TOOL_RESULT_BYTES:
        return value
    result = {
        "error": (
            "The investigation tool result exceeded its 1.5 MiB safety limit. "
            "Retry with a specific service, server, target, or shorter time range."
        ),
        "truncated": True,
    }
    for key in ("query", "note", "rows", "summary"):
        if key in value:
            result[key] = value[key]
    return result


def _string_map(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {
        str(key)[:128]: str(item)[:300]
        for key, item in list(value.items())[:20]
    }
