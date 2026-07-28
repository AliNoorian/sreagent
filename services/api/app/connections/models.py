from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from ..security.outbound import (
    normalize_allowed_cidrs,
    normalize_base_url,
    validate_uid,
)

ConnectionKind = Literal[
    "prometheus", "loki", "tempo", "alertmanager", "clickhouse", "grafana"
]
AuthKind = Literal["none", "basic", "bearer", "custom_headers"]

_HEADER = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_RESTRICTED_HEADERS = {
    "host",
    "content-length",
    "connection",
    "transfer-encoding",
    "forwarded",
    "x-forwarded-for",
    "x-forwarded-host",
}
_SECRET_ONLY_HEADERS = {
    "authorization",
    "cookie",
    "proxy-authorization",
    "x-api-key",
    "api-key",
}


def validate_headers(headers: dict[str, str], *, secret: bool = False) -> dict[str, str]:
    if len(headers) > 50:
        raise ValueError("At most 50 HTTP headers may be configured.")
    clean: dict[str, str] = {}
    for raw_name, raw_value in headers.items():
        name = raw_name.strip()
        value = raw_value.strip()
        lower = name.lower()
        if not _HEADER.fullmatch(name):
            raise ValueError(f"Invalid HTTP header name: {raw_name!r}")
        if lower in _RESTRICTED_HEADERS:
            raise ValueError(f"Header {name} is controlled by SREAgent.")
        if lower in _SECRET_ONLY_HEADERS and not secret:
            raise ValueError(f"Put {name} in the encrypted authentication section.")
        if "\r" in value or "\n" in value:
            raise ValueError(f"Header {name} contains a newline.")
        if len(value) > 4096:
            raise ValueError(f"Header {name} exceeds 4096 characters.")
        clean[name] = value
    return clean


class AuthInput(BaseModel):
    kind: AuthKind = "none"
    username: str | None = Field(default=None, max_length=256)
    password: str | None = Field(default=None, max_length=4096)
    bearer_token: str | None = Field(default=None, max_length=8192)
    secret_headers: dict[str, str] = Field(default_factory=dict)

    @field_validator("secret_headers")
    @classmethod
    def headers_are_safe(cls, value: dict[str, str]) -> dict[str, str]:
        return validate_headers(value, secret=True)

    @model_validator(mode="after")
    def required_values(self):
        if self.kind == "basic" and (not self.username or self.password is None):
            raise ValueError("Basic authentication requires username and password.")
        if self.kind == "bearer" and not self.bearer_token:
            raise ValueError("Bearer authentication requires a token.")
        if self.kind == "custom_headers" and not self.secret_headers:
            raise ValueError("Custom-header authentication requires at least one secret header.")
        return self

    def secret_payload(self) -> dict:
        if self.kind == "none":
            return {"auth_type": "none"}
        if self.kind == "basic":
            return {
                "auth_type": "basic",
                "basic_user": self.username,
                "basic_password": self.password,
            }
        if self.kind == "bearer":
            return {"auth_type": "bearer", "bearer_token": self.bearer_token}
        return {
            "auth_type": "custom_headers",
            "secret_headers": self.secret_headers,
        }


class TLSInput(BaseModel):
    verify: bool = True
    ca_pem: str | None = Field(default=None, max_length=100_000)

    @field_validator("ca_pem")
    @classmethod
    def valid_ca(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        clean = value.strip()
        if "BEGIN CERTIFICATE" not in clean or "END CERTIFICATE" not in clean:
            raise ValueError("Custom CA must be a PEM-encoded certificate.")
        return clean


class ConnectionInput(BaseModel):
    uid: str
    kind: ConnectionKind
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(max_length=2048)
    description: str = Field(default="", max_length=500)
    enabled: bool = True
    is_default: bool = False
    timeout_s: float = Field(default=10, ge=1, le=60)
    headers: dict[str, str] = Field(default_factory=dict)
    multi_tenant_header: str | None = Field(default=None, max_length=256)
    allowed_cidrs: list[str] = Field(default_factory=list)
    tls: TLSInput = Field(default_factory=TLSInput)
    auth: AuthInput | None = None
    clear_secrets: bool = False
    clear_custom_ca: bool = False

    @field_validator("uid")
    @classmethod
    def uid_is_safe(cls, value: str) -> str:
        return validate_uid(value)

    @field_validator("url")
    @classmethod
    def url_is_safe(cls, value: str) -> str:
        return normalize_base_url(value)

    @field_validator("headers")
    @classmethod
    def headers_are_safe(cls, value: dict[str, str]) -> dict[str, str]:
        return validate_headers(value)

    @field_validator("allowed_cidrs")
    @classmethod
    def cidrs_are_safe(cls, value: list[str]) -> list[str]:
        return normalize_allowed_cidrs(value)

    @model_validator(mode="after")
    def secret_intent(self):
        if self.auth is not None and self.clear_secrets:
            raise ValueError("Choose either replacement credentials or clear_secrets, not both.")
        return self

    def settings_payload(self, existing: dict | None = None) -> dict:
        existing = existing or {}
        ca_pem = (
            None
            if self.clear_custom_ca
            else self.tls.ca_pem
            if self.tls.ca_pem is not None
            else existing.get("ca_pem")
        )
        return {
            "description": self.description,
            "timeout_s": self.timeout_s,
            "headers": self.headers,
            "multi_tenant_header": self.multi_tenant_header,
            "allowed_cidrs": self.allowed_cidrs,
            "tls_verify": self.tls.verify,
            "ca_pem": ca_pem,
        }


class ConnectionPublic(BaseModel):
    id: str
    uid: str
    kind: ConnectionKind
    name: str
    url: str
    description: str = ""
    enabled: bool
    is_default: bool
    timeout_s: float
    headers: dict[str, str]
    multi_tenant_header: str | None = None
    allowed_cidrs: list[str] = Field(default_factory=list)
    tls_verify: bool
    custom_ca_configured: bool
    auth_type: AuthKind
    credentials_configured: bool
    health_status: Literal["unknown", "healthy", "unhealthy", "disabled"]
    health_message: str | None = None
    last_checked_at: datetime | None = None
    last_latency_ms: int | None = None
    created_at: datetime
    updated_at: datetime


class ProbeResult(BaseModel):
    ok: bool
    status: Literal["healthy", "unhealthy"]
    message: str
    latency_ms: int
    http_status: int | None = None
    version: str | None = None
    checked_at: datetime
