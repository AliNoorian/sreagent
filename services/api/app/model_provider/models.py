from __future__ import annotations

from typing import Literal
from urllib.parse import SplitResult, urlsplit, urlunsplit

from pydantic import BaseModel, Field, field_validator, model_validator

from ..security.outbound import normalize_allowed_cidrs

ProviderKind = Literal[
    "openai_compatible",
    "openai",
    "openrouter",
    "vllm",
    "nim",
    "ollama",
    "anthropic",
]

_OPENAI_COMPATIBLE = {
    "openai_compatible",
    "openai",
    "openrouter",
    "vllm",
    "nim",
    "ollama",
}


def normalize_model_url(value: str, provider: str) -> str:
    raw = value.strip()
    if not raw or any(character.isspace() for character in raw):
        raise ValueError("The model base URL is required and cannot contain whitespace.")
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("The model base URL must be an absolute HTTP(S) URL.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Put credentials in the API-key field, not the URL.")
    if parsed.query or parsed.fragment:
        raise ValueError("The model base URL cannot contain a query or fragment.")
    path = parsed.path.rstrip("/")
    if provider in _OPENAI_COMPATIBLE:
        for suffix in ("/chat/completions", "/models"):
            if path.endswith(suffix):
                path = path[: -len(suffix)].rstrip("/")
                break
        if not path.endswith("/v1"):
            path = f"{path}/v1" if path else "/v1"
    elif provider == "anthropic" and path.endswith("/v1/messages"):
        path = path[: -len("/v1/messages")].rstrip("/")
    return urlunsplit(
        SplitResult(parsed.scheme, parsed.netloc, path, "", "")
    ).rstrip("/")


class ModelProviderInput(BaseModel):
    provider: ProviderKind = "openai_compatible"
    base_url: str = Field(min_length=1, max_length=2048)
    model: str = Field(min_length=1, max_length=255)
    enabled: bool = True
    api_key: str | None = Field(default=None, max_length=16_384)
    clear_api_key: bool = False
    request_timeout_s: float = Field(default=120, ge=1, le=900)
    connect_timeout_s: float = Field(default=10, ge=0.1, le=120)
    max_retries: int = Field(default=2, ge=0, le=10)
    retry_backoff_s: float = Field(default=0.5, ge=0, le=30)
    max_output_tokens: int = Field(default=4096, ge=1, le=131_072)
    temperature: float = Field(default=0.1, ge=0, le=2)
    verify_tls: bool = True
    allowed_cidrs: list[str] = Field(default_factory=list)

    @field_validator("base_url")
    @classmethod
    def url_is_safe(cls, value: str, info) -> str:
        provider = (info.data.get("provider") or "openai_compatible").strip()
        return normalize_model_url(value, provider)

    @field_validator("model")
    @classmethod
    def model_is_safe(cls, value: str) -> str:
        clean = value.strip()
        if not clean or any(ord(character) < 32 for character in clean):
            raise ValueError("The model name is invalid.")
        return clean

    @field_validator("api_key")
    @classmethod
    def key_is_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        return clean or None

    @field_validator("allowed_cidrs")
    @classmethod
    def cidrs_are_safe(cls, value: list[str]) -> list[str]:
        return normalize_allowed_cidrs(value)

    @model_validator(mode="after")
    def secret_intent(self):
        if self.api_key and self.clear_api_key:
            raise ValueError("Choose either a replacement API key or clear_api_key.")
        return self

    def settings_payload(self) -> dict:
        return {
            "request_timeout_s": self.request_timeout_s,
            "connect_timeout_s": self.connect_timeout_s,
            "max_retries": self.max_retries,
            "retry_backoff_s": self.retry_backoff_s,
            "max_output_tokens": self.max_output_tokens,
            "temperature": self.temperature,
            "verify_tls": self.verify_tls,
            "allowed_cidrs": self.allowed_cidrs,
        }


class ModelProviderPublic(BaseModel):
    provider: ProviderKind
    base_url: str
    model: str
    enabled: bool
    api_key_configured: bool
    request_timeout_s: float
    connect_timeout_s: float
    max_retries: int
    retry_backoff_s: float
    max_output_tokens: int
    temperature: float
    verify_tls: bool
    allowed_cidrs: list[str] = Field(default_factory=list)
    updated_at: str | None = None


class ModelProviderStatus(BaseModel):
    configured: bool
    provider: ModelProviderPublic | None = None
