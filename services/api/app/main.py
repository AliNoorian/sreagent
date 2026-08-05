"""SREAgent control-plane API.

Two rules hold this service together:
  1. The browser never talks to ClickHouse directly. Every panel query goes
     through /v1/query, which enforces tenancy, row limits and a statement
     allowlist, and returns a stable column-oriented frame.
  2. Nothing here is stateful. Scale it horizontally behind any load balancer.
"""

from __future__ import annotations

import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import settings
from .db import clickhouse, postgres
from .routers import catalog, dashboards, incidents, query, slo

app = FastAPI(
    title="SREAgent API",
    version="0.1.0",
    docs_url="/docs",
    description="Control plane for dashboards, SLOs, alerts and incidents.",
)

app.include_router(query.router, prefix="/v1", tags=["query"])
app.include_router(dashboards.router, prefix="/v1", tags=["dashboards"])
app.include_router(slo.router, prefix="/v1", tags=["slo"])
app.include_router(incidents.router, prefix="/v1", tags=["incidents"])
app.include_router(catalog.router, prefix="/v1", tags=["catalog"])


@app.middleware("http")
async def observe(request: Request, call_next):
    """SREAgent emits its own OTLP. A monitoring system you cannot monitor is
    a single point of failure you have chosen not to look at."""
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - started) * 1000
    response.headers["Server-Timing"] = f"app;dur={duration_ms:.1f}"
    return response


@app.get("/healthz", include_in_schema=False)
async def healthz():
    return {"ok": True, "env": settings.env, "version": app.version}


@app.get("/readyz", include_in_schema=False)
async def readyz():
    checks = {
        "clickhouse": await clickhouse.ping(),
        "postgres": await postgres.ping(),
    }
    code = 200 if all(checks.values()) else 503
    return JSONResponse({"checks": checks}, status_code=code)
