from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from ..connections.models import AuthInput, TLSInput, validate_headers
from ..security.outbound import (
    normalize_allowed_cidrs,
    normalize_base_url,
    validate_uid,
)

_TEMPLATE = re.compile(
    r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)(?:\s*\|\s*(json|text))?\s*\}\}"
)


class ChannelInput(BaseModel):
    uid: str
    name: str = Field(min_length=1, max_length=120)
    # Optional on update so a redacted UI can preserve the encrypted value.
    # The store requires it when creating a channel.
    url: str | None = Field(default=None, max_length=2048)
    method: Literal["POST", "PUT", "PATCH"] = "POST"
    enabled: bool = True
    content_type: str = Field(default="application/json", max_length=200)
    headers: dict[str, str] = Field(default_factory=dict)
    body_template: str = Field(
        default=(
            '{"status": {{ status | json }}, "receiver": {{ receiver | json }}, '
            '"labels": {{ commonLabels | json }}, '
            '"annotations": {{ commonAnnotations | json }}, '
            '"alerts": {{ alerts | json }}}'
        ),
        min_length=1,
        max_length=200_000,
    )
    timeout_s: float = Field(default=10, ge=1, le=60)
    max_retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_s: float = Field(default=1, ge=0.1, le=60)
    success_codes: list[int] = Field(default_factory=lambda: [200, 201, 202, 204])
    allowed_cidrs: list[str] = Field(default_factory=list)
    tls: TLSInput = Field(default_factory=TLSInput)
    auth: AuthInput | None = None
    hmac_secret: str | None = Field(default=None, max_length=4096)
    clear_secrets: bool = False
    clear_custom_ca: bool = False

    @field_validator("uid")
    @classmethod
    def uid_is_safe(cls, value: str) -> str:
        return validate_uid(value)

    @field_validator("url")
    @classmethod
    def url_is_safe(cls, value: str | None) -> str | None:
        return normalize_base_url(value) if value else None

    @field_validator("headers")
    @classmethod
    def headers_are_safe(cls, value: dict[str, str]) -> dict[str, str]:
        return validate_headers(value)

    @field_validator("content_type")
    @classmethod
    def content_type_is_safe(cls, value: str) -> str:
        clean = value.strip()
        if not clean or "\r" in clean or "\n" in clean:
            raise ValueError("Content-Type must be one non-empty header value.")
        return clean

    @field_validator("success_codes")
    @classmethod
    def success_codes_are_valid(cls, value: list[int]) -> list[int]:
        clean = sorted(set(value))
        if not clean or any(code < 200 or code > 299 for code in clean):
            raise ValueError("success_codes must contain one or more 2xx status codes.")
        return clean

    @field_validator("allowed_cidrs")
    @classmethod
    def cidrs_are_safe(cls, value: list[str]) -> list[str]:
        return normalize_allowed_cidrs(value)

    @field_validator("body_template")
    @classmethod
    def template_is_bounded(cls, value: str) -> str:
        allowed_roots = {
            "status",
            "receiver",
            "groupKey",
            "externalURL",
            "commonLabels",
            "commonAnnotations",
            "alerts",
            "event",
        }
        for match in _TEMPLATE.finditer(value):
            root = match.group(1).split(".", 1)[0]
            if root not in allowed_roots:
                raise ValueError(f"Unknown template root: {root}")
        unresolved = _TEMPLATE.sub("", value)
        if "{{" in unresolved or "}}" in unresolved:
            raise ValueError("Malformed template expression.")
        return value

    @model_validator(mode="after")
    def secret_intent(self):
        if self.clear_secrets and (self.auth is not None or self.hmac_secret):
            raise ValueError("Choose replacement credentials or clear_secrets, not both.")
        return self

    def config_payload(self, existing: dict | None = None) -> dict:
        existing = existing or {}
        ca_pem = (
            None
            if self.clear_custom_ca
            else self.tls.ca_pem
            if self.tls.ca_pem is not None
            else existing.get("ca_pem")
        )
        return {
            "method": self.method,
            "content_type": self.content_type,
            "headers": self.headers,
            "body_template": self.body_template,
            "timeout_s": self.timeout_s,
            "max_retries": self.max_retries,
            "retry_backoff_s": self.retry_backoff_s,
            "success_codes": self.success_codes,
            "allowed_cidrs": self.allowed_cidrs,
            "tls_verify": self.tls.verify,
            "ca_pem": ca_pem,
        }


class ChannelPublic(BaseModel):
    id: str
    uid: str
    name: str
    enabled: bool
    url: str
    destination_configured: bool
    method: str
    content_type: str
    headers: dict[str, str]
    body_template: str
    timeout_s: float
    max_retries: int
    retry_backoff_s: float
    success_codes: list[int]
    allowed_cidrs: list[str] = Field(default_factory=list)
    tls_verify: bool
    custom_ca_configured: bool
    auth_type: str
    credentials_configured: bool
    signing_configured: bool
    health_status: str
    health_message: str | None = None
    last_checked_at: datetime | None = None
    last_latency_ms: int | None = None
    created_at: datetime
    updated_at: datetime


class Matcher(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
    value: str = Field(max_length=1024)
    is_regex: bool = False
    is_equal: bool = True

    @model_validator(mode="after")
    def regex_compiles(self):
        if self.is_regex:
            try:
                re.compile(self.value)
            except re.error as exc:
                raise ValueError(f"Invalid matcher regex: {exc}") from exc
        return self


class RouteInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=10_000)
    matchers: list[Matcher] = Field(default_factory=list, max_length=30)
    channel_ids: list[str] = Field(min_length=1, max_length=30)
    continue_: bool = Field(default=False, alias="continue")

    model_config = {"populate_by_name": True}


class RoutePublic(RouteInput):
    id: str
    created_at: datetime
    updated_at: datetime


class DeliveryResult(BaseModel):
    ok: bool
    status: Literal["delivered", "retrying", "failed"]
    message: str
    latency_ms: int
    http_status: int | None = None
    response_excerpt: str | None = None
    retryable: bool = False


class SilenceMatcher(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
    value: str = Field(max_length=1024)
    isRegex: bool = False
    isEqual: bool = True


class SilenceInput(BaseModel):
    matchers: list[SilenceMatcher] = Field(min_length=1, max_length=30)
    startsAt: datetime
    endsAt: datetime
    createdBy: str = Field(min_length=1, max_length=320)
    comment: str = Field(min_length=3, max_length=2000)

    @model_validator(mode="after")
    def valid_window(self):
        if self.endsAt <= self.startsAt:
            raise ValueError("Silence end must be after its start.")
        return self
