from __future__ import annotations

import hmac
import json

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response

from ..auth.rbac import Principal, audit, require, require_mfa
from ..config import settings
from ..db import postgres
from ..model_provider.models import (
    ModelProviderInput,
    ModelProviderPublic,
    ModelProviderStatus,
)
from ..model_provider.store import (
    get_public_provider,
    internal_provider_config,
    save_provider,
)
from ..security.outbound import OutboundPolicyError, validate_outbound_target

router = APIRouter()


async def _model_admin(
    principal: Principal = Depends(require("admin:model", "admin")),
) -> Principal:
    return require_mfa(principal)


def _internal_token(authorization: str | None) -> None:
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if (
        not settings.internal_token
        or not supplied
        or not hmac.compare_digest(supplied, settings.internal_token)
    ):
        raise HTTPException(401, "Invalid internal service token.")


@router.get("/admin/llm", response_model=ModelProviderStatus)
async def provider_status(principal: Principal = Depends(_model_admin)):
    provider = await get_public_provider(principal.org_id)
    return ModelProviderStatus(
        configured=bool(provider and provider.enabled and provider.api_key_configured),
        provider=provider,
    )


@router.put("/admin/llm", response_model=ModelProviderPublic)
async def update_provider(
    value: ModelProviderInput,
    principal: Principal = Depends(_model_admin),
):
    try:
        provider = await save_provider(principal.org_id, value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await audit(
        principal,
        "admin:model",
        "allow",
        action="model_provider.update",
        detail={
            "provider": provider.provider,
            "base_url": provider.base_url,
            "model": provider.model,
            "enabled": provider.enabled,
        },
    )
    return provider


@router.post("/admin/llm/test")
async def test_provider(principal: Principal = Depends(_model_admin)):
    provider = await get_public_provider(principal.org_id)
    if provider is None or not provider.enabled:
        raise HTTPException(409, "Save and enable a model provider first.")
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(150, connect=5),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.post(
                f"{settings.copilot_url}/internal/llm/test",
                headers={"Authorization": f"Bearer {settings.internal_token}"},
            )
            body = await response.aread()
    except httpx.HTTPError as exc:
        raise HTTPException(503, "The copilot service is unavailable.") from exc
    if len(body) > 64 * 1024:
        raise HTTPException(502, "The copilot returned an oversized response.")
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise HTTPException(502, "The copilot returned invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(502, "The copilot returned an invalid response object.")
    if response.status_code >= 400:
        raise HTTPException(response.status_code, payload.get("detail", "Model test failed."))
    await audit(
        principal,
        "admin:model",
        "allow",
        action="model_provider.test",
        detail={
            "provider": provider.provider,
            "model": provider.model,
            "latency_ms": payload.get("latency_ms"),
        },
    )
    return payload


@router.get("/internal/llm/config", include_in_schema=False)
async def internal_config(
    authorization: str | None = Header(default=None),
    run_id: str | None = Query(default=None, max_length=64),
):
    _internal_token(authorization)
    org_slug = "main"
    run_provider = None
    run_model = None
    if run_id:
        row = await postgres.fetchrow(
            """SELECT o.slug, r.provider, r.model
               FROM copilot_runs r
               JOIN orgs o ON o.id=r.org_id
               WHERE r.id=$1""",
            run_id,
        )
        if row is None:
            raise HTTPException(404, "Investigation run not found.")
        org_slug = row["slug"]
        run_provider = row["provider"]
        run_model = row["model"]
    config = await internal_provider_config(org_slug)
    if config is None:
        return Response(status_code=204)
    if run_id and (
        config.get("LLM_PROVIDER") != run_provider
        or config.get("LLM_MODEL") != run_model
    ):
        raise HTTPException(
            409,
            "The model provider changed while the investigation was starting; "
            "start the investigation again.",
        )
    try:
        await validate_outbound_target(
            config["LLM_BASE_URL"],
            tuple(
                item
                for item in config.get("LLM_ALLOWED_CIDRS", "").split(",")
                if item
            ),
        )
    except OutboundPolicyError as exc:
        raise HTTPException(422, str(exc)) from exc
    return config
