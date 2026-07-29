from __future__ import annotations

from datetime import datetime

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

from ..auth.rbac import Principal, audit, require, require_mfa
from ..fleet.models import (
    FleetHeartbeat,
    FleetHistory,
    FleetSnapshot,
    ServerEnrollment,
    ServerInput,
)
from ..fleet.store import (
    create_server,
    fleet_history,
    fleet_snapshot,
    record_heartbeat,
    rotate_enrollment_token,
)

router = APIRouter()


async def _fleet_admin(
    principal: Principal = Depends(require("admin:fleet", "admin")),
) -> Principal:
    return require_mfa(principal)


@router.get("/fleet/snapshot", response_model=FleetSnapshot)
async def snapshot(
    principal: Principal = Depends(require("fleet:*", "read")),
) -> FleetSnapshot:
    return await fleet_snapshot(principal.org_id)


@router.get("/fleet/history", response_model=FleetHistory)
async def history(
    from_time: datetime = Query(alias="from"),
    to_time: datetime = Query(alias="to"),
    max_points: int = Query(default=240, ge=30, le=500),
    principal: Principal = Depends(require("fleet:*", "read")),
) -> FleetHistory:
    try:
        return await fleet_history(
            principal.org_id, from_time, to_time, max_points=max_points
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post(
    "/admin/servers",
    response_model=ServerEnrollment,
    status_code=status.HTTP_201_CREATED,
)
async def register_server(
    value: ServerInput, principal: Principal = Depends(_fleet_admin)
) -> ServerEnrollment:
    try:
        result = await create_server(principal.org_id, principal.user_id, value)
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(
            409, f"Server UID '{value.uid}' already exists."
        ) from exc
    result = result.model_copy(update={"tenant_id": principal.tenant[1]})
    await audit(
        principal,
        f"fleet:server:{result.server.uid}",
        "allow",
        action="fleet.server.create",
        detail={"agents": len(result.server.agents)},
    )
    return result


@router.post(
    "/admin/servers/{server_id}/rotate-token",
    response_model=ServerEnrollment,
)
async def rotate_token(
    server_id: str, principal: Principal = Depends(_fleet_admin)
) -> ServerEnrollment:
    result = await rotate_enrollment_token(principal.org_id, server_id)
    if result is None:
        raise HTTPException(404, "Server not found.")
    result = result.model_copy(update={"tenant_id": principal.tenant[1]})
    await audit(
        principal,
        f"fleet:server:{result.server.uid}",
        "allow",
        action="fleet.server.rotate_token",
    )
    return result


@router.post("/fleet/heartbeat")
async def heartbeat(
    value: FleetHeartbeat,
    authorization: str | None = Header(default=None),
) -> dict:
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "A server enrollment token is required.")
    try:
        server_id, _org_id = await record_heartbeat(token, value)
    except KeyError as exc:
        raise HTTPException(401, "The server enrollment token is invalid.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "This server registration is disabled.") from exc
    return {"accepted": True, "server_id": server_id}
