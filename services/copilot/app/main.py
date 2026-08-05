"""HTTP lifecycle and operational endpoints for the SREAgent copilot."""

from __future__ import annotations

import hmac
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from .llm import LLM, ProviderError, build_llm
from .settings import ConfigurationError

log = logging.getLogger("copilot.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.llm = None
    app.state.configuration_error = None
    try:
        app.state.llm = build_llm()
    except (ConfigurationError, ValueError) as exc:
        app.state.configuration_error = str(exc)
        log.error("LLM configuration is invalid: %s", exc)
    yield
    if app.state.llm is not None:
        await app.state.llm.aclose()


app = FastAPI(
    title="SREAgent Copilot",
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)


@app.get("/healthz", include_in_schema=False)
async def healthz():
    return {"ok": True, "service": "copilot"}


@app.get("/readyz", include_in_schema=False)
async def readyz():
    if app.state.llm is None:
        return JSONResponse(
            {
                "ready": False,
                "reason": app.state.configuration_error or "LLM is not initialized",
            },
            status_code=503,
        )
    return {"ready": True, "llm": app.state.llm.settings.redacted()}


@app.get("/v1/llm/status")
async def llm_status():
    """Expose redacted provider metadata for the administrator console."""
    if app.state.llm is None:
        return JSONResponse(
            {
                "configured": False,
                "reason": app.state.configuration_error or "LLM is not initialized",
            },
            status_code=503,
        )
    return {"configured": True, **app.state.llm.settings.redacted()}


@app.post("/v1/llm/test")
async def test_llm_connection(authorization: str | None = Header(default=None)):
    """Test the configured endpoint; no URL or API key is accepted in the body.

    Keeping the destination server-side prevents this endpoint from becoming
    an SSRF proxy. The separate admin token also prevents anonymous callers
    from consuming model capacity.
    """
    _require_admin_token(authorization)
    llm: LLM | None = app.state.llm
    if llm is None:
        raise HTTPException(
            status_code=503,
            detail=app.state.configuration_error or "LLM is not initialized",
        )
    try:
        return (await llm.probe()).as_dict()
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _require_admin_token(authorization: str | None) -> None:
    expected = os.environ.get("COPILOT_ADMIN_TOKEN", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Connection test is disabled until COPILOT_ADMIN_TOKEN is set",
        )
    prefix = "Bearer "
    supplied = (
        authorization[len(prefix) :]
        if authorization and authorization.startswith(prefix)
        else ""
    )
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid administration token")
