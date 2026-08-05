from __future__ import annotations

import hashlib
import hmac
import json
import re
import ssl
from time import perf_counter
from typing import Any

import httpx

from ..connections.probes import build_headers
from ..security.outbound import OutboundPolicyError, validate_outbound_target
from .models import DeliveryResult

_TOKEN = re.compile(
    r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)(?:\s*\|\s*(json|text))?\s*\}\}"
)
_MAX_RESPONSE = 512
_MAX_BODY = 2 * 1024 * 1024


def _resolve(payload: dict, path: str):
    value: Any = payload
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return None
    return value


def render_template(template: str, payload: dict) -> str:
    """Render a deliberately tiny, non-executable template language."""

    # Validate the template source rather than the rendered JSON. Closing JSON
    # object braces can legitimately appear as ``}}`` after substitution, and
    # payload values containing braces are data, never template expressions.
    unresolved = _TOKEN.sub("", template)
    if "{{" in unresolved:
        raise ValueError("Template contains an unresolved expression.")

    def replacement(match: re.Match[str]) -> str:
        value = _resolve(payload, match.group(1))
        mode = match.group(2) or "text"
        if mode == "json":
            return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        if isinstance(value, (dict, list)):
            return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        return "" if value is None else str(value)

    parts: list[str] = []
    size = 0
    cursor = 0
    for match in _TOKEN.finditer(template):
        pieces = (template[cursor:match.start()], replacement(match))
        for piece in pieces:
            size += len(piece.encode("utf-8"))
            if size > _MAX_BODY:
                raise ValueError("Rendered notification body exceeds 2 MiB.")
            parts.append(piece)
        cursor = match.end()
    tail = template[cursor:]
    size += len(tail.encode("utf-8"))
    if size > _MAX_BODY:
        raise ValueError("Rendered notification body exceeds 2 MiB.")
    parts.append(tail)
    return "".join(parts)


def route_matches(matchers: list[dict], labels: dict[str, str]) -> bool:
    for matcher in matchers:
        actual = str(labels.get(matcher["name"], ""))
        expected = matcher["value"]
        matched = bool(re.fullmatch(expected, actual)) if matcher.get("is_regex") else actual == expected
        if matcher.get("is_equal", True) != matched:
            return False
    return True


def _verify(channel: dict):
    config = channel["config"]
    if not config.get("tls_verify", True):
        return False
    if ca_pem := config.get("ca_pem"):
        return ssl.create_default_context(cadata=ca_pem)
    return True


async def _drain_limited(response: httpx.Response) -> None:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) >= _MAX_RESPONSE:
            break


async def execute_channel(
    channel: dict,
    payload: dict,
    delivery_id: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> DeliveryResult:
    started = perf_counter()
    try:
        url = await validate_outbound_target(
            channel["config"]["url"],
            list(channel["config"].get("allowed_cidrs") or []),
        )
        body = render_template(channel["config"]["body_template"], payload).encode("utf-8")
        # Reuse the same auth/header implementation as managed connections.
        auth_shape = {
            "settings": {"headers": channel["config"].get("headers", {})},
            "secret_values": channel.get("secret_values", {}),
        }
        headers = build_headers(auth_shape)
        headers["Content-Type"] = channel["config"].get("content_type", "application/json")
        headers["Idempotency-Key"] = delivery_id
        headers["X-SREAgent-Delivery"] = delivery_id
        if secret := channel.get("secret_values", {}).get("hmac_secret"):
            signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            headers["X-SREAgent-Signature"] = f"sha256={signature}"

        timeout = float(channel["config"].get("timeout_s", 10))
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 5)),
            verify=_verify(channel),
            follow_redirects=False,
            transport=transport,
        ) as client:
            async with client.stream(
                channel["config"].get("method", "POST"),
                url,
                headers=headers,
                content=body,
            ) as response:
                # Consume a bounded amount so connections can close cleanly,
                # but never persist a remote body that might echo credentials.
                await _drain_limited(response)
                excerpt = None
                latency = round((perf_counter() - started) * 1000)
                success = response.status_code in channel["config"].get(
                    "success_codes", [200, 201, 202, 204]
                )
                if success:
                    return DeliveryResult(
                        ok=True,
                        status="delivered",
                        message=f"Delivered with HTTP {response.status_code}.",
                        latency_ms=latency,
                        http_status=response.status_code,
                        response_excerpt=excerpt,
                    )
                retryable = response.status_code == 429 or response.status_code >= 500
                return DeliveryResult(
                    ok=False,
                    status="retrying" if retryable else "failed",
                    message=f"Destination returned HTTP {response.status_code}.",
                    latency_ms=latency,
                    http_status=response.status_code,
                    response_excerpt=excerpt,
                    retryable=retryable,
                )
    except (OutboundPolicyError, ValueError, ssl.SSLError) as exc:
        message, retryable = str(exc), False
    except (httpx.TimeoutException, httpx.ConnectError):
        message, retryable = "Destination was unreachable or timed out.", True
    except httpx.HTTPError as exc:
        message, retryable = f"HTTP client error: {type(exc).__name__}.", True
    return DeliveryResult(
        ok=False,
        status="retrying" if retryable else "failed",
        message=message[:1000],
        latency_ms=round((perf_counter() - started) * 1000),
        retryable=retryable,
    )


def sample_alertmanager_payload() -> dict:
    return {
        "version": "4",
        "status": "firing",
        "receiver": "sreagent-test",
        "groupKey": "{}:{alertname=\"SREAgentDeliveryTest\"}",
        "externalURL": "https://alertmanager.example",
        "commonLabels": {
            "alertname": "SREAgentDeliveryTest",
            "severity": "info",
            "service": "sreagent",
            "environment": "test",
        },
        "commonAnnotations": {
            "summary": "SREAgent notification-channel test",
            "description": "This test was requested by an administrator.",
        },
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "SREAgentDeliveryTest",
                    "severity": "info",
                    "service": "sreagent",
                },
                "annotations": {"summary": "Notification test"},
                "startsAt": "2026-01-01T00:00:00Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "",
                "fingerprint": "sreagent-test",
            }
        ],
    }
