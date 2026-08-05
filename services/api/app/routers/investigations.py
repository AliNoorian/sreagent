from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import httpx
import yaml
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from ..auth.rbac import Principal, audit, require
from ..config import settings
from ..investigations.models import (
    CopilotStatus,
    InternalRunCompletion,
    InternalToolCall,
    InvestigationInput,
    InvestigationPublic,
)
from ..investigations.store import (
    fail_running_run,
    finish_run,
    get_internal_run,
    get_public_run,
    list_public_runs,
    start_run,
)
from ..investigations.tooling import execute_tool
from ..model_provider.store import get_public_provider

router = APIRouter()

_MAX_UPSTREAM_STREAM = 2 * 1024 * 1024


def _internal_token(authorization: str | None) -> None:
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if (
        not settings.internal_token
        or not supplied
        or not hmac.compare_digest(supplied, settings.internal_token)
    ):
        raise HTTPException(401, "Invalid internal service token.")


def _sse(event: str, payload: dict) -> bytes:
    data = json.dumps(payload, separators=(",", ":"), default=str)
    return f"event: {event}\ndata: {data}\n\n".encode()


def _catalog_context(service: str | None) -> dict | None:
    if not service:
        return None
    root = Path(settings.catalog_dir).resolve()
    candidate = (root / "services" / f"{service}.yaml").resolve()
    if root not in candidate.parents or not candidate.is_file():
        return None
    try:
        document = yaml.safe_load(candidate.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(document, dict):
        return None
    metadata = (
        document.get("metadata")
        if isinstance(document.get("metadata"), dict)
        else {}
    )
    spec = document.get("spec") if isinstance(document.get("spec"), dict) else {}
    context = str(spec.get("context", "")).strip()[:4000]
    return {
        "name": str(metadata.get("name", service))[:128],
        "tier": metadata.get("tier"),
        "owner": str(metadata.get("owner", ""))[:256],
        "dependsOn": [
            str(item)[:128] for item in list(spec.get("dependsOn") or [])[:50]
        ],
        "runbook": str(spec.get("runbook", ""))[:1000],
        "context": context,
    }


def _assembled_context(value: InvestigationInput) -> dict:
    context = value.context.model_dump(exclude_none=True)
    context["now"] = datetime.now(timezone.utc).isoformat()
    if catalog := _catalog_context(value.context.service):
        context["catalog"] = catalog
    return context


@router.get("/copilot/status", response_model=CopilotStatus)
async def copilot_status(
    principal: Principal = Depends(require("copilot:*", "read")),
) -> CopilotStatus:
    """Return tenant-scoped model readiness without exposing its URL or key."""
    provider = await get_public_provider(principal.org_id)
    configured = bool(
        provider
        and provider.enabled
        and provider.api_key_configured
    )
    if not configured:
        return CopilotStatus(
            configured=False,
            reason=(
                "Ask an administrator to configure and enable a model provider."
            ),
        )
    return CopilotStatus(
        configured=True,
        provider=provider.provider,
        model=provider.model,
    )


@router.post("/copilot/investigations/stream")
async def investigate(
    value: InvestigationInput,
    principal: Principal = Depends(require("copilot:*", "run")),
):
    if not settings.internal_token:
        raise HTTPException(
            503, "The internal service token is not configured; restart the stack bootstrap."
        )
    provider = await get_public_provider(principal.org_id)
    if (
        provider is None
        or not provider.enabled
        or not provider.api_key_configured
    ):
        raise HTTPException(
            409,
            "Configure and enable a model provider in Admin → LLM provider "
            "before starting an investigation.",
        )

    context = _assembled_context(value)
    run_id = await start_run(
        principal,
        provider=provider.provider,
        model=provider.model,
        question=value.question,
        context=context,
    )
    await audit(
        principal,
        f"copilot:run:{run_id}",
        "allow",
        action="copilot.investigation.start",
        detail={
            "question_sha256": hashlib.sha256(value.question.encode()).hexdigest(),
            "view": context.get("view"),
            "service": context.get("service"),
        },
    )

    async def events():
        disconnected = False
        yielded_error = False
        yield _sse("accepted", {"run_id": run_id})
        try:
            timeout = httpx.Timeout(210, connect=5, write=10, pool=5)
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                async with client.stream(
                    "POST",
                    f"{settings.copilot_url}/internal/investigations/stream",
                    headers={
                        "Authorization": f"Bearer {settings.internal_token}",
                        "Accept": "text/event-stream",
                    },
                    json={
                        "run_id": run_id,
                        "question": value.question,
                        "context": context,
                    },
                ) as response:
                    if response.status_code != 200:
                        raw = await response.aread()
                        detail = _upstream_detail(raw, response.status_code)
                        await fail_running_run(run_id, detail)
                        yielded_error = True
                        yield _sse("error", {"run_id": run_id, "message": detail})
                        return

                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > _MAX_UPSTREAM_STREAM:
                            raise RuntimeError(
                                "The copilot response exceeded the 2 MiB stream limit."
                            )
                        yield chunk
        except asyncio.CancelledError:
            disconnected = True
            raise
        except httpx.TimeoutException:
            message = "The investigation exceeded its 210-second transport budget."
            await fail_running_run(run_id, message)
            yielded_error = True
            yield _sse("error", {"run_id": run_id, "message": message})
        except httpx.HTTPError:
            message = "The copilot service is unavailable."
            await fail_running_run(run_id, message)
            yielded_error = True
            yield _sse("error", {"run_id": run_id, "message": message})
        except RuntimeError as exc:
            message = str(exc)
            await fail_running_run(run_id, message)
            yielded_error = True
            yield _sse("error", {"run_id": run_id, "message": message})
        finally:
            if disconnected:
                await fail_running_run(
                    run_id, "The user stopped the investigation.", status="cancelled"
                )
            row = await get_public_run(principal.org_id, run_id)
            if row is not None and row["status"] == "running":
                message = (
                    "The investigation stream ended before a final result was persisted."
                )
                await fail_running_run(run_id, message)
                row = await get_public_run(principal.org_id, run_id)
            status = row["status"] if row is not None else "failed"
            await audit(
                principal,
                f"copilot:run:{run_id}",
                "allow" if status == "completed" else "error",
                action=f"copilot.investigation.{status}",
                detail={"stream_error_emitted": yielded_error},
            )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get(
    "/copilot/investigations",
    response_model=list[InvestigationPublic],
)
async def investigations(
    limit: int = Query(default=20, ge=1, le=100),
    principal: Principal = Depends(require("copilot:*", "read")),
):
    return await list_public_runs(principal.org_id, limit)


@router.get(
    "/copilot/investigations/{run_id}",
    response_model=InvestigationPublic,
)
async def investigation(
    run_id: UUID,
    principal: Principal = Depends(require("copilot:*", "read")),
):
    row = await get_public_run(principal.org_id, str(run_id))
    if row is None:
        raise HTTPException(404, "Investigation not found.")
    return row


@router.post("/internal/copilot/tool", include_in_schema=False)
async def internal_tool(
    value: InternalToolCall,
    authorization: str | None = Header(default=None),
):
    _internal_token(authorization)
    run = await get_internal_run(str(value.run_id))
    if run is None:
        raise HTTPException(404, "Investigation run not found.")
    if run["status"] != "running":
        raise HTTPException(409, "Investigation run is no longer active.")
    return await execute_tool(run, value.name, value.arguments)


@router.post("/internal/copilot/complete", include_in_schema=False)
async def internal_complete(
    value: InternalRunCompletion,
    authorization: str | None = Header(default=None),
):
    _internal_token(authorization)
    if not await finish_run(value):
        raise HTTPException(409, "Investigation run is not active.")
    return {"persisted": True, "run_id": value.run_id}


def _upstream_detail(raw: bytes, status_code: int) -> str:
    if len(raw) > 64 * 1024:
        return f"The copilot failed with HTTP {status_code} and an oversized error response."
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return f"The copilot failed with HTTP {status_code}."
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, str) and detail:
            return detail[:2000]
    return f"The copilot failed with HTTP {status_code}."
