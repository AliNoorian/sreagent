"""Panel and copilot queries.

Everything that reads telemetry goes through here, including the LLM. That is
deliberate: one place to enforce read-only access, row caps, timeouts and
per-tenant filters means the copilot cannot invent a way around them.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from ..auth.rbac import Principal, audit, require
from ..config import settings
from ..db import clickhouse

router = APIRouter()

# CTE parsing requires a real ClickHouse AST, so the guarded legacy endpoint
# accepts one SELECT only and is disabled by default.
_ALLOWED = re.compile(r"^\s*SELECT\b", re.IGNORECASE)
_FORBIDDEN = re.compile(
    r"\b(INSERT|ALTER|DROP|CREATE|TRUNCATE|ATTACH|DETACH|OPTIMIZE|SYSTEM|GRANT|KILL)\b",
    re.IGNORECASE,
)
_TABLES = {"metric_samples", "metric_1m", "logs", "spans", "service_edges", "changes"}
_VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_TABLE_REFERENCE = re.compile(
    r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_.]*)", re.IGNORECASE
)

MAX_ROWS = 50_000
MAX_SECONDS = 20


class QueryRequest(BaseModel):
    sql: str
    variables: dict[str, str | list[str]] = Field(default_factory=dict)
    from_: datetime = Field(alias="from")
    to: datetime
    max_rows: int = Field(default=10_000, ge=1, le=MAX_ROWS)

    class Config:
        populate_by_name = True

    @model_validator(mode="after")
    def validate_window(self) -> "QueryRequest":
        if self.to <= self.from_:
            raise ValueError("'to' must be later than 'from'")
        return self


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


def render(sql: str, req: QueryRequest) -> tuple[str, dict]:
    """Render typed placeholders and return their separately bound values."""
    step = auto_step(req.to - req.from_)
    placeholders: dict[str, str] = {
        "from": "{sreagent_from:DateTime64(3)}",
        "to": "{sreagent_to:DateTime64(3)}",
        "step": str(step),
        "interval": f"{step} SECOND",
    }
    parameters: dict = {
        "sreagent_from": req.from_,
        "sreagent_to": req.to,
    }
    for key, value in req.variables.items():
        if not _VARIABLE.fullmatch(key):
            raise HTTPException(400, f"Invalid variable name: {key!r}")
        parameter = f"sreagent_var_{key}"
        if isinstance(value, list):
            placeholders[key] = f"{{{parameter}:Array(String)}}"
        else:
            placeholders[key] = f"{{{parameter}:String}}"
        parameters[parameter] = value

    def sub(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        if name not in placeholders:
            raise HTTPException(400, f"Unknown variable {{{{{name}}}}} in query")
        return placeholders[name]

    return re.sub(r"\{\{([^}]+)\}\}", sub, sql), parameters


def guard(sql: str) -> None:
    if not _ALLOWED.match(sql):
        raise HTTPException(400, "Only a single SELECT statement is allowed here.")
    if ";" in sql or "`" in sql:
        raise HTTPException(400, "Semicolons and quoted identifiers are not allowed.")
    if _FORBIDDEN.search(sql):
        raise HTTPException(400, "Write and DDL statements are rejected by the query gateway.")
    referenced = {match.lower() for match in _TABLE_REFERENCE.findall(sql)}
    allowed = {f"sreagent.{table}" for table in _TABLES}
    unknown = referenced - allowed
    if unknown:
        raise HTTPException(400, f"Unknown table(s): {', '.join(sorted(unknown))}")
    if not referenced:
        raise HTTPException(400, "A query must read one allowlisted SREAgent table.")


@router.post("/query", response_model=Frame)
async def run_query(
    req: QueryRequest,
    principal: Principal = Depends(require("datasources:*", "query")),
) -> Frame:
    if not settings.enable_raw_clickhouse_query:
        raise HTTPException(
            404,
            "The legacy raw ClickHouse query endpoint is disabled. "
            "Use /v1/datasources/{uid}/query or explicitly enable the guarded endpoint.",
        )
    if principal.org_slug != settings.raw_clickhouse_org:
        raise HTTPException(403, "The raw ClickHouse endpoint is not enabled for this organisation.")
    sql, parameters = render(req.sql, req)
    guard(sql)
    limit = min(req.max_rows, MAX_ROWS)

    result = await clickhouse.query(
        sql,
        params=parameters,
        settings={
            "max_result_rows": limit + 1,
            "max_execution_time": MAX_SECONDS,
            "readonly": 1,
            "result_overflow_mode": "break",
        },
    )
    truncated = result.rows > limit
    frame = Frame(
        columns=result.columns,
        types=result.types,
        data=[row[:limit] for row in result.columns_data],
        rows=min(result.rows, limit),
        elapsed_ms=result.elapsed_ms,
        truncated=truncated,
        sql=sql,
    )
    await audit(
        principal,
        "datasources:clickhouse",
        "allow",
        action="query.run",
        detail={"rows": frame.rows, "elapsed_ms": frame.elapsed_ms},
    )
    return frame


@router.get("/query/labels")
async def labels(
    kind: str,
    env: str = Query(default="prod", min_length=1, max_length=128),
    hours: int = Query(default=24, ge=1, le=24 * 31),
    principal: Principal = Depends(require("datasources:*", "query")),
) -> dict:
    """Autocomplete source for the query editor and variable pickers."""
    if not settings.enable_raw_clickhouse_query:
        raise HTTPException(404, "The legacy raw ClickHouse query endpoint is disabled.")
    if principal.org_slug != settings.raw_clickhouse_org:
        raise HTTPException(403, "The raw ClickHouse endpoint is not enabled for this organisation.")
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
