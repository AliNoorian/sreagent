from __future__ import annotations

import json
import ssl
from typing import Any

import httpx

from ..connections.probes import build_headers, tls_context
from ..security.outbound import OutboundPolicyError, validate_outbound_target

_MAX_BODY = 5 * 1024 * 1024


class AlertmanagerError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


async def request(
    connection: dict[str, Any],
    method: str,
    path: str,
    *,
    params: list[tuple[str, str]] | dict | None = None,
    body: Any = None,
) -> Any:
    timeout = float(connection["settings"].get("timeout_s", 10))
    try:
        base = await validate_outbound_target(
            connection["url"],
            list(connection["settings"].get("allowed_cidrs") or []),
        )
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 5)),
            verify=tls_context(connection),
            follow_redirects=False,
        ) as client:
            async with client.stream(
                method,
                f"{base}{path}",
                params=params,
                json=body,
                headers=build_headers(connection),
            ) as response:
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > _MAX_BODY:
                        raise AlertmanagerError("Alertmanager response exceeded 5 MiB.")
                if 300 <= response.status_code < 400:
                    raise AlertmanagerError(
                        "Alertmanager redirected the request; store its final base URL."
                    )
                if response.status_code < 200 or response.status_code >= 300:
                    detail = f"Alertmanager returned HTTP {response.status_code}."
                    try:
                        parsed = json.loads(data)
                        if isinstance(parsed, dict) and parsed.get("message"):
                            detail += f" {str(parsed['message'])[:300]}"
                    except json.JSONDecodeError:
                        pass
                    raise AlertmanagerError(detail, 502)
                if not data:
                    return None
                return json.loads(data)
    except AlertmanagerError:
        raise
    except (OutboundPolicyError, ValueError, ssl.SSLError) as exc:
        raise AlertmanagerError(str(exc), 422) from exc
    except httpx.TimeoutException as exc:
        raise AlertmanagerError("Alertmanager timed out.") from exc
    except httpx.ConnectError as exc:
        raise AlertmanagerError(
            "Alertmanager is unreachable; check the connection URL and network policy."
        ) from exc
    except json.JSONDecodeError as exc:
        raise AlertmanagerError("Alertmanager returned invalid JSON.") from exc


async def list_alerts(connection: dict, filters: list[str] | None = None):
    params = [("filter", item) for item in (filters or [])]
    return await request(connection, "GET", "/api/v2/alerts", params=params)


async def list_silences(connection: dict):
    return await request(connection, "GET", "/api/v2/silences")


async def create_silence(connection: dict, body: dict):
    return await request(connection, "POST", "/api/v2/silences", body=body)


async def delete_silence(connection: dict, silence_id: str):
    return await request(connection, "DELETE", f"/api/v2/silence/{silence_id}")
