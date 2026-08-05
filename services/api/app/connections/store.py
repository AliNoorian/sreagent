from __future__ import annotations

import os
from typing import Any

from ..db import postgres
from ..security.crypto import decrypt_json, encrypt_json
from ..security.outbound import normalize_base_url
from .models import ConnectionInput, ConnectionPublic

_ROW_COLUMNS = """
id, org_id, uid, kind, name, url, enabled, is_default, settings, secrets,
health_status, health_message, last_checked_at, last_latency_ms, created_at, updated_at
"""


def _public(row) -> ConnectionPublic:
    settings = dict(row["settings"] or {})
    secrets = decrypt_json(row["secrets"])
    auth_type = secrets.get("auth_type", "none")
    return ConnectionPublic(
        id=str(row["id"]),
        uid=row["uid"],
        kind=row["kind"],
        name=row["name"],
        url=row["url"],
        description=settings.get("description", ""),
        enabled=row["enabled"],
        is_default=row["is_default"],
        timeout_s=float(settings.get("timeout_s", 10)),
        headers=dict(settings.get("headers") or {}),
        multi_tenant_header=settings.get("multi_tenant_header"),
        allowed_cidrs=list(settings.get("allowed_cidrs") or []),
        tls_verify=bool(settings.get("tls_verify", True)),
        custom_ca_configured=bool(settings.get("ca_pem")),
        auth_type=auth_type,
        credentials_configured=bool(secrets and auth_type != "none"),
        health_status="disabled" if not row["enabled"] else row["health_status"],
        health_message=row["health_message"],
        last_checked_at=row["last_checked_at"],
        last_latency_ms=row["last_latency_ms"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _internal(row) -> dict[str, Any]:
    return {
        **dict(row),
        "id": str(row["id"]),
        "org_id": str(row["org_id"]),
        "settings": dict(row["settings"] or {}),
        "secret_values": decrypt_json(row["secrets"]),
    }


async def list_connections(org_id: str) -> list[ConnectionPublic]:
    rows = await postgres.fetch(
        f"SELECT {_ROW_COLUMNS} FROM datasources WHERE org_id=$1 "
        "ORDER BY kind, is_default DESC, name",
        org_id,
    )
    return [_public(row) for row in rows]


async def get_connection(org_id: str, connection_id: str) -> dict[str, Any] | None:
    row = await postgres.fetchrow(
        f"SELECT {_ROW_COLUMNS} FROM datasources WHERE org_id=$1 AND id=$2",
        org_id,
        connection_id,
    )
    return _internal(row) if row else None


async def get_connection_by_uid(org_id: str, uid: str) -> dict[str, Any] | None:
    row = await postgres.fetchrow(
        f"SELECT {_ROW_COLUMNS} FROM datasources WHERE org_id=$1 AND uid=$2",
        org_id,
        uid,
    )
    return _internal(row) if row else None


async def get_default_connection(org_id: str, kind: str) -> dict[str, Any] | None:
    row = await postgres.fetchrow(
        f"SELECT {_ROW_COLUMNS} FROM datasources "
        "WHERE org_id=$1 AND kind=$2 AND enabled "
        "ORDER BY is_default DESC, created_at LIMIT 1",
        org_id,
        kind,
    )
    return _internal(row) if row else None


async def save_connection(
    org_id: str, value: ConnectionInput, connection_id: str | None = None
) -> ConnectionPublic:
    existing = await get_connection(org_id, connection_id) if connection_id else None
    if connection_id and existing is None:
        raise KeyError(connection_id)

    if value.auth is not None:
        secret_values = value.auth.secret_payload()
        ciphertext = encrypt_json(
            None if secret_values == {"auth_type": "none"} else secret_values
        )
    elif value.clear_secrets:
        ciphertext = None
    elif existing:
        ciphertext = existing["secrets"]
    else:
        ciphertext = None

    async with postgres.acquire() as connection:
        async with connection.transaction():
            if value.is_default:
                await connection.execute(
                    "UPDATE datasources SET is_default=false, updated_at=now() "
                    "WHERE org_id=$1 AND kind=$2 AND ($3::uuid IS NULL OR id<>$3)",
                    org_id,
                    value.kind,
                    connection_id,
                )
            if connection_id:
                row = await connection.fetchrow(
                    f"""UPDATE datasources
                        SET uid=$3, kind=$4, name=$5, url=$6, enabled=$7,
                            is_default=$8, settings=$9, secrets=$10,
                            health_status=CASE WHEN url<>$6 OR settings<>$9
                                               OR secrets IS DISTINCT FROM $10
                                               OR enabled<>$7
                                               THEN 'unknown' ELSE health_status END,
                            health_message=CASE WHEN url<>$6 OR settings<>$9
                                                OR secrets IS DISTINCT FROM $10
                                                OR enabled<>$7
                                                THEN NULL ELSE health_message END,
                            updated_at=now()
                        WHERE org_id=$1 AND id=$2
                        RETURNING {_ROW_COLUMNS}""",
                    org_id,
                    connection_id,
                    value.uid,
                    value.kind,
                    value.name,
                    value.url,
                    value.enabled,
                    value.is_default,
                    value.settings_payload(existing["settings"] if existing else None),
                    ciphertext,
                )
            else:
                row = await connection.fetchrow(
                    f"""INSERT INTO datasources
                        (org_id, uid, kind, name, url, enabled, is_default, settings, secrets)
                        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                        RETURNING {_ROW_COLUMNS}""",
                    org_id,
                    value.uid,
                    value.kind,
                    value.name,
                    value.url,
                    value.enabled,
                    value.is_default,
                    value.settings_payload(existing["settings"] if existing else None),
                    ciphertext,
                )
    return _public(row)


async def set_default(org_id: str, connection_id: str) -> ConnectionPublic:
    async with postgres.acquire() as connection:
        async with connection.transaction():
            target = await connection.fetchrow(
                "SELECT kind FROM datasources WHERE org_id=$1 AND id=$2 AND enabled",
                org_id,
                connection_id,
            )
            if target is None:
                raise KeyError(connection_id)
            await connection.execute(
                "UPDATE datasources SET is_default=false, updated_at=now() "
                "WHERE org_id=$1 AND kind=$2",
                org_id,
                target["kind"],
            )
            row = await connection.fetchrow(
                f"UPDATE datasources SET is_default=true, updated_at=now() "
                f"WHERE org_id=$1 AND id=$2 RETURNING {_ROW_COLUMNS}",
                org_id,
                connection_id,
            )
    return _public(row)


async def delete_connection(org_id: str, connection_id: str) -> bool:
    result = await postgres.execute(
        "DELETE FROM datasources WHERE org_id=$1 AND id=$2", org_id, connection_id
    )
    return result.endswith("1")


async def record_health(connection_id: str, result) -> None:
    await postgres.execute(
        """UPDATE datasources
           SET health_status=$2, health_message=$3, last_checked_at=$4,
               last_latency_ms=$5, updated_at=updated_at
           WHERE id=$1""",
        connection_id,
        result.status,
        result.message[:1000],
        result.checked_at,
        result.latency_ms,
    )


async def due_connections(limit: int = 50) -> list[dict[str, Any]]:
    rows = await postgres.fetch(
        f"""SELECT {_ROW_COLUMNS} FROM datasources
            WHERE enabled
              AND (last_checked_at IS NULL
                   OR last_checked_at < now() - interval '1 second'
                      * COALESCE((settings->>'health_interval_s')::int, $1))
            ORDER BY last_checked_at NULLS FIRST
            LIMIT $2""",
        int(os.getenv("SREAGENT_CONNECTION_HEALTH_INTERVAL_S", "60")),
        limit,
    )
    return [_internal(row) for row in rows]


async def seed_connections_from_env() -> None:
    """Create first-run defaults without overwriting anything managed in the UI."""
    org_id = await postgres.fetchval("SELECT id FROM orgs WHERE slug='main'")
    if org_id is None:
        return
    if not os.getenv("CLICKHOUSE_URL", "").strip():
        # Releases before ClickHouse became opt-in seeded this exact internal
        # URL even when the analytics profile was not running. Retire only an
        # unhealthy, untouched legacy seed once; a later explicit re-enable is
        # preserved by the marker.
        await postgres.execute(
            """UPDATE datasources
               SET enabled=false,
                   health_status='unknown',
                   health_message='Optional ClickHouse is not configured.',
                   settings=settings || '{"legacy_optional_default_retired":true}'::jsonb,
                   updated_at=now()
               WHERE org_id=$1
                 AND uid='clickhouse'
                 AND name='ClickHouse'
                 AND url='http://clickhouse:8123'
                 AND secrets IS NULL
                 AND health_status='unhealthy'
                 AND settings='{"timeout_s":10,"tls_verify":true,"headers":{}}'::jsonb
                 AND NOT (settings ? 'legacy_optional_default_retired')""",
            org_id,
        )
    sources = [
        ("prometheus", "Prometheus", os.getenv("PROMETHEUS_URL")),
        ("loki", "Loki", os.getenv("LOKI_URL")),
        ("tempo", "Tempo", os.getenv("TEMPO_URL")),
        ("alertmanager", "Alertmanager", os.getenv("ALERTMANAGER_URL")),
        ("clickhouse", "ClickHouse", os.getenv("CLICKHOUSE_URL")),
        ("grafana", "Grafana", os.getenv("GRAFANA_URL")),
    ]
    for kind, name, raw_url in sources:
        if not raw_url:
            continue
        try:
            url = normalize_base_url(raw_url)
        except ValueError:
            continue
        await postgres.execute(
            """INSERT INTO datasources
               (org_id, uid, kind, name, url, enabled, is_default, settings)
               VALUES ($1,$2,$2,$3,$4,true,true,
                       '{"timeout_s":10,"tls_verify":true,"headers":{}}'::jsonb)
               ON CONFLICT (org_id, uid) DO NOTHING""",
            org_id,
            kind,
            name,
            url,
        )
