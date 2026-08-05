"""SREAgent control-plane API."""

from __future__ import annotations

import hmac
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .auth.oidc import router as oidc_router
from .auth.rbac import CSRF_COOKIE, SESSION_COOKIE
from .config import settings
from .connections.store import seed_connections_from_env
from .model_provider.store import seed_provider_from_env
from .db import clickhouse, postgres
from .migrations import apply_migrations
from .routers import (
    alerting,
    auth,
    connections,
    datasource_queries,
    fleet,
    investigations,
    model_provider,
    query,
    setup,
    users,
)
from .routers.auth import bootstrap_admin
from .security.crypto import SecretConfigurationError


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await postgres.connect()
    await apply_migrations()
    await bootstrap_admin()
    await seed_connections_from_env()
    await seed_provider_from_env()
    yield
    await clickhouse.close()
    await postgres.close()


app = FastAPI(
    title="SREAgent API",
    version="0.3.0",
    docs_url="/docs",
    description=(
        "Control plane for telemetry connections, SLOs, alerts, fleet health "
        "and incidents."
    ),
    lifespan=lifespan,
)

app.include_router(auth.router, prefix="/v1", tags=["auth"])
app.include_router(oidc_router, prefix="/v1", tags=["auth"])
app.include_router(connections.router, prefix="/v1", tags=["connections"])
app.include_router(model_provider.router, prefix="/v1", tags=["model"])
app.include_router(setup.router, prefix="/v1", tags=["setup"])
app.include_router(users.router, prefix="/v1", tags=["users"])
app.include_router(fleet.router, prefix="/v1", tags=["fleet"])
app.include_router(investigations.router, prefix="/v1", tags=["copilot"])
app.include_router(alerting.router, prefix="/v1", tags=["alerting"])
app.include_router(datasource_queries.router, prefix="/v1", tags=["query"])
app.include_router(query.router, prefix="/v1", tags=["query"])


@app.exception_handler(SecretConfigurationError)
async def secret_configuration_error(_request: Request, exc: SecretConfigurationError):
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.middleware("http")
async def security_and_observability(request: Request, call_next):
    started = time.perf_counter()
    # Cookie-authenticated mutations use a double-submit CSRF token. Bearer
    # clients and the Alertmanager webhook are not browser-cookie flows.
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.cookies.get(SESSION_COOKIE)
        and not request.headers.get("Authorization")
        and request.url.path != "/v1/auth/login"
    ):
        cookie = request.cookies.get(CSRF_COOKIE, "")
        header = request.headers.get("X-CSRF-Token", "")
        if not cookie or not header or not hmac.compare_digest(cookie, header):
            return JSONResponse({"detail": "CSRF token is missing or invalid."}, status_code=403)

    response = await call_next(request)
    duration_ms = (time.perf_counter() - started) * 1000
    response.headers["Server-Timing"] = f"app;dur={duration_ms:.1f}"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/healthz", include_in_schema=False)
async def healthz():
    return {"ok": True, "env": settings.env, "version": app.version}


@app.get("/readyz", include_in_schema=False)
async def readyz():
    # ClickHouse is optional and managed connections may be intentionally
    # offline. Postgres is the only hard dependency for the control plane.
    ready = await postgres.ping()
    return JSONResponse(
        {"checks": {"postgres": ready}},
        status_code=200 if ready else 503,
    )
