from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..db import postgres
from ..security.crypto import decrypt_json, encrypt_json
from .delivery import route_matches
from .models import ChannelInput, ChannelPublic, RouteInput, RoutePublic

_CHANNEL_COLUMNS = """
id, org_id, uid, name, kind, enabled, config, secrets, health_status,
health_message, last_checked_at, last_latency_ms, created_at, updated_at
"""


def _channel_internal(row) -> dict[str, Any]:
    config = dict(row["config"] or {})
    secret_values = decrypt_json(row["secrets"])
    # Read old plaintext records for a safe migration-on-write path.
    destination = secret_values.get("url") or config.get("url")
    if destination:
        config["url"] = destination
    return {
        **dict(row),
        "id": str(row["id"]),
        "org_id": str(row["org_id"]),
        "config": config,
        "secret_values": secret_values,
    }


def _redact_destination(url: str) -> str:
    parsed = urlsplit(url)
    path = "/…" if parsed.path and parsed.path != "/" else ""
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _channel_public(row) -> ChannelPublic:
    config = dict(row["config"] or {})
    secret_values = decrypt_json(row["secrets"])
    destination = secret_values.get("url") or config.get("url") or ""
    auth_type = secret_values.get("auth_type", "none")
    return ChannelPublic(
        id=str(row["id"]),
        uid=row["uid"],
        name=row["name"],
        enabled=row["enabled"],
        url=_redact_destination(destination) if destination else "",
        destination_configured=bool(destination),
        method=config.get("method", "POST"),
        content_type=config.get("content_type", "application/json"),
        headers=dict(config.get("headers") or {}),
        body_template=config.get("body_template", ""),
        timeout_s=float(config.get("timeout_s", 10)),
        max_retries=int(config.get("max_retries", 2)),
        retry_backoff_s=float(config.get("retry_backoff_s", 1)),
        success_codes=list(config.get("success_codes", [200, 201, 202, 204])),
        allowed_cidrs=list(config.get("allowed_cidrs") or []),
        tls_verify=bool(config.get("tls_verify", True)),
        custom_ca_configured=bool(config.get("ca_pem")),
        auth_type=auth_type,
        credentials_configured=auth_type != "none",
        signing_configured=bool(secret_values.get("hmac_secret")),
        health_status="disabled" if not row["enabled"] else row["health_status"],
        health_message=row["health_message"],
        last_checked_at=row["last_checked_at"],
        last_latency_ms=row["last_latency_ms"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def list_channels(org_id: str) -> list[ChannelPublic]:
    rows = await postgres.fetch(
        f"SELECT {_CHANNEL_COLUMNS} FROM notification_channels "
        "WHERE org_id=$1 ORDER BY name",
        org_id,
    )
    return [_channel_public(row) for row in rows]


async def get_channel(org_id: str, channel_id: str) -> dict[str, Any] | None:
    row = await postgres.fetchrow(
        f"SELECT {_CHANNEL_COLUMNS} FROM notification_channels "
        "WHERE org_id=$1 AND id=$2",
        org_id,
        channel_id,
    )
    return _channel_internal(row) if row else None


async def save_channel(
    org_id: str, value: ChannelInput, channel_id: str | None = None
) -> ChannelPublic:
    existing = await get_channel(org_id, channel_id) if channel_id else None
    if channel_id and existing is None:
        raise KeyError(channel_id)
    secret_values = dict(existing["secret_values"]) if existing else {"auth_type": "none"}
    old_plaintext_url = (existing["config"].get("url") if existing else None)
    destination = value.url or secret_values.get("url") or old_plaintext_url
    if not destination:
        raise ValueError("A notification destination URL is required.")
    secret_values["url"] = destination
    secrets_changed = False
    if value.url or old_plaintext_url:
        secrets_changed = True
    if value.clear_secrets:
        # Clearing authentication/signing must not erase the destination.
        secret_values = {"url": destination}
        secrets_changed = True
    if value.auth is not None:
        hmac_secret = secret_values.get("hmac_secret")
        secret_values = value.auth.secret_payload()
        if hmac_secret:
            secret_values["hmac_secret"] = hmac_secret
        secrets_changed = True
    if value.hmac_secret:
        secret_values["hmac_secret"] = value.hmac_secret
        secrets_changed = True
    # Authentication replacement rebuilds the dictionary; the encrypted
    # destination is invariant and must survive every credential operation.
    secret_values["url"] = destination
    encrypted = (
        encrypt_json(secret_values)
        if secrets_changed
        else existing["secrets"] if existing else None
    )

    if channel_id:
        row = await postgres.fetchrow(
            f"""UPDATE notification_channels
                SET uid=$3, name=$4, enabled=$5, config=$6, secrets=$7,
                    health_status=CASE WHEN config<>$6
                                            OR secrets IS DISTINCT FROM $7
                                            OR enabled<>$5
                                       THEN 'unknown' ELSE health_status END,
                    health_message=CASE WHEN config<>$6
                                             OR secrets IS DISTINCT FROM $7
                                             OR enabled<>$5
                                        THEN NULL ELSE health_message END,
                    updated_at=now()
                WHERE org_id=$1 AND id=$2
                RETURNING {_CHANNEL_COLUMNS}""",
            org_id,
            channel_id,
            value.uid,
            value.name,
            value.enabled,
            value.config_payload(existing["config"] if existing else None),
            encrypted,
        )
    else:
        row = await postgres.fetchrow(
            f"""INSERT INTO notification_channels
                (org_id,uid,name,enabled,config,secrets)
                VALUES ($1,$2,$3,$4,$5,$6)
                RETURNING {_CHANNEL_COLUMNS}""",
            org_id,
            value.uid,
            value.name,
            value.enabled,
            value.config_payload(existing["config"] if existing else None),
            encrypted,
        )
    return _channel_public(row)


async def delete_channel(org_id: str, channel_id: str) -> bool:
    result = await postgres.execute(
        "DELETE FROM notification_channels WHERE org_id=$1 AND id=$2",
        org_id,
        channel_id,
    )
    return result.endswith("1")


async def record_channel_health(channel_id: str, result) -> None:
    await postgres.execute(
        """UPDATE notification_channels
           SET health_status=$2, health_message=$3, last_checked_at=now(),
               last_latency_ms=$4
           WHERE id=$1""",
        channel_id,
        "healthy" if result.ok else "unhealthy",
        result.message[:1000],
        result.latency_ms,
    )


def _route_public(row) -> RoutePublic:
    return RoutePublic.model_validate(
        {
            "id": str(row["id"]),
            "name": row["name"],
            "enabled": row["enabled"],
            "priority": row["priority"],
            "matchers": list(row["matchers"] or []),
            "channel_ids": [str(item) for item in row["channel_ids"]],
            "continue": row["continue"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    )


async def list_routes(org_id: str) -> list[RoutePublic]:
    rows = await postgres.fetch(
        """SELECT r.*, COALESCE(array_agg(rc.channel_id)
                   FILTER (WHERE rc.channel_id IS NOT NULL), '{}') AS channel_ids
           FROM alert_routes r
           LEFT JOIN alert_route_channels rc ON rc.route_id=r.id
           WHERE r.org_id=$1
           GROUP BY r.id
           ORDER BY r.priority, r.created_at""",
        org_id,
    )
    return [_route_public(row) for row in rows]


async def save_route(
    org_id: str, value: RouteInput, route_id: str | None = None
) -> RoutePublic:
    async with postgres.acquire() as connection:
        async with connection.transaction():
            count = await connection.fetchval(
                "SELECT count(*) FROM notification_channels "
                "WHERE org_id=$1 AND id=ANY($2::uuid[])",
                org_id,
                value.channel_ids,
            )
            if count != len(set(value.channel_ids)):
                raise ValueError("One or more channels do not belong to this organisation.")
            matcher_payload = [matcher.model_dump() for matcher in value.matchers]
            if route_id:
                row = await connection.fetchrow(
                    """UPDATE alert_routes
                       SET name=$3, enabled=$4, priority=$5, matchers=$6,
                           continue=$7, updated_at=now()
                       WHERE org_id=$1 AND id=$2 RETURNING *""",
                    org_id,
                    route_id,
                    value.name,
                    value.enabled,
                    value.priority,
                    matcher_payload,
                    value.continue_,
                )
                if row is None:
                    raise KeyError(route_id)
                await connection.execute(
                    "DELETE FROM alert_route_channels WHERE route_id=$1", route_id
                )
            else:
                row = await connection.fetchrow(
                    """INSERT INTO alert_routes
                       (org_id,name,enabled,priority,matchers,continue)
                       VALUES ($1,$2,$3,$4,$5,$6) RETURNING *""",
                    org_id,
                    value.name,
                    value.enabled,
                    value.priority,
                    matcher_payload,
                    value.continue_,
                )
                route_id = str(row["id"])
            await connection.executemany(
                "INSERT INTO alert_route_channels (route_id,channel_id) VALUES ($1,$2)",
                [(route_id, channel_id) for channel_id in set(value.channel_ids)],
            )
    return _route_public({**dict(row), "channel_ids": value.channel_ids})


async def delete_route(org_id: str, route_id: str) -> bool:
    result = await postgres.execute(
        "DELETE FROM alert_routes WHERE org_id=$1 AND id=$2", org_id, route_id
    )
    return result.endswith("1")


def _fingerprint(alert: dict) -> str:
    if alert.get("fingerprint"):
        return str(alert["fingerprint"])
    labels = json.dumps(alert.get("labels") or {}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(labels.encode()).hexdigest()


def _timestamp(value):
    if not value or str(value).startswith("0001-"):
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


async def ingest_alertmanager(org_id: str, payload: dict) -> tuple[str, int]:
    labels = dict(payload.get("commonLabels") or {})
    annotations = dict(payload.get("commonAnnotations") or {})
    dedupe_key = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    async with postgres.acquire() as connection:
        async with connection.transaction():
            # Alertmanager retries a webhook when it does not observe our 202.
            # Serialize identical payloads and suppress only a short transport
            # retry window; normal Alertmanager repeat notifications still pass.
            await connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                dedupe_key,
            )
            existing_batch = await connection.fetchval(
                """SELECT id FROM alert_batches
                   WHERE org_id=$1 AND dedupe_key=$2
                     AND received_at > now() - interval '5 minutes'
                   ORDER BY received_at DESC LIMIT 1""",
                org_id,
                dedupe_key,
            )
            if existing_batch is not None:
                return str(existing_batch), 0
            batch_id = await connection.fetchval(
                """INSERT INTO alert_batches
                   (org_id,status,receiver,group_key,labels,annotations,payload,dedupe_key)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id""",
                org_id,
                payload.get("status", "firing"),
                payload.get("receiver"),
                payload.get("groupKey"),
                labels,
                annotations,
                payload,
                dedupe_key,
            )
            for alert in payload.get("alerts") or []:
                state = alert.get("status") or payload.get("status", "firing")
                await connection.execute(
                    """INSERT INTO managed_alerts
                       (org_id,fingerprint,state,labels,annotations,starts_at,ends_at,generator_url)
                       VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
                       ON CONFLICT (org_id,fingerprint) DO UPDATE
                       SET state=EXCLUDED.state, labels=EXCLUDED.labels,
                           annotations=EXCLUDED.annotations, starts_at=EXCLUDED.starts_at,
                           ends_at=EXCLUDED.ends_at, generator_url=EXCLUDED.generator_url,
                           last_seen_at=now()""",
                    org_id,
                    _fingerprint(alert),
                    state,
                    alert.get("labels") or {},
                    alert.get("annotations") or {},
                    _timestamp(alert.get("startsAt")),
                    _timestamp(alert.get("endsAt")),
                    alert.get("generatorURL") or None,
                )

            rows = await connection.fetch(
                """SELECT r.*, array_agg(rc.channel_id) AS channel_ids
                   FROM alert_routes r
                   JOIN alert_route_channels rc ON rc.route_id=r.id
                   JOIN notification_channels c ON c.id=rc.channel_id AND c.enabled
                   WHERE r.org_id=$1 AND r.enabled
                   GROUP BY r.id ORDER BY r.priority, r.created_at""",
                org_id,
            )
            queued = 0
            routing_labels = [labels] + [
                dict(alert.get("labels") or {})
                for alert in payload.get("alerts") or []
            ]
            for route in rows:
                if not any(
                    route_matches(list(route["matchers"] or []), candidate)
                    for candidate in routing_labels
                ):
                    continue
                for channel_id in route["channel_ids"]:
                    inserted = await connection.execute(
                        """INSERT INTO notification_deliveries
                           (org_id,batch_id,route_id,channel_id)
                           VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING""",
                        org_id,
                        batch_id,
                        route["id"],
                        channel_id,
                    )
                    if inserted.endswith("1"):
                        queued += 1
                if not route["continue"]:
                    break
    return str(batch_id), queued


async def claim_delivery() -> dict[str, Any] | None:
    async with postgres.acquire() as connection:
        async with connection.transaction():
            row = await connection.fetchrow(
                """SELECT d.id
                   FROM notification_deliveries d
                   JOIN notification_channels c ON c.id=d.channel_id AND c.enabled
                   WHERE (d.status IN ('queued','retrying') AND d.next_attempt_at<=now())
                      OR (d.status='attempting' AND d.updated_at < now() - interval '2 minutes')
                   ORDER BY d.next_attempt_at, d.created_at
                   FOR UPDATE OF d SKIP LOCKED LIMIT 1"""
            )
            if row is None:
                return None
            delivery = await connection.fetchrow(
                """UPDATE notification_deliveries d
                   SET status='attempting', updated_at=now()
                   WHERE d.id=$1
                   RETURNING d.*""",
                row["id"],
            )
            channel = await connection.fetchrow(
                f"SELECT {_CHANNEL_COLUMNS} FROM notification_channels WHERE id=$1",
                delivery["channel_id"],
            )
            batch = await connection.fetchrow(
                "SELECT payload FROM alert_batches WHERE id=$1", delivery["batch_id"]
            )
    return {
        "delivery": dict(delivery),
        "channel": _channel_internal(channel),
        "payload": dict(batch["payload"]),
    }


async def finish_delivery(delivery: dict, channel: dict, result) -> str:
    attempt = int(delivery["attempt"]) + 1
    max_retries = int(channel["config"].get("max_retries", 2))
    retry = result.retryable and attempt <= max_retries
    status = "delivered" if result.ok else "retrying" if retry else "failed"
    backoff = float(channel["config"].get("retry_backoff_s", 1)) * (2 ** max(attempt - 1, 0))
    async with postgres.acquire() as connection:
        async with connection.transaction():
            await connection.execute(
                """UPDATE notification_deliveries
                   SET status=$2, attempt=$3, response_status=$4,
                       response_excerpt=$5, error=$6, latency_ms=$7,
                       next_attempt_at=CASE WHEN $2='retrying'
                           THEN now() + make_interval(secs => $8) ELSE next_attempt_at END,
                       delivered_at=CASE WHEN $2='delivered' THEN now() ELSE delivered_at END,
                       updated_at=now()
                   WHERE id=$1""",
                delivery["id"],
                status,
                attempt,
                result.http_status,
                result.response_excerpt,
                None if result.ok else result.message,
                result.latency_ms,
                backoff,
            )
            await connection.execute(
                """INSERT INTO notification_delivery_attempts
                   (delivery_id,attempt,response_status,response_excerpt,error,latency_ms)
                   VALUES ($1,$2,$3,$4,$5,$6)""",
                delivery["id"],
                attempt,
                result.http_status,
                result.response_excerpt,
                None if result.ok else result.message,
                result.latency_ms,
            )
    return status


async def list_deliveries(org_id: str, limit: int = 100) -> list[dict]:
    rows = await postgres.fetch(
        """SELECT d.id, d.status, d.attempt, d.response_status, d.error,
                  d.latency_ms, d.created_at, d.delivered_at,
                  c.name AS channel, c.uid AS channel_uid,
                  r.name AS route, b.status AS alert_status, b.labels
           FROM notification_deliveries d
           JOIN notification_channels c ON c.id=d.channel_id
           LEFT JOIN alert_routes r ON r.id=d.route_id
           JOIN alert_batches b ON b.id=d.batch_id
           WHERE d.org_id=$1
           ORDER BY d.created_at DESC LIMIT $2""",
        org_id,
        min(limit, 500),
    )
    return [
        {
            **dict(row),
            "id": str(row["id"]),
            "labels": dict(row["labels"] or {}),
        }
        for row in rows
    ]
