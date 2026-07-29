"""Small target-side heartbeat reporter.

The reporter intentionally does not mount the Docker socket. It probes the
known telemetry agents through their private Compose network endpoints and
sends bounded host facts plus health to the control plane.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import time
from pathlib import Path
from urllib import error, request
from urllib.parse import urlsplit

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("sreagent.fleet_agent")

DEFAULT_PROBES = [
    {
        "uid": "node-exporter",
        "name": "Node Exporter",
        "kind": "metrics",
        "endpoint": "http://node-exporter:9100/metrics",
    },
    {
        "uid": "cadvisor",
        "name": "cAdvisor",
        "kind": "containers",
        "endpoint": "http://cadvisor:8080/healthz",
    },
    {
        "uid": "alloy",
        "name": "Grafana Alloy",
        "kind": "collector",
        "endpoint": "http://alloy:12345/-/ready",
    },
]
UID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,62}$")


def _bounded_interval() -> int:
    try:
        value = int(os.getenv("SREAGENT_HEARTBEAT_INTERVAL_S", "30"))
    except ValueError:
        value = 30
    return max(15, min(value, 300))


def _probes() -> list[dict]:
    raw = os.getenv("SREAGENT_AGENT_PROBES", "").strip()
    if not raw:
        return DEFAULT_PROBES
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("SREAGENT_AGENT_PROBES must contain valid JSON.") from exc
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError("SREAGENT_AGENT_PROBES must be an array of at most 64 probes.")
    probes = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Every agent probe must be an object.")
        required = ("uid", "name", "kind", "endpoint")
        if any(
            not isinstance(item.get(key), str) or not item[key].strip()
            for key in required
        ):
            raise ValueError(
                "Every agent probe requires uid, name, kind, and endpoint."
            )
        if not UID_PATTERN.fullmatch(item["uid"].strip()):
            raise ValueError(
                "Agent probe UIDs must use 2–63 lowercase letters, numbers, "
                "underscore, or hyphen, starting with a letter."
            )
        if len(item["name"].strip()) > 120 or len(item["kind"].strip()) > 80:
            raise ValueError("Agent probe names or kinds exceed the allowed length.")
        if len(item["endpoint"].strip()) > 512:
            raise ValueError("Agent probe endpoints must be 512 characters or fewer.")
        parsed = urlsplit(item["endpoint"])
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise ValueError(
                "Agent probe endpoints must be credential-free http or https "
                "URLs without fragments."
            )
        probes.append({key: item[key].strip() for key in required})
    return probes


def _probe(item: dict) -> dict:
    started = time.perf_counter()
    try:
        with request.urlopen(item["endpoint"], timeout=4) as response:
            ok = 200 <= response.status < 300
            message = (
                f"HTTP {response.status} in "
                f"{int((time.perf_counter() - started) * 1000)}ms"
            )
    except (error.URLError, TimeoutError, OSError) as exc:
        ok = False
        message = f"{type(exc).__name__}: {str(exc)[:300]}"
    return {
        **item,
        "status": "healthy" if ok else "unhealthy",
        "message": message,
    }


def _read_os_release() -> tuple[str | None, str | None]:
    path = Path("/host/etc/os-release")
    try:
        values = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value.strip().strip('"')
        return values.get("NAME"), values.get("VERSION_ID")
    except OSError:
        return platform.system() or None, platform.release() or None


def _read_hostname() -> str | None:
    configured = os.getenv("TARGET_HOSTNAME", "").strip()
    if configured:
        return configured
    try:
        return Path("/host/etc/hostname").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _cpu_cores() -> int | None:
    try:
        text = Path("/host/proc/cpuinfo").read_text(encoding="utf-8")
        count = len(re.findall(r"^processor\s*:", text, re.MULTILINE))
        return count or None
    except OSError:
        return os.cpu_count()


def _memory_bytes() -> int | None:
    try:
        text = Path("/host/proc/meminfo").read_text(encoding="utf-8")
        match = re.search(r"^MemTotal:\s+(\d+)\s+kB$", text, re.MULTILINE)
        return int(match.group(1)) * 1024 if match else None
    except OSError:
        return None


def _payload(probes: list[dict]) -> dict:
    agents = [_probe(item) for item in probes]
    unhealthy = sum(item["status"] == "unhealthy" for item in agents)
    if unhealthy == len(agents) and agents:
        status = "unhealthy"
    elif unhealthy:
        status = "degraded"
    else:
        status = "healthy"
    os_name, os_version = _read_os_release()
    return {
        "status": status,
        "message": (
            f"{unhealthy} of {len(agents)} agents need attention."
            if unhealthy
            else f"All {len(agents)} agents are healthy."
        ),
        "hostname": _read_hostname(),
        "address": os.getenv("TARGET_ADDRESS", "").strip() or None,
        "os_name": os_name,
        "os_version": os_version,
        "architecture": platform.machine() or None,
        "cpu_cores": _cpu_cores(),
        "memory_bytes": _memory_bytes(),
        "agents": agents,
    }


def _heartbeat_url(base: str) -> str:
    parsed = urlsplit(base)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "SREAGENT_CONTROL_PLANE_URL must be a credential-free http or "
            "https URL without a query or fragment."
        )
    return f"{base.rstrip('/')}/fleet/heartbeat"


def _send(url: str, token: str, payload: dict) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode()
    outgoing = request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "sreagent-fleet-agent/0.1",
        },
    )
    try:
        with request.urlopen(outgoing, timeout=10) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError(f"Control plane returned HTTP {response.status}.")
    except error.HTTPError as exc:
        detail = exc.read(500).decode(errors="replace")
        raise RuntimeError(
            f"Control plane returned HTTP {exc.code}: {detail}"
        ) from exc


def main() -> None:
    interval = _bounded_interval()
    try:
        probes = _probes()
    except ValueError as exc:
        log.error("%s", exc)
        raise SystemExit(2) from exc

    announced_idle = False
    while True:
        base = os.getenv("SREAGENT_CONTROL_PLANE_URL", "").strip()
        token = os.getenv("SREAGENT_ENROLLMENT_TOKEN", "").strip()
        if not base or not token:
            if not announced_idle:
                log.info(
                    "Fleet enrollment is not configured; telemetry collection "
                    "continues without control-plane heartbeats."
                )
                announced_idle = True
            time.sleep(interval)
            continue
        announced_idle = False
        try:
            payload = _payload(probes)
            _send(_heartbeat_url(base), token, payload)
            log.info(
                "Heartbeat accepted: status=%s agents=%d",
                payload["status"],
                len(payload["agents"]),
            )
        except (ValueError, RuntimeError, error.URLError, TimeoutError, OSError) as exc:
            log.warning("Heartbeat failed: %s", exc)
        time.sleep(interval)


if __name__ == "__main__":
    main()
