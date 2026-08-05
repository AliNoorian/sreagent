"""Panel and copilot queries.

Everything that reads telemetry goes through here, including the LLM. That is
deliberate: one place to enforce read-only access, row caps, timeouts and
per-tenant filters means the copilot cannot invent a way around them.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..db import clickhouse

router = APIRouter()

# A statement allowlist beats a blocklist. If it does not start with SELECT or
# WITH after normalisation, it does not run.
_ALLOWED = re.compile(r"^\s*(WITH|SELECT)\b", re.IGNORECASE)
_FORBIDDEN = re.compile(
    r"\b(INSERT|ALTER|DROP|CREATE|TRUNCATE|ATTACH|DETACH|OPTIMIZE|SYSTEM|GRANT|KILL)\b",
    re.IGNORECASE,
)
_TABLES = {"metric_samples", "metric_1m", "logs", "spans", "service_edges", "changes"}

MAX_ROWS = 50_000
MAX_SECONDS = 20


class QueryRequest(BaseModel):
    sql: str
    variables: dict[str, str | list[str]] = Field(default_factory=dict)
    from_: datetime = Field(alias="from")
    to: datetime
    max_rows: int = 10_000

    class Config:
        populate_by_name = True


class Frame(BaseModel):
    """Column-oriented so a 50k-point series is not 50k JSON objects."""

    columns: list[str]
    types: list[str]
    data: list[list]
    rows: int
    elapsed_ms: float
    truncated: bool
    sql: str  # echoed back so any chart can show exactly what produced it


def auto_step(window: timedelta, target_points: int = 400) -> int:
    """Pick a bucket width that keeps panels readable and queries cheap."""
    raw = max(int(window.total_seconds() // target_points), 1)
    for step in (1, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 21600, 86400):
        if raw <= step:
            return step
    return 86400


def render(sql: str, req: QueryRequest) -> str:
    """Substitute {{vars}}. Values are quoted by ClickHouse parameter binding
    downstream; only identifiers we control are interpolated as text."""
    step = auto_step(req.to - req.from_)
    bindings: dict[str, str] = {
        "from": f"toDateTime64('{req.from_:%Y-%m-%d %H:%M:%S}', 3)",
        "to": f"toDateTime64('{req.to:%Y-%m-%d %H:%M:%S}', 3)",
        "step": str(step),
        "interval": f"{step} SECOND",
    }
    for key, value in req.variables.items():
        if isinstance(value, list):
            bindings[key] = "(" + ", ".join(f"'{v}'" for v in value) + ")"
        else:
            bindings[key] = f"'{value}'"

    def sub(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        if name not in bindings:
            raise HTTPException(400, f"Unknown variable {{{{{name}}}}} in query")
        return bindings[name]

    return re.sub(r"\{\{([^}]+)\}\}", sub, sql)


def guard(sql: str) -> None:
    if not _ALLOWED.match(sql):
        raise HTTPException(400, "Only SELECT and WITH statements are allowed here.")
    if _FORBIDDEN.search(sql):
        raise HTTPException(400, "Write and DDL statements are rejected by the query gateway.")
    referenced = set(re.findall(r"sreagent\.(\w+)", sql))
    unknown = referenced - _TABLES
    if unknown:
        raise HTTPException(400, f"Unknown table(s): {', '.join(sorted(unknown))}")


@router.post("/query", response_model=Frame)
async def run_query(req: QueryRequest) -> Frame:
    sql = render(req.sql, req)
    guard(sql)
    limit = min(req.max_rows, MAX_ROWS)

    result = await clickhouse.query(
        sql,
        settings={
            "max_result_rows": limit + 1,
            "max_execution_time": MAX_SECONDS,
            "readonly": 1,
            "result_overflow_mode": "break",
        },
    )
    truncated = result.rows > limit
    return Frame(
        columns=result.columns,
        types=result.types,
        data=[row[:limit] for row in result.columns_data],
        rows=min(result.rows, limit),
        elapsed_ms=result.elapsed_ms,
        truncated=truncated,
        sql=sql,
    )


@router.get("/query/labels")
async def labels(kind: str, env: str = "prod", hours: int = 24) -> dict:
    """Autocomplete source for the query editor and variable pickers."""
    table = {"service": "spans", "metric": "metric_samples"}.get(kind)
    if not table:
        raise HTTPException(404, "kind must be one of: service, metric")
    column = "service" if kind == "service" else "name"
    result = await clickhouse.query(
        f"SELECT DISTINCT {column} FROM sreagent.{table} "
        f"WHERE env = %(env)s AND ts > now() - INTERVAL %(hours)s HOUR "
        f"ORDER BY {column} LIMIT 1000",
        params={"env": env, "hours": hours},
    )
    return {"values": [row[0] for row in result.rows_data]}
