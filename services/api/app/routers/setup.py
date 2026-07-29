from __future__ import annotations

from fastapi import APIRouter, Depends

from ..auth.rbac import Principal, require, require_mfa
from ..config import settings
from ..db import postgres
from ..model_provider.store import get_public_provider

router = APIRouter()


async def _setup_admin(
    principal: Principal = Depends(require("admin:datasources", "admin")),
) -> Principal:
    return require_mfa(principal)


@router.get("/admin/setup")
async def setup_status(principal: Principal = Depends(_setup_admin)) -> dict:
    connections = await postgres.fetch(
        """SELECT kind, count(*) AS total,
                  count(*) FILTER (WHERE enabled) AS enabled,
                  count(*) FILTER (WHERE enabled AND health_status='healthy') AS healthy
           FROM datasources
           WHERE org_id=$1
           GROUP BY kind ORDER BY kind""",
        principal.org_id,
    )
    provider = await get_public_provider(principal.org_id)
    channels = await postgres.fetchval(
        "SELECT count(*) FROM notification_channels WHERE org_id=$1 AND enabled",
        principal.org_id,
    )
    routes = await postgres.fetchval(
        "SELECT count(*) FROM alert_routes WHERE org_id=$1 AND enabled",
        principal.org_id,
    )
    servers = await postgres.fetchval(
        "SELECT count(*) FROM fleet_servers WHERE org_id=$1 AND enabled",
        principal.org_id,
    )
    by_kind = {
        row["kind"]: {
            "total": row["total"],
            "enabled": row["enabled"],
            "healthy": row["healthy"],
        }
        for row in connections
    }
    required_kinds = ("prometheus", "loki", "tempo", "alertmanager")
    return {
        "ready": all(by_kind.get(kind, {}).get("enabled", 0) for kind in required_kinds),
        "steps": {
            "owner": True,
            "model_provider": bool(
                provider and provider.enabled and provider.api_key_configured
            ),
            "prometheus": bool(by_kind.get("prometheus", {}).get("enabled", 0)),
            "loki": bool(by_kind.get("loki", {}).get("enabled", 0)),
            "tempo": bool(by_kind.get("tempo", {}).get("enabled", 0)),
            "alertmanager": bool(
                by_kind.get("alertmanager", {}).get("enabled", 0)
            ),
            "alert_webhook": bool(settings.alert_webhook_token),
            "notification_channel": bool(channels),
            "alert_route": bool(routes),
            "server": bool(servers),
        },
        "connections": by_kind,
        "model": provider.model if provider else None,
        "notification_channels": channels,
        "alert_routes": routes,
        "servers": servers,
        "target_runtime": {
            "compose_directory": "deploy/target-runtime",
            "metrics_path": "/api/v1/write",
            "logs_path": "/loki/api/v1/push",
            "otlp_protocol": "http/protobuf",
        },
    }
