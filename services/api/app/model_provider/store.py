from __future__ import annotations

import logging
import os

from pydantic import ValidationError

from ..config import read_secret
from ..db import postgres
from ..security.crypto import decrypt_json, encrypt_json
from .models import ModelProviderInput, ModelProviderPublic

_COLUMNS = """
id, org_id, provider, base_url, model, enabled, settings, secrets,
created_at, updated_at
"""
log = logging.getLogger("sreagent.model_provider")


def _public(row) -> ModelProviderPublic:
    values = dict(row["settings"] or {})
    secrets = decrypt_json(row["secrets"])
    return ModelProviderPublic(
        provider=row["provider"],
        base_url=row["base_url"],
        model=row["model"],
        enabled=row["enabled"],
        api_key_configured=bool(secrets.get("api_key")) or row["provider"] == "ollama",
        request_timeout_s=float(values.get("request_timeout_s", 120)),
        connect_timeout_s=float(values.get("connect_timeout_s", 10)),
        max_retries=int(values.get("max_retries", 2)),
        retry_backoff_s=float(values.get("retry_backoff_s", 0.5)),
        max_output_tokens=int(values.get("max_output_tokens", 4096)),
        temperature=float(values.get("temperature", 0.1)),
        verify_tls=bool(values.get("verify_tls", True)),
        allowed_cidrs=list(values.get("allowed_cidrs") or []),
        updated_at=row["updated_at"].isoformat() if row["updated_at"] else None,
    )


async def get_provider(org_id: str):
    return await postgres.fetchrow(
        f"SELECT {_COLUMNS} FROM model_providers WHERE org_id=$1", org_id
    )


async def get_public_provider(org_id: str) -> ModelProviderPublic | None:
    row = await get_provider(org_id)
    return _public(row) if row else None


async def save_provider(
    org_id: str, value: ModelProviderInput
) -> ModelProviderPublic:
    existing = await get_provider(org_id)
    current_secrets = decrypt_json(existing["secrets"]) if existing else {}
    if (
        existing
        and existing["provider"] != value.provider
        and not value.api_key
    ):
        # A credential for one vendor must never be silently forwarded to a
        # different provider after an administrator changes the adapter.
        current_secrets = {}
    if value.api_key:
        current_secrets = {"api_key": value.api_key}
    elif value.clear_api_key:
        current_secrets = {}
    if value.provider == "ollama" and not current_secrets.get("api_key"):
        current_secrets = {"api_key": "ollama"}
    if value.enabled and value.provider != "ollama" and not current_secrets.get("api_key"):
        raise ValueError("An API key is required before this model provider can be enabled.")

    row = await postgres.fetchrow(
        f"""INSERT INTO model_providers
               (org_id,provider,base_url,model,enabled,settings,secrets)
             VALUES ($1,$2,$3,$4,$5,$6,$7)
             ON CONFLICT (org_id) DO UPDATE
             SET provider=EXCLUDED.provider,
                 base_url=EXCLUDED.base_url,
                 model=EXCLUDED.model,
                 enabled=EXCLUDED.enabled,
                 settings=EXCLUDED.settings,
                 secrets=EXCLUDED.secrets,
                 updated_at=now()
             RETURNING {_COLUMNS}""",
        org_id,
        value.provider,
        value.base_url,
        value.model,
        value.enabled,
        value.settings_payload(),
        encrypt_json(current_secrets) if current_secrets else None,
    )
    return _public(row)


async def internal_provider_config(org_slug: str = "main") -> dict[str, str] | None:
    row = await postgres.fetchrow(
        """SELECT p.id, p.org_id, p.provider, p.base_url, p.model, p.enabled,
                   p.settings, p.secrets, p.created_at, p.updated_at
            FROM model_providers p
            JOIN orgs o ON o.id=p.org_id
            WHERE o.slug=$1 AND p.enabled""",
        org_slug,
    )
    if row is None:
        return None
    settings = dict(row["settings"] or {})
    secrets = decrypt_json(row["secrets"])
    api_key = secrets.get("api_key", "")
    if not api_key and row["provider"] != "ollama":
        return None
    return {
        "LLM_PROVIDER": row["provider"],
        "LLM_BASE_URL": row["base_url"],
        "LLM_MODEL": row["model"],
        "LLM_API_KEY": api_key or "ollama",
        "LLM_REQUEST_TIMEOUT_S": str(settings.get("request_timeout_s", 120)),
        "LLM_CONNECT_TIMEOUT_S": str(settings.get("connect_timeout_s", 10)),
        "LLM_MAX_RETRIES": str(settings.get("max_retries", 2)),
        "LLM_RETRY_BACKOFF_S": str(settings.get("retry_backoff_s", 0.5)),
        "LLM_MAX_OUTPUT_TOKENS": str(settings.get("max_output_tokens", 4096)),
        "LLM_TEMPERATURE": str(settings.get("temperature", 0.1)),
        "LLM_VERIFY_TLS": str(bool(settings.get("verify_tls", True))).lower(),
        "LLM_ALLOWED_CIDRS": ",".join(settings.get("allowed_cidrs") or []),
    }


async def seed_provider_from_env() -> None:
    """Import a valid legacy environment configuration exactly once."""
    if not os.getenv("LLM_BASE_URL", "").strip() or not os.getenv("LLM_MODEL", "").strip():
        return
    org_id = await postgres.fetchval("SELECT id FROM orgs WHERE slug='main'")
    if org_id is None or await get_provider(str(org_id)) is not None:
        return
    api_key = read_secret("LLM_API_KEY", "LLM_API_KEY_FILE")
    provider = os.getenv("LLM_PROVIDER", "openai_compatible").strip()
    if provider != "ollama" and not api_key:
        return
    try:
        value = ModelProviderInput(
            provider=provider,
            base_url=os.environ["LLM_BASE_URL"],
            model=os.environ["LLM_MODEL"],
            api_key=api_key or None,
            request_timeout_s=float(os.getenv("LLM_REQUEST_TIMEOUT_S", "120")),
            connect_timeout_s=float(os.getenv("LLM_CONNECT_TIMEOUT_S", "10")),
            max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
            retry_backoff_s=float(os.getenv("LLM_RETRY_BACKOFF_S", "0.5")),
            max_output_tokens=int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "4096")),
            temperature=float(os.getenv("LLM_TEMPERATURE", "0.1")),
            verify_tls=os.getenv("LLM_VERIFY_TLS", "true").lower()
            in {"1", "true", "yes"},
        )
        await save_provider(str(org_id), value)
    except (ValidationError, ValueError) as exc:
        log.warning(
            "Ignored invalid legacy LLM environment settings; configure the "
            "provider in the dashboard instead: %s",
            exc,
        )
