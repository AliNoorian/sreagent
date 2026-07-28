"""Validation for administrator-configured outbound destinations.

Administrators may need RFC1918 endpoints, but a connection tester must not
become a cloud-metadata or loopback proxy. Private destinations therefore need
an explicit CIDR/hostname allowlist and redirects are always disabled.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urlsplit, urlunsplit

from ..config import settings

_UID = re.compile(r"^[a-z][a-z0-9_-]{1,62}$")
_BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
}
_ALWAYS_BLOCKED = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("100.100.100.200/32"),
)


class OutboundPolicyError(ValueError):
    pass


def validate_uid(value: str) -> str:
    value = value.strip().lower()
    if not _UID.fullmatch(value):
        raise OutboundPolicyError(
            "UID must start with a letter and contain 2–63 lowercase letters, "
            "numbers, underscores, or dashes."
        )
    return value


def normalize_base_url(value: str) -> str:
    clean = value.strip()
    if any(ord(char) <= 32 or ord(char) == 127 for char in clean):
        raise OutboundPolicyError("URLs cannot contain whitespace or control characters.")
    parsed = urlsplit(clean)
    if parsed.scheme not in {"http", "https"}:
        raise OutboundPolicyError("Only http:// and https:// URLs are supported.")
    if not parsed.hostname:
        raise OutboundPolicyError("A hostname or IP address is required.")
    try:
        parsed.port
    except ValueError as exc:
        raise OutboundPolicyError("The URL contains an invalid port.") from exc
    if parsed.username or parsed.password:
        raise OutboundPolicyError("Put credentials in the authentication fields, not the URL.")
    if parsed.query or parsed.fragment:
        raise OutboundPolicyError("Base URLs cannot contain a query string or fragment.")
    if parsed.hostname.lower() in _BLOCKED_HOSTS:
        raise OutboundPolicyError("Loopback and instance-metadata hostnames are blocked.")
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def normalize_allowed_cidrs(values: list[str] | tuple[str, ...]) -> list[str]:
    if len(values) > 32:
        raise OutboundPolicyError("At most 32 private-network CIDRs may be configured.")
    normalized: list[str] = []
    for raw in values:
        try:
            network = ipaddress.ip_network(raw.strip(), strict=False)
        except ValueError as exc:
            raise OutboundPolicyError(f"Invalid private-network CIDR: {raw}") from exc
        if any(network.overlaps(blocked) for blocked in _ALWAYS_BLOCKED):
            raise OutboundPolicyError(
                f"CIDR {network} overlaps a permanently blocked metadata/link-local network."
            )
        if network.network_address.is_loopback:
            raise OutboundPolicyError(f"Loopback CIDR {network} is permanently blocked.")
        normalized.append(str(network))
    return sorted(set(normalized))


def _allow_networks(
    resource_cidrs: list[str] | tuple[str, ...] = (),
) -> tuple[ipaddress._BaseNetwork, ...]:
    networks = []
    for raw in (*settings.outbound_allow_cidrs, *resource_cidrs):
        try:
            networks.append(ipaddress.ip_network(raw, strict=False))
        except ValueError as exc:
            raise OutboundPolicyError(f"Invalid outbound CIDR entry: {raw}") from exc
    return tuple(networks)


def _always_blocked_ip(address: ipaddress._BaseAddress) -> bool:
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        return _always_blocked_ip(mapped)
    return (
        any(address in network for network in _ALWAYS_BLOCKED)
        or address.is_loopback
        or address.is_unspecified
        or address.is_multicast
    )


def _allowed_ip(
    address: ipaddress._BaseAddress,
    resource_cidrs: list[str] | tuple[str, ...] = (),
) -> bool:
    if _always_blocked_ip(address):
        return False
    if address.is_private or address.is_reserved:
        return any(address in network for network in _allow_networks(resource_cidrs))
    return True


async def validate_outbound_target(
    url: str,
    resource_cidrs: list[str] | tuple[str, ...] = (),
) -> str:
    normalized = normalize_base_url(url)
    host = (urlsplit(normalized).hostname or "").lower()

    try:
        literal = ipaddress.ip_address(host)
        addresses = {literal}
    except ValueError:
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(
                host, None, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
            )
        except socket.gaierror as exc:
            raise OutboundPolicyError(f"DNS lookup failed for {host}.") from exc
        addresses = {ipaddress.ip_address(info[4][0]) for info in infos}

    permanently_blocked = [
        str(address) for address in addresses if _always_blocked_ip(address)
    ]
    if permanently_blocked:
        raise OutboundPolicyError(
            f"Outbound policy permanently blocks {host} "
            f"({', '.join(sorted(permanently_blocked))})."
        )
    if host in {item.lower() for item in settings.outbound_allow_hosts}:
        return normalized

    blocked = [
        str(address)
        for address in addresses
        if not _allowed_ip(address, resource_cidrs)
    ]
    if blocked:
        raise OutboundPolicyError(
            f"Outbound policy blocks {host} ({', '.join(sorted(blocked))}). "
            "Add the exact private CIDR to this dashboard-managed connection "
            "if the destination is intentional."
        )
    return normalized


def redact_url(url: str) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    return urlunsplit((parsed.scheme, host, parsed.path, "", ""))
