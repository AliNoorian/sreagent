from __future__ import annotations

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Response, status

from ..auth.rbac import Principal, audit, require, require_mfa
from ..connections.models import ConnectionInput, ConnectionPublic, ProbeResult
from ..connections.probes import probe_connection
from ..connections.store import (
    delete_connection,
    get_connection,
    list_connections,
    record_health,
    save_connection,
    set_default,
)

router = APIRouter()


async def _admin(
    principal: Principal = Depends(require("admin:datasources", "admin")),
) -> Principal:
    return require_mfa(principal)


@router.get("/admin/connections", response_model=list[ConnectionPublic])
async def connections(principal: Principal = Depends(_admin)):
    return await list_connections(principal.org_id)


@router.post(
    "/admin/connections",
    response_model=ConnectionPublic,
    status_code=status.HTTP_201_CREATED,
)
async def create(value: ConnectionInput, principal: Principal = Depends(_admin)):
    try:
        result = await save_connection(principal.org_id, value)
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(409, f"Connection UID '{value.uid}' already exists.") from exc
    await audit(
        principal,
        f"datasources:uid:{result.uid}",
        "allow",
        action="datasource.create",
        detail={"kind": result.kind, "url": result.url},
    )
    return result


@router.put("/admin/connections/{connection_id}", response_model=ConnectionPublic)
async def update(
    connection_id: str,
    value: ConnectionInput,
    principal: Principal = Depends(_admin),
):
    try:
        result = await save_connection(principal.org_id, value, connection_id)
    except KeyError as exc:
        raise HTTPException(404, "Connection not found.") from exc
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(409, f"Connection UID '{value.uid}' already exists.") from exc
    await audit(
        principal,
        f"datasources:uid:{result.uid}",
        "allow",
        action="datasource.update",
        detail={"kind": result.kind, "url": result.url},
    )
    return result


@router.post(
    "/admin/connections/{connection_id}/default", response_model=ConnectionPublic
)
async def make_default(
    connection_id: str, principal: Principal = Depends(_admin)
):
    try:
        result = await set_default(principal.org_id, connection_id)
    except KeyError as exc:
        raise HTTPException(404, "Enabled connection not found.") from exc
    await audit(
        principal,
        f"datasources:uid:{result.uid}",
        "allow",
        action="datasource.set_default",
    )
    return result


@router.post(
    "/admin/connections/{connection_id}/test", response_model=ProbeResult
)
async def test(connection_id: str, principal: Principal = Depends(_admin)):
    connection = await get_connection(principal.org_id, connection_id)
    if connection is None:
        raise HTTPException(404, "Connection not found.")
    result = await probe_connection(connection)
    await record_health(connection_id, result)
    await audit(
        principal,
        f"datasources:uid:{connection['uid']}",
        "allow" if result.ok else "error",
        action="datasource.test",
        detail={
            "kind": connection["kind"],
            "status": result.status,
            "latency_ms": result.latency_ms,
        },
    )
    return result


@router.delete(
    "/admin/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove(
    connection_id: str, principal: Principal = Depends(_admin)
) -> Response:
    connection = await get_connection(principal.org_id, connection_id)
    if connection is None:
        raise HTTPException(404, "Connection not found.")
    await delete_connection(principal.org_id, connection_id)
    await audit(
        principal,
        f"datasources:uid:{connection['uid']}",
        "allow",
        action="datasource.delete",
        detail={"kind": connection["kind"], "url": connection["url"]},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
