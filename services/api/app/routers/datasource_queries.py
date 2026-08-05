from __future__ import annotations

import hashlib
from dataclasses import asdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth.rbac import Principal, audit, require
from ..connections.store import get_connection_by_uid
from ..datasources.base import (
    DatasourceError,
    QueryRequest as RuntimeQuery,
    Tenancy,
)
from ..datasources.loki import LokiDatasource
from ..datasources.prometheus import PrometheusDatasource
from ..security.outbound import OutboundPolicyError, validate_outbound_target

router = APIRouter()


class QueryInput(BaseModel):
    expr: str = Field(min_length=1, max_length=50_000)
    start: datetime
    end: datetime
    step_s: int | None = Field(default=None, ge=1, le=86_400)
    limit: int = Field(default=1000, ge=1, le=5000)
    legend: str | None = Field(default=None, max_length=500)
    instant: bool = False
    view: Literal["auto", "patterns"] = "auto"


def _datasource(connection: dict):
    args = (
        connection["uid"],
        connection["name"],
        connection["url"],
        connection["settings"],
        connection["secret_values"],
    )
    if connection["kind"] == "prometheus":
        return PrometheusDatasource(*args)
    if connection["kind"] == "loki":
        return LokiDatasource(*args)
    raise HTTPException(
        422,
        "Managed query execution currently supports Prometheus-compatible and "
        "Loki-compatible connections. Tempo, Alertmanager, Grafana and "
        "ClickHouse use their dedicated APIs.",
    )


@router.post("/datasources/{uid}/query")
async def query(
    uid: str,
    value: QueryInput,
    principal: Principal = Depends(require("datasources:*", "query")),
):
    if value.end <= value.start:
        raise HTTPException(422, "Query end must be after its start.")
    connection = await get_connection_by_uid(principal.org_id, uid)
    if connection is None or not connection["enabled"]:
        raise HTTPException(404, "Enabled datasource not found.")
    try:
        await validate_outbound_target(
            connection["url"],
            list(connection["settings"].get("allowed_cidrs") or []),
        )
    except OutboundPolicyError as exc:
        raise HTTPException(422, str(exc)) from exc

    datasource = _datasource(connection)
    request = RuntimeQuery(
        ref_id="A",
        expr=value.expr,
        start=value.start,
        end=value.end,
        step_s=value.step_s,
        limit=value.limit,
        legend=value.legend,
        instant=value.instant,
    )
    tenancy = Tenancy(label=principal.tenant[0], value=principal.tenant[1])
    try:
        if value.view == "patterns" and isinstance(datasource, LokiDatasource):
            frame = await datasource.patterns(value.expr, request, tenancy)
        else:
            frame = await datasource.query_range(request, tenancy)
    except DatasourceError as exc:
        raise HTTPException(
            503 if exc.retryable else 422,
            str(exc),
        ) from exc
    finally:
        await datasource.aclose()

    await audit(
        principal,
        f"datasources:uid:{uid}",
        "allow",
        action="query.run",
        detail={
            "query_sha256": hashlib.sha256(value.expr.encode()).hexdigest(),
            "rows": frame.rows,
            "kind": connection["kind"],
        },
    )
    return asdict(frame)
