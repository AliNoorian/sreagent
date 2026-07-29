"""HTTP lifecycle and operational endpoints for the SREAgent copilot."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sse_starlette.sse import EventSourceResponse

from .agent import Agent
from .context import ContextError, LiveContext
from .llm import LLM, ProviderError, build_llm
from .settings import ConfigurationError

log = logging.getLogger("copilot.main")


def _bounded_int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        log.warning("%s is invalid; using %s.", name, default)
        return default
    return max(minimum, min(value, maximum))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.llm = None
    app.state.configuration_error = None
    app.state.reload_lock = asyncio.Lock()
    app.state.investigation_slots = asyncio.Semaphore(
        _bounded_int_env("COPILOT_MAX_CONCURRENT_RUNS", 2, 1, 16)
    )
    try:
        await _reload_llm(app)
    except (ConfigurationError, ValueError) as exc:
        app.state.configuration_error = str(exc)
        log.warning("LLM is not configured yet: %s", exc)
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
        return {
            "ready": True,
            "configured": False,
            "reason": app.state.configuration_error or "LLM is not configured yet",
        }
    return {"ready": True, "llm": app.state.llm.settings.redacted()}


@app.get("/v1/llm/status")
async def llm_status():
    """Expose redacted provider metadata for the administrator console."""
    try:
        await _reload_llm(app)
    except (ConfigurationError, ValueError) as exc:
        app.state.configuration_error = str(exc)
    if app.state.llm is None:
        return JSONResponse(
            {
                "configured": False,
                "reason": app.state.configuration_error or "LLM is not initialized",
            },
            status_code=503,
        )
    return {"configured": True, **app.state.llm.settings.redacted()}


@app.post("/internal/llm/test", include_in_schema=False)
async def internal_test_llm_connection(
    authorization: str | None = Header(default=None),
):
    _require_internal_token(authorization)
    try:
        await _reload_llm(app)
    except (ConfigurationError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    llm: LLM | None = app.state.llm
    if llm is None:
        raise HTTPException(409, "No enabled model provider is configured.")
    try:
        return (await llm.probe()).as_dict()
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    question: str = Field(min_length=3, max_length=4000)
    context: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def bounded_context(self):
        if len(json.dumps(self.context, default=str)) > 32_768:
            raise ValueError("Investigation context exceeds 32 KiB.")
        return self


@app.post("/internal/investigations/stream", include_in_schema=False)
async def internal_investigation_stream(
    value: InvestigationRequest,
    authorization: str | None = Header(default=None),
):
    _require_internal_token(authorization)
    slots = app.state.investigation_slots
    try:
        await asyncio.wait_for(slots.acquire(), timeout=0.05)
    except asyncio.TimeoutError as exc:
        raise HTTPException(
            429, "The copilot is at its concurrent investigation limit. Try again shortly."
        ) from exc

    llm = None
    context = None
    try:
        llm = await _investigation_llm(str(value.run_id))
        context = LiveContext(
            str(value.run_id),
            _read_secret(
                "SREAGENT_INTERNAL_TOKEN", "SREAGENT_INTERNAL_TOKEN_FILE"
            ),
        )
    except (ConfigurationError, ContextError, ValueError) as exc:
        slots.release()
        if llm is not None:
            await llm.aclose()
        raise HTTPException(409, str(exc)) from exc

    agent = Agent(llm, context)

    async def events():
        try:
            async for event in agent.stream(value.question.strip(), value.context):
                kind = str(event.get("type", "progress"))
                yield {
                    "event": kind,
                    "data": json.dumps(event, separators=(",", ":"), default=str),
                }
        except asyncio.CancelledError:
            try:
                await asyncio.shield(
                    context.persist_failure(
                        "The user stopped the investigation.", status="cancelled"
                    )
                )
            except Exception:
                log.warning(
                    "Could not persist cancellation for run %s.", value.run_id
                )
            raise
        except (ProviderError, ContextError, ConfigurationError) as exc:
            message = str(exc)[:2000]
            try:
                await context.persist_failure(message)
            except Exception:
                log.exception(
                    "Could not persist failed investigation %s.", value.run_id
                )
            yield {
                "event": "error",
                "data": json.dumps(
                    {"type": "error", "message": message},
                    separators=(",", ":"),
                ),
            }
        except Exception:
            message = "Investigation failed inside the copilot service."
            log.exception("Unexpected investigation failure for run %s.", value.run_id)
            try:
                await context.persist_failure(message)
            except Exception:
                log.exception(
                    "Could not persist failed investigation %s.", value.run_id
                )
            yield {
                "event": "error",
                "data": json.dumps(
                    {"type": "error", "message": message},
                    separators=(",", ":"),
                ),
            }
        finally:
            try:
                await context.aclose()
            except Exception:
                log.exception(
                    "Could not close the control-plane client for run %s.",
                    value.run_id,
                )
            try:
                await llm.aclose()
            except Exception:
                log.exception(
                    "Could not close the model client for run %s.", value.run_id
                )
            finally:
                slots.release()

    return EventSourceResponse(events(), ping=10)


async def _reload_llm(application: FastAPI) -> None:
    async with application.state.reload_lock:
        values = await _managed_config()
        if values is None:
            values = _legacy_environment()
        if values is None:
            application.state.configuration_error = (
                "Configure a model provider in Admin → Setup."
            )
            if application.state.llm is not None:
                await application.state.llm.aclose()
                application.state.llm = None
            return

        replacement = build_llm(values)
        previous = application.state.llm
        application.state.llm = replacement
        application.state.configuration_error = None
        if previous is not None:
            await previous.aclose()


async def _managed_config(run_id: str | None = None) -> dict[str, str] | None:
    url = os.environ.get(
        "SREAGENT_API_INTERNAL_URL",
        "http://api:8080/v1/internal/llm/config",
    ).strip()
    token = _read_secret("SREAGENT_INTERNAL_TOKEN", "SREAGENT_INTERNAL_TOKEN_FILE")
    if not url or not token:
        return None
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10, connect=3),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.get(
                url,
                headers={"Authorization": f"Bearer {token}"},
                params={"run_id": run_id} if run_id else None,
            )
    except httpx.HTTPError as exc:
        raise ConfigurationError(
            f"Cannot load dashboard-managed model settings: {type(exc).__name__}"
        ) from exc
    if response.status_code == 204:
        return None
    if response.status_code != 200:
        detail = ""
        try:
            detail = str(response.json().get("detail", ""))
        except ValueError:
            pass
        raise ConfigurationError(
            f"Control plane rejected model settings with HTTP {response.status_code}"
            + (f": {detail[:300]}" if detail else "")
        )
    try:
        body = response.json()
    except ValueError as exc:
        raise ConfigurationError("Control plane returned invalid model settings.") from exc
    if not isinstance(body, dict) or any(not isinstance(v, str) for v in body.values()):
        raise ConfigurationError("Control plane returned malformed model settings.")
    return body


async def _investigation_llm(run_id: str) -> LLM:
    values = await _managed_config(run_id)
    if values is None:
        values = _legacy_environment()
    if values is None:
        raise ConfigurationError(
            "Configure and enable a model provider in Admin → LLM provider."
        )
    return build_llm(values)


def _legacy_environment() -> dict[str, str] | None:
    required = ("LLM_BASE_URL", "LLM_MODEL")
    if not all(os.environ.get(name, "").strip() for name in required):
        return None
    return dict(os.environ)


def _read_secret(value_name: str, file_name: str) -> str:
    if inline := os.environ.get(value_name, "").strip():
        return inline
    if path := os.environ.get(file_name, "").strip():
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigurationError(
                f"Cannot read the secret file configured by {file_name}."
            ) from exc
        if not value:
            raise ConfigurationError(
                f"The secret file configured by {file_name} is empty."
            )
        return value
    return ""


def _require_internal_token(authorization: str | None) -> None:
    expected = _read_secret(
        "SREAGENT_INTERNAL_TOKEN", "SREAGENT_INTERNAL_TOKEN_FILE"
    )
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not expected or not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid internal service token")
