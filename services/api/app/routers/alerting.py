from __future__ import annotations

import asyncpg
import hmac
import json
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from ..alerting import alertmanager
from ..alerting.delivery import execute_channel, sample_alertmanager_payload
from ..alerting.models import (
    ChannelInput,
    ChannelPublic,
    DeliveryResult,
    RouteInput,
    RoutePublic,
    SilenceInput,
)
from ..alerting.store import (
    delete_channel,
    delete_route,
    get_channel,
    ingest_alertmanager,
    list_channels,
    list_deliveries,
    list_routes,
    record_channel_health,
    save_channel,
    save_route,
)
from ..auth.rbac import Principal, audit, require, require_mfa
from ..config import settings
from ..connections.store import get_default_connection
from ..db import postgres

router = APIRouter()


async def _alert_admin(
    principal: Principal = Depends(require("admin:alerting", "admin")),
) -> Principal:
    return require_mfa(principal)


async def _alertmanager_connection(principal: Principal) -> dict:
    connection = await get_default_connection(principal.org_id, "alertmanager")
    if connection is None:
        raise HTTPException(
            409, "Add and enable an Alertmanager connection before using this panel."
        )
    return connection


@router.get("/admin/alerting-settings")
async def alerting_settings(principal: Principal = Depends(_alert_admin)) -> dict:
    return {
        "webhook_enabled": bool(settings.alert_webhook_token),
        "webhook_org": settings.alert_webhook_org,
        "webhook_path": (
            f"/v1/integrations/alertmanager/{settings.alert_webhook_org}"
        ),
    }


@router.get("/admin/alert-channels", response_model=list[ChannelPublic])
async def channels(principal: Principal = Depends(_alert_admin)):
    return await list_channels(principal.org_id)


@router.post(
    "/admin/alert-channels",
    response_model=ChannelPublic,
    status_code=status.HTTP_201_CREATED,
)
async def create_channel(
    value: ChannelInput, principal: Principal = Depends(_alert_admin)
):
    try:
        result = await save_channel(principal.org_id, value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(409, f"Channel UID '{value.uid}' already exists.") from exc
    await audit(
        principal,
        f"alert-channels:uid:{result.uid}",
        "allow",
        action="alert_channel.create",
        detail={"url": result.url, "method": result.method},
    )
    return result


@router.put("/admin/alert-channels/{channel_id}", response_model=ChannelPublic)
async def update_channel(
    channel_id: str,
    value: ChannelInput,
    principal: Principal = Depends(_alert_admin),
):
    try:
        result = await save_channel(principal.org_id, value, channel_id)
    except KeyError as exc:
        raise HTTPException(404, "Notification channel not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(409, f"Channel UID '{value.uid}' already exists.") from exc
    await audit(
        principal,
        f"alert-channels:uid:{result.uid}",
        "allow",
        action="alert_channel.update",
        detail={"url": result.url, "method": result.method},
    )
    return result


@router.post(
    "/admin/alert-channels/{channel_id}/test", response_model=DeliveryResult
)
async def test_channel(
    channel_id: str, principal: Principal = Depends(_alert_admin)
):
    channel = await get_channel(principal.org_id, channel_id)
    if channel is None:
        raise HTTPException(404, "Notification channel not found.")
    result = await execute_channel(
        channel, sample_alertmanager_payload(), f"test-{uuid4()}"
    )
    await record_channel_health(channel_id, result)
    await audit(
        principal,
        f"alert-channels:uid:{channel['uid']}",
        "allow" if result.ok else "error",
        action="alert_channel.test",
        detail={
            "status": result.status,
            "http_status": result.http_status,
            "latency_ms": result.latency_ms,
        },
    )
    return result


@router.delete(
    "/admin/alert-channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_channel(
    channel_id: str, principal: Principal = Depends(_alert_admin)
) -> Response:
    channel = await get_channel(principal.org_id, channel_id)
    if channel is None:
        raise HTTPException(404, "Notification channel not found.")
    try:
        await delete_channel(principal.org_id, channel_id)
    except asyncpg.ForeignKeyViolationError as exc:
        raise HTTPException(
            409,
            "This channel is used by a route or has delivery history. "
            "Remove it from routes or disable it instead.",
        ) from exc
    await audit(
        principal,
        f"alert-channels:uid:{channel['uid']}",
        "allow",
        action="alert_channel.delete",
        detail={"url": channel["config"]["url"]},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/admin/alert-routes", response_model=list[RoutePublic])
async def routes(principal: Principal = Depends(_alert_admin)):
    return await list_routes(principal.org_id)


@router.post(
    "/admin/alert-routes",
    response_model=RoutePublic,
    status_code=status.HTTP_201_CREATED,
)
async def create_route(
    value: RouteInput, principal: Principal = Depends(_alert_admin)
):
    try:
        result = await save_route(principal.org_id, value)
    except (asyncpg.UniqueViolationError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    await audit(
        principal,
        f"alert-routes:{result.id}",
        "allow",
        action="alert_route.create",
        detail={"name": result.name, "channels": result.channel_ids},
    )
    return result


@router.put("/admin/alert-routes/{route_id}", response_model=RoutePublic)
async def update_route(
    route_id: str,
    value: RouteInput,
    principal: Principal = Depends(_alert_admin),
):
    try:
        result = await save_route(principal.org_id, value, route_id)
    except KeyError as exc:
        raise HTTPException(404, "Alert route not found.") from exc
    except (asyncpg.UniqueViolationError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    await audit(
        principal,
        f"alert-routes:{result.id}",
        "allow",
        action="alert_route.update",
        detail={"name": result.name, "channels": result.channel_ids},
    )
    return result


@router.delete(
    "/admin/alert-routes/{route_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_route(
    route_id: str, principal: Principal = Depends(_alert_admin)
) -> Response:
    if not await delete_route(principal.org_id, route_id):
        raise HTTPException(404, "Alert route not found.")
    await audit(
        principal,
        f"alert-routes:{route_id}",
        "allow",
        action="alert_route.delete",
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/admin/alert-deliveries")
async def deliveries(
    limit: int = Query(default=100, ge=1, le=500),
    principal: Principal = Depends(_alert_admin),
):
    return await list_deliveries(principal.org_id, limit)


@router.get("/alerting/alerts")
async def live_alerts(
    filter: list[str] | None = None,
    principal: Principal = Depends(require("alerts:*", "read")),
):
    if filter and (len(filter) > 30 or any(len(item) > 1000 for item in filter)):
        raise HTTPException(422, "Use at most 30 Alertmanager filters of 1000 characters each.")
    connection = await _alertmanager_connection(principal)
    try:
        return await alertmanager.list_alerts(connection, filter)
    except alertmanager.AlertmanagerError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc


@router.get("/alerting/silences")
async def silences(
    principal: Principal = Depends(require("alerts:*", "read")),
):
    connection = await _alertmanager_connection(principal)
    try:
        return await alertmanager.list_silences(connection)
    except alertmanager.AlertmanagerError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc


@router.post("/alerting/silences")
async def silence(
    value: SilenceInput,
    principal: Principal = Depends(require("alerts:*", "silence")),
):
    require_mfa(principal)
    connection = await _alertmanager_connection(principal)
    try:
        result = await alertmanager.create_silence(
            connection, value.model_dump(mode="json")
        )
    except alertmanager.AlertmanagerError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    await audit(
        principal,
        "alerts:*",
        "allow",
        action="alert.silence.create",
        detail={"matchers": [m.model_dump() for m in value.matchers], "ends_at": str(value.endsAt)},
    )
    return result


@router.delete("/alerting/silences/{silence_id}", status_code=status.HTTP_204_NO_CONTENT)
async def expire_silence(
    silence_id: str,
    principal: Principal = Depends(require("alerts:*", "silence")),
) -> Response:
    require_mfa(principal)
    connection = await _alertmanager_connection(principal)
    try:
        await alertmanager.delete_silence(connection, silence_id)
    except alertmanager.AlertmanagerError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    await audit(
        principal,
        "alerts:*",
        "allow",
        action="alert.silence.expire",
        detail={"silence_id": silence_id},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/integrations/alertmanager/{org_slug}", status_code=status.HTTP_202_ACCEPTED)
async def receive_alertmanager(org_slug: str, request: Request) -> dict:
    if org_slug != settings.alert_webhook_org:
        # A single deployment secret must never grant write access to every
        # tenant merely because the caller can choose a path parameter.
        raise HTTPException(404, "Organisation not found.")
    expected = settings.alert_webhook_token
    supplied = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not expected:
        raise HTTPException(
            503,
            "Set SREAGENT_ALERT_WEBHOOK_TOKEN_FILE before enabling inbound alert delivery.",
        )
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "Invalid alert webhook token.")
    if request.headers.get("content-length"):
        try:
            too_large = int(request.headers["content-length"]) > 1_048_576
        except ValueError:
            raise HTTPException(400, "Invalid Content-Length header.")
        if too_large:
            raise HTTPException(413, "Alert webhook payload exceeds 1 MiB.")
    raw = await request.body()
    if len(raw) > 1_048_576:
        raise HTTPException(413, "Alert webhook payload exceeds 1 MiB.")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "Alertmanager payload is not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "Alertmanager payload must be a JSON object.")
    if payload.get("status") not in {"firing", "resolved"}:
        raise HTTPException(422, "Alertmanager status must be firing or resolved.")
    if not isinstance(payload.get("alerts"), list) or len(payload["alerts"]) > 1000:
        raise HTTPException(422, "Alertmanager payload must contain at most 1000 alerts.")
    for field in ("commonLabels", "commonAnnotations"):
        if not isinstance(payload.get(field, {}), dict):
            raise HTTPException(422, f"Alertmanager {field} must be an object.")
    for index, alert in enumerate(payload["alerts"]):
        if not isinstance(alert, dict):
            raise HTTPException(422, f"Alert {index} must be an object.")
        if alert.get("status", payload["status"]) not in {"firing", "resolved"}:
            raise HTTPException(422, f"Alert {index} has an invalid status.")
        if not isinstance(alert.get("labels", {}), dict):
            raise HTTPException(422, f"Alert {index} labels must be an object.")
        if not isinstance(alert.get("annotations", {}), dict):
            raise HTTPException(422, f"Alert {index} annotations must be an object.")
        if len(alert.get("labels", {})) > 200 or len(alert.get("annotations", {})) > 200:
            raise HTTPException(422, f"Alert {index} has too many labels or annotations.")
    org_id = await postgres.fetchval("SELECT id FROM orgs WHERE slug=$1", org_slug)
    if org_id is None:
        raise HTTPException(404, "Organisation not found.")
    try:
        batch_id, queued = await ingest_alertmanager(str(org_id), payload)
    except ValueError as exc:
        raise HTTPException(422, f"Invalid alert payload: {exc}") from exc
    return {"accepted": True, "batch_id": batch_id, "deliveries_queued": queued}
