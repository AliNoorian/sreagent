from __future__ import annotations

import hashlib
import math
import os
from datetime import datetime, timedelta, timezone

from ..auth.rbac import new_token
from ..db import postgres
from .models import (
    AgentPublic,
    FleetHeartbeat,
    FleetHistory,
    FleetHistoryPoint,
    FleetHistorySeries,
    FleetSnapshot,
    FleetSummary,
    ServerEnrollment,
    ServerInput,
    ServerPublic,
)

SERVER_COLUMNS = """
id, org_id, uid, name, hostname, address, environment, site, description,
os_name, os_version, architecture, cpu_cores, memory_bytes, labels, enabled,
health_status, health_message, token_prefix, last_heartbeat_at,
created_at, updated_at
"""
AGENT_COLUMNS = """
id, server_id, uid, name, kind, version, endpoint, capabilities, metadata,
enabled, health_status, health_message, last_seen_at, created_at, updated_at
"""


def stale_after_seconds() -> int:
    try:
        raw = int(os.getenv("SREAGENT_FLEET_STALE_AFTER_S", "120"))
    except ValueError:
        raw = 120
    return max(60, min(raw, 3600))


def history_retention_days() -> int:
    try:
        raw = int(os.getenv("SREAGENT_FLEET_HISTORY_RETENTION_DAYS", "30"))
    except ValueError:
        raw = 30
    return max(1, min(raw, 365))


def effective_status(
    stored: str,
    last_seen: datetime | None,
    enabled: bool,
    now: datetime,
    stale_seconds: int,
) -> str:
    if not enabled:
        return "disabled"
    if stored == "offline":
        return "offline"
    if last_seen is None:
        return "unknown"
    age = (now - last_seen).total_seconds()
    if age > stale_seconds:
        return "offline"
    return stored


def _agent_public(row, now: datetime, stale_seconds: int) -> AgentPublic:
    status = effective_status(
        row["health_status"],
        row["last_seen_at"],
        row["enabled"],
        now,
        stale_seconds,
    )
    message = row["health_message"]
    if status == "offline":
        message = f"No agent heartbeat received within {stale_seconds} seconds."
    elif status == "unknown":
        message = "Awaiting the first agent heartbeat."
    return AgentPublic(
        id=str(row["id"]),
        uid=row["uid"],
        name=row["name"],
        kind=row["kind"],
        version=row["version"],
        endpoint=row["endpoint"],
        capabilities=list(row["capabilities"] or []),
        metadata=dict(row["metadata"] or {}),
        enabled=row["enabled"],
        status=status,
        message=message,
        last_seen_at=row["last_seen_at"],
    )


def _server_public(
    row, agents: list[AgentPublic], now: datetime, stale_seconds: int
) -> ServerPublic:
    status = effective_status(
        row["health_status"],
        row["last_heartbeat_at"],
        row["enabled"],
        now,
        stale_seconds,
    )
    message = row["health_message"]
    if status == "offline":
        message = f"No server heartbeat received within {stale_seconds} seconds."
    elif status == "unknown":
        message = "Awaiting the first server heartbeat."
    elif status == "healthy":
        agent_states = {
            agent.status for agent in agents if agent.status != "disabled"
        }
        if agent_states & {"unhealthy", "offline"}:
            status = "degraded"
            message = "One or more registered agents are unhealthy or offline."
        elif "degraded" in agent_states or "unknown" in agent_states:
            status = "degraded"
            message = "One or more registered agents need attention or a first heartbeat."
    return ServerPublic(
        id=str(row["id"]),
        uid=row["uid"],
        name=row["name"],
        hostname=row["hostname"],
        address=row["address"],
        environment=row["environment"],
        site=row["site"],
        description=row["description"],
        os_name=row["os_name"],
        os_version=row["os_version"],
        architecture=row["architecture"],
        cpu_cores=row["cpu_cores"],
        memory_bytes=row["memory_bytes"],
        labels=dict(row["labels"] or {}),
        enabled=row["enabled"],
        status=status,
        message=message,
        last_heartbeat_at=row["last_heartbeat_at"],
        agents=agents,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def fleet_snapshot(org_id: str) -> FleetSnapshot:
    now = datetime.now(timezone.utc)
    stale_seconds = stale_after_seconds()
    server_rows = await postgres.fetch(
        f"SELECT {SERVER_COLUMNS} FROM fleet_servers "
        "WHERE org_id=$1 ORDER BY environment, site, name",
        org_id,
    )
    server_ids = [row["id"] for row in server_rows]
    agent_rows = await postgres.fetch(
        f"""SELECT {AGENT_COLUMNS}
            FROM fleet_agents
            WHERE server_id IN (
                SELECT id FROM fleet_servers WHERE org_id=$1
            )
            ORDER BY name""",
        org_id,
    )
    by_server: dict[str, list[AgentPublic]] = {
        str(server_id): [] for server_id in server_ids
    }
    for row in agent_rows:
        by_server[str(row["server_id"])].append(
            _agent_public(row, now, stale_seconds)
        )
    servers = [
        _server_public(
            row,
            by_server.get(str(row["id"]), []),
            now,
            stale_seconds,
        )
        for row in server_rows
    ]
    agents = [agent for server in servers for agent in server.agents]
    healthy_servers = sum(server.status == "healthy" for server in servers)
    offline_servers = sum(server.status == "offline" for server in servers)
    healthy_agents = sum(agent.status == "healthy" for agent in agents)
    active_servers = [server for server in servers if server.status != "disabled"]
    active_agents = [agent for agent in agents if agent.status != "disabled"]
    denominator = len(active_servers) + len(active_agents)
    healthy = sum(item.status == "healthy" for item in [*active_servers, *active_agents])
    summary = FleetSummary(
        servers=len(servers),
        healthy_servers=healthy_servers,
        attention_servers=sum(
            server.status in {"unknown", "degraded", "unhealthy"}
            for server in servers
        ),
        offline_servers=offline_servers,
        agents=len(agents),
        healthy_agents=healthy_agents,
        attention_agents=sum(
            agent.status in {"unknown", "degraded", "unhealthy", "offline"}
            for agent in agents
        ),
        health_percent=round((healthy / denominator) * 100) if denominator else 0,
    )
    return FleetSnapshot(
        generated_at=now,
        stale_after_seconds=stale_seconds,
        summary=summary,
        servers=servers,
    )


async def fleet_history(
    org_id: str,
    from_time: datetime,
    to_time: datetime,
    max_points: int = 240,
) -> FleetHistory:
    if from_time.tzinfo is None or to_time.tzinfo is None:
        raise ValueError("Fleet history timestamps must include a timezone.")
    start = from_time.astimezone(timezone.utc)
    end = min(to_time.astimezone(timezone.utc), datetime.now(timezone.utc))
    if end <= start:
        raise ValueError("Fleet history end must be after its start.")
    retention_days = history_retention_days()
    if end - start > timedelta(days=retention_days):
        raise ValueError(
            f"Fleet history ranges cannot exceed the {retention_days}-day retention."
        )
    max_points = max(30, min(max_points, 500))
    resolution = max(1, math.ceil((end - start).total_seconds() / max_points))
    rows = await postgres.fetch(
        """WITH bucketed AS (
               SELECT h.server_id, h.observed_at, h.server_status,
                      h.server_message, h.agents,
                      s.uid AS server_uid, s.name AS server_name,
                          floor(
                              extract(epoch FROM (h.observed_at - $2::timestamptz))
                          / $4::bigint
                      )::bigint AS time_bucket
               FROM fleet_heartbeat_history h
               JOIN fleet_servers s ON s.id=h.server_id
               WHERE h.org_id=$1
                 AND h.observed_at >= $2
                 AND h.observed_at <= $3
           ),
           ranked AS (
               SELECT *,
                      row_number() OVER (
                          PARTITION BY server_id, time_bucket
                          ORDER BY observed_at DESC
                      ) AS bucket_rank
               FROM bucketed
           )
           SELECT server_id, observed_at, server_status, server_message,
                  agents, server_uid, server_name
           FROM ranked
           WHERE bucket_rank=1
           ORDER BY observed_at, server_uid""",
        org_id,
        start,
        end,
        resolution,
    )
    series: dict[tuple[str, str], FleetHistorySeries] = {}
    for row in rows:
        server_id = str(row["server_id"])
        server_key = ("server", server_id)
        if server_key not in series:
            series[server_key] = FleetHistorySeries(
                entity_type="server",
                entity_id=server_id,
                uid=row["server_uid"],
                name=row["server_name"],
                server_id=server_id,
                server_uid=row["server_uid"],
            )
        series[server_key].points.append(
            FleetHistoryPoint(
                at=row["observed_at"],
                status=row["server_status"],
                message=row["server_message"],
            )
        )
        for agent in row["agents"] or []:
            agent_id = str(agent["id"])
            agent_key = ("agent", agent_id)
            if agent_key not in series:
                series[agent_key] = FleetHistorySeries(
                    entity_type="agent",
                    entity_id=agent_id,
                    uid=agent["uid"],
                    name=agent["name"],
                    server_id=server_id,
                    server_uid=row["server_uid"],
                )
            series[agent_key].points.append(
                FleetHistoryPoint(
                    at=row["observed_at"],
                    status=agent["status"],
                    message=agent.get("message"),
                )
            )
    return FleetHistory(
        generated_at=datetime.now(timezone.utc),
        from_time=start,
        to_time=end,
        resolution_seconds=resolution,
        retention_days=retention_days,
        series=list(series.values()),
    )


async def create_server(
    org_id: str, actor_id: str, value: ServerInput
) -> ServerEnrollment:
    raw_token, token_hash = new_token("sre_fleet")
    prefix = raw_token[:18]
    async with postgres.acquire() as connection:
        async with connection.transaction():
            server = await connection.fetchrow(
                f"""INSERT INTO fleet_servers (
                       org_id, uid, name, hostname, address, environment, site,
                       description, os_name, os_version, architecture, cpu_cores,
                       memory_bytes, labels, enrollment_token_hash, token_prefix,
                       created_by
                   ) VALUES (
                       $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17
                   ) RETURNING {SERVER_COLUMNS}""",
                org_id,
                value.uid,
                value.name,
                value.hostname,
                value.address,
                value.environment,
                value.site,
                value.description,
                value.os_name,
                value.os_version,
                value.architecture,
                value.cpu_cores,
                value.memory_bytes,
                value.labels,
                token_hash,
                prefix,
                actor_id,
            )
            for agent in value.agents:
                await connection.execute(
                    """INSERT INTO fleet_agents (
                           server_id, uid, name, kind, version, endpoint,
                           capabilities, metadata, enabled
                       ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                    server["id"],
                    agent.uid,
                    agent.name,
                    agent.kind,
                    agent.version,
                    agent.endpoint,
                    agent.capabilities,
                    agent.metadata,
                    agent.enabled,
                )
    snapshot = await fleet_snapshot(org_id)
    public = next(item for item in snapshot.servers if item.id == str(server["id"]))
    return ServerEnrollment(server=public, enrollment_token=raw_token)


async def rotate_enrollment_token(
    org_id: str, server_id: str
) -> ServerEnrollment | None:
    raw_token, token_hash = new_token("sre_fleet")
    row = await postgres.fetchrow(
        f"""UPDATE fleet_servers
            SET enrollment_token_hash=$3, token_prefix=$4, updated_at=now()
            WHERE org_id=$1 AND id=$2
            RETURNING {SERVER_COLUMNS}""",
        org_id,
        server_id,
        token_hash,
        raw_token[:18],
    )
    if row is None:
        return None
    snapshot = await fleet_snapshot(org_id)
    public = next(item for item in snapshot.servers if item.id == str(row["id"]))
    return ServerEnrollment(server=public, enrollment_token=raw_token)


async def record_heartbeat(raw_token: str, value: FleetHeartbeat) -> tuple[str, str]:
    token_hash = hashlib.sha256(raw_token.encode()).digest()
    async with postgres.acquire() as connection:
        async with connection.transaction():
            observed_at = datetime.now(timezone.utc)
            server = await connection.fetchrow(
                """SELECT id, org_id, enabled
                   FROM fleet_servers
                   WHERE enrollment_token_hash=$1
                   FOR UPDATE""",
                token_hash,
            )
            if server is None:
                raise KeyError("token")
            if not server["enabled"]:
                raise PermissionError("disabled")

            reported = {agent.uid for agent in value.agents}
            server_status = value.status
            if any(agent.status == "unhealthy" for agent in value.agents):
                server_status = (
                    "unhealthy" if value.status == "unhealthy" else "degraded"
                )
            elif any(agent.status == "degraded" for agent in value.agents):
                server_status = "degraded"

            await connection.execute(
                """UPDATE fleet_servers
                   SET hostname=COALESCE($2,hostname),
                       address=COALESCE($3,address),
                       os_name=COALESCE($4,os_name),
                       os_version=COALESCE($5,os_version),
                       architecture=COALESCE($6,architecture),
                       cpu_cores=COALESCE($7,cpu_cores),
                       memory_bytes=COALESCE($8,memory_bytes),
                       health_status=$9,
                       health_message=$10,
                       last_heartbeat_at=$11,
                       updated_at=$11
                   WHERE id=$1""",
                server["id"],
                value.hostname,
                value.address,
                value.os_name,
                value.os_version,
                value.architecture,
                value.cpu_cores,
                value.memory_bytes,
                server_status,
                value.message,
                observed_at,
            )
            for agent in value.agents:
                await connection.execute(
                    """INSERT INTO fleet_agents (
                           server_id, uid, name, kind, version, endpoint,
                           capabilities, metadata, health_status, health_message,
                           last_seen_at
                       ) VALUES (
                           $1,$2,COALESCE($3,$2),COALESCE($4,'agent'),$5,$6,
                           $7,$8,$9,$10,$11
                       )
                       ON CONFLICT (server_id,uid) DO UPDATE
                       SET name=COALESCE($3,fleet_agents.name),
                           kind=COALESCE($4,fleet_agents.kind),
                           version=COALESCE($5,fleet_agents.version),
                           endpoint=COALESCE($6,fleet_agents.endpoint),
                           capabilities=CASE WHEN cardinality($7::text[]) > 0
                                             THEN $7 ELSE fleet_agents.capabilities END,
                           metadata=CASE WHEN $8::jsonb <> '{}'::jsonb
                                         THEN $8 ELSE fleet_agents.metadata END,
                           health_status=$9,
                           health_message=$10,
                           last_seen_at=$11,
                           updated_at=$11""",
                    server["id"],
                    agent.uid,
                    agent.name,
                    agent.kind,
                    agent.version,
                    agent.endpoint,
                    agent.capabilities,
                    agent.metadata,
                    agent.status,
                    agent.message,
                    observed_at,
                )
            await connection.execute(
                """UPDATE fleet_agents
                   SET health_status='offline',
                       health_message='Not reported by the latest heartbeat.',
                       updated_at=now()
                   WHERE server_id=$1 AND enabled
                     AND last_seen_at IS NOT NULL
                     AND NOT (uid=ANY($2::text[]))""",
                server["id"],
                list(reported),
            )
            agent_rows = await connection.fetch(
                """SELECT id, uid, name, kind, enabled, health_status,
                          health_message
                   FROM fleet_agents
                   WHERE server_id=$1
                   ORDER BY name""",
                server["id"],
            )
            history_agents = [
                {
                    "id": str(agent["id"]),
                    "uid": agent["uid"],
                    "name": agent["name"],
                    "kind": agent["kind"],
                    "status": (
                        agent["health_status"] if agent["enabled"] else "disabled"
                    ),
                    "message": agent["health_message"],
                }
                for agent in agent_rows
            ]
            agent_states = {
                agent["status"]
                for agent in history_agents
                if agent["status"] != "disabled"
            }
            history_message = value.message
            if server_status == "healthy":
                if agent_states & {"unhealthy", "offline"}:
                    server_status = "degraded"
                    history_message = (
                        "One or more registered agents are unhealthy or offline."
                    )
                elif agent_states & {"degraded", "unknown"}:
                    server_status = "degraded"
                    history_message = (
                        "One or more registered agents need attention "
                        "or a first heartbeat."
                    )
            await connection.execute(
                """UPDATE fleet_servers
                   SET health_status=$2, health_message=$3, updated_at=$4
                   WHERE id=$1""",
                server["id"],
                server_status,
                history_message,
                observed_at,
            )
            await connection.execute(
                """INSERT INTO fleet_heartbeat_history (
                       org_id, server_id, observed_at, server_status,
                       server_message, agents
                   ) VALUES ($1,$2,$3,$4,$5,$6)""",
                server["org_id"],
                server["id"],
                observed_at,
                server_status,
                history_message,
                history_agents,
            )
            await connection.execute(
                """DELETE FROM fleet_heartbeat_history
                   WHERE org_id=$1 AND observed_at < $2""",
                server["org_id"],
                observed_at - timedelta(days=history_retention_days()),
            )
    return str(server["id"]), str(server["org_id"])
