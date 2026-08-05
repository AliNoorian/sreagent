"""Validated, secret-safe configuration for the copilot model provider."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
from urllib.parse import SplitResult, urlsplit, urlunsplit


class ConfigurationError(ValueError):
    """Raised when model configuration is missing or unsafe."""


OPENAI_COMPATIBLE_PROVIDERS = {
    "openai",
    "openai_compatible",
    "openrouter",
    "vllm",
    "nim",
    "ollama",
}


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    base_url: str
    model: str
    api_key: str = field(repr=False)
    request_timeout_s: float = 120.0
    connect_timeout_s: float = 10.0
    max_retries: int = 2
    retry_backoff_s: float = 0.5
    temperature: float = 0.1
    max_output_tokens: int = 4096
    verify_tls: bool = True

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "LLMSettings":
        values = os.environ if env is None else env
        provider = values.get("LLM_PROVIDER", "openai_compatible").strip().lower()
        if not provider:
            raise ConfigurationError("LLM_PROVIDER must not be empty")

        default_url = {
            "anthropic": "https://api.anthropic.com",
            "ollama": "http://localhost:11434/v1",
        }.get(provider, "http://localhost:8000/v1")
        base_url = normalize_base_url(
            values.get("LLM_BASE_URL", default_url),
            require_v1=provider in OPENAI_COMPATIBLE_PROVIDERS,
        )

        model = values.get("LLM_MODEL", "").strip()
        if not model:
            raise ConfigurationError("LLM_MODEL must not be empty")
        if len(model) > 255:
            raise ConfigurationError("LLM_MODEL must be 255 characters or fewer")

        api_key = _load_api_key(values)
        if not api_key and provider == "ollama":
            api_key = "ollama"
        if not api_key:
            raise ConfigurationError(
                "Set LLM_API_KEY or LLM_API_KEY_FILE; the key is never returned by SREAgent"
            )

        return cls(
            provider=provider,
            base_url=base_url,
            model=model,
            api_key=api_key,
            request_timeout_s=_float(values, "LLM_REQUEST_TIMEOUT_S", 120.0, minimum=1.0),
            connect_timeout_s=_float(values, "LLM_CONNECT_TIMEOUT_S", 10.0, minimum=0.1),
            max_retries=_int(values, "LLM_MAX_RETRIES", 2, minimum=0, maximum=10),
            retry_backoff_s=_float(values, "LLM_RETRY_BACKOFF_S", 0.5, minimum=0.0),
            temperature=_float(
                values, "LLM_TEMPERATURE", 0.1, minimum=0.0, maximum=2.0
            ),
            max_output_tokens=_int(
                values, "LLM_MAX_OUTPUT_TOKENS", 4096, minimum=1, maximum=131_072
            ),
            verify_tls=_bool(values, "LLM_VERIFY_TLS", True),
        )

    def redacted(self) -> dict[str, object]:
        """Return operational metadata without any part of the credential."""
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "api_key_configured": bool(self.api_key),
            "request_timeout_s": self.request_timeout_s,
            "connect_timeout_s": self.connect_timeout_s,
            "max_retries": self.max_retries,
            "max_output_tokens": self.max_output_tokens,
            "verify_tls": self.verify_tls,
        }


def normalize_base_url(value: str, *, require_v1: bool = True) -> str:
    """Validate a provider URL and normalize OpenAI-compatible paths to ``/v1``.

    Root URLs and accidentally pasted ``/chat/completions`` or ``/models``
    endpoints are accepted. Credentials, query strings, and fragments are
    rejected so secrets cannot hide inside a URL that may be logged.
    """

    raw = value.strip()
    if not raw:
        raise ConfigurationError("LLM_BASE_URL must not be empty")
    if any(character.isspace() for character in raw):
        raise ConfigurationError("LLM_BASE_URL must not contain whitespace")

    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ConfigurationError("LLM_BASE_URL must use http or https")
    if not parsed.hostname:
        raise ConfigurationError("LLM_BASE_URL must include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise ConfigurationError(
            "LLM_BASE_URL must not contain credentials; use LLM_API_KEY instead"
        )
    if parsed.query or parsed.fragment:
        raise ConfigurationError("LLM_BASE_URL must not contain a query or fragment")

    path = parsed.path.rstrip("/")
    if require_v1:
        for suffix in ("/chat/completions", "/models"):
            if path.endswith(suffix):
                path = path[: -len(suffix)].rstrip("/")
                break
        if not path.endswith("/v1"):
            path = f"{path}/v1" if path else "/v1"

    normalized = SplitResult(
        scheme=parsed.scheme,
        netloc=parsed.netloc,
        path=path,
        query="",
        fragment="",
    )
    return urlunsplit(normalized).rstrip("/")


def _load_api_key(env: Mapping[str, str]) -> str:
    inline = env.get("LLM_API_KEY", "").strip()
    file_name = env.get("LLM_API_KEY_FILE", "").strip()
    if inline and file_name:
        raise ConfigurationError("Set only one of LLM_API_KEY or LLM_API_KEY_FILE")
    if not file_name:
        return inline

    try:
        secret = Path(file_name).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConfigurationError(
            f"Cannot read LLM_API_KEY_FILE: {type(exc).__name__}"
        ) from exc
    if not secret:
        raise ConfigurationError("LLM_API_KEY_FILE is empty")
    return secret


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{name} must be true or false")


def _float(
    env: Mapping[str, str],
    name: str,
    default: float,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    raw = env.get(name, str(default)).strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number") from exc
    if minimum is not None and value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigurationError(f"{name} must be at most {maximum}")
    return value


def _int(
    env: Mapping[str, str],
    name: str,
    default: int,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    raw = env.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer") from exc
    if minimum is not None and value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigurationError(f"{name} must be at most {maximum}")
    return value
