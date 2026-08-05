from __future__ import annotations

import base64
import json
import ssl
from datetime import datetime, timezone
from time import perf_counter
from typing import Any

import httpx

from ..security.outbound import OutboundPolicyError, validate_outbound_target
from .models import ProbeResult, validate_headers

_MAX_PROBE_BODY = 64 * 1024
_PROBES = {
    "prometheus": ("/api/v1/status/buildinfo", "json"),
    "loki": ("/ready", "text"),
    "tempo": ("/ready", "text"),
    "alertmanager": ("/-/ready", "text"),
    "clickhouse": ("/ping", "text"),
    "grafana": ("/api/health", "json"),
}


def build_headers(connection: dict[str, Any]) -> dict[str, str]:
    settings = connection.get("settings") or {}
    secrets = connection.get("secret_values") or {}
    headers = validate_headers(dict(settings.get("headers") or {}))
    auth_type = secrets.get("auth_type", "none")
    if auth_type == "basic":
        value = f"{secrets.get('basic_user', '')}:{secrets.get('basic_password', '')}"
        headers["Authorization"] = "Basic " + base64.b64encode(value.encode()).decode()
    elif auth_type == "bearer":
        headers["Authorization"] = f"Bearer {secrets.get('bearer_token', '')}"
    elif auth_type == "custom_headers":
        headers.update(validate_headers(dict(secrets.get("secret_headers") or {}), secret=True))
    if tenant := settings.get("multi_tenant_header"):
        headers["X-Scope-OrgID"] = tenant
    headers.setdefault("Accept", "application/json, text/plain;q=0.9")
    headers.setdefault("User-Agent", "SREAgent/0.2 connection-probe")
    return headers


def tls_context(connection: dict[str, Any]):
    settings = connection.get("settings") or {}
    if not settings.get("tls_verify", True):
        return False
    if ca_pem := settings.get("ca_pem"):
        return ssl.create_default_context(cadata=ca_pem)
    return True


async def _read_limited(response: httpx.Response) -> bytes:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > _MAX_PROBE_BODY:
            raise ValueError("Probe response exceeded 64 KiB.")
    return bytes(body)


def _version(kind: str, body: bytes, response: httpx.Response) -> str | None:
    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError:
        data = {}
    if kind == "prometheus":
        return data.get("data", {}).get("version")
    if kind == "grafana":
        return data.get("version")
    if kind == "loki":
        return data.get("version")
    return response.headers.get("X-Server-Version")


async def probe_connection(
    connection: dict[str, Any], *, transport: httpx.AsyncBaseTransport | None = None
) -> ProbeResult:
    checked_at = datetime.now(timezone.utc)
    started = perf_counter()
    try:
        settings = connection.get("settings") or {}
        base = await validate_outbound_target(
            connection["url"], list(settings.get("allowed_cidrs") or [])
        )
        path, _format = _PROBES[connection["kind"]]
        timeout = float(settings.get("timeout_s", 10))
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 5)),
            verify=tls_context(connection),
            follow_redirects=False,
            transport=transport,
        ) as client:
            async with client.stream(
                "GET", f"{base}{path}", headers=build_headers(connection)
            ) as response:
                body = await _read_limited(response)
                latency = round((perf_counter() - started) * 1000)
                if 300 <= response.status_code < 400:
                    return ProbeResult(
                        ok=False,
                        status="unhealthy",
                        message="Redirects are blocked; store the final service URL.",
                        latency_ms=latency,
                        http_status=response.status_code,
                        checked_at=checked_at,
                    )
                if response.status_code < 200 or response.status_code >= 300:
                    return ProbeResult(
                        ok=False,
                        status="unhealthy",
                        message=f"Health endpoint returned HTTP {response.status_code}.",
                        latency_ms=latency,
                        http_status=response.status_code,
                        checked_at=checked_at,
                    )
                return ProbeResult(
                    ok=True,
                    status="healthy",
                    message=f"{connection['kind']} is reachable.",
                    latency_ms=latency,
                    http_status=response.status_code,
                    version=_version(connection["kind"], body, response),
                    checked_at=checked_at,
                )
    except (OutboundPolicyError, ValueError, ssl.SSLError) as exc:
        message = str(exc)
    except httpx.TimeoutException:
        message = "Connection timed out."
    except httpx.ConnectError:
        message = "Connection failed; check URL, DNS, firewall, and container routing."
    except httpx.HTTPError as exc:
        message = f"HTTP client error: {type(exc).__name__}."
    return ProbeResult(
        ok=False,
        status="unhealthy",
        message=message[:1000],
        latency_ms=round((perf_counter() - started) * 1000),
        checked_at=checked_at,
    )
