"""Deployment-level runtime configuration.

Datasource, model, TLS, and alert-channel settings are managed from the
dashboard and encrypted in Postgres. Environment variables are reserved for
bootstrap, network binding, identity, and secret-manager integration.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _csv(name: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in os.getenv(name, "").split(",") if part.strip())


def read_secret(value_name: str, file_name: str) -> str:
    """Read an explicit environment override, then a mounted secret file."""
    if inline := os.getenv(value_name, "").strip():
        return inline
    if path := os.getenv(file_name, "").strip():
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError(
                f"Cannot read the secret file configured by {file_name}."
            ) from exc
        if not value:
            raise RuntimeError(f"The secret file configured by {file_name} is empty.")
        return value
    return ""


@dataclass(frozen=True)
class Settings:
    env: str = os.getenv("SREAGENT_ENV", "dev")
    base_url: str = os.getenv("SREAGENT_BASE_URL", "http://localhost:3000").rstrip("/")
    postgres_dsn: str = os.getenv(
        "POSTGRES_DSN", "postgresql://sreagent:sreagent@postgres:5432/sreagent"
    )
    migrations_dir: str = os.getenv("SREAGENT_MIGRATIONS_DIR", "/migrations")
    catalog_dir: str = os.getenv("SREAGENT_CATALOG_DIR", "/catalog")
    runbooks_dir: str = os.getenv("SREAGENT_RUNBOOKS_DIR", "/runbooks")
    clickhouse_url: str = os.getenv("CLICKHOUSE_URL", "http://clickhouse:8123")
    clickhouse_user: str = os.getenv("CLICKHOUSE_USER", "sreagent")
    clickhouse_password: str = os.getenv("CLICKHOUSE_PASSWORD", "sreagent")
    enable_raw_clickhouse_query: bool = _bool(
        "SREAGENT_ENABLE_RAW_CLICKHOUSE_QUERY", False
    )
    raw_clickhouse_org: str = os.getenv("SREAGENT_RAW_CLICKHOUSE_ORG", "main").strip()
    secret_key: str = read_secret("SREAGENT_SECRET_KEY", "SREAGENT_SECRET_KEY_FILE")
    cookie_secure: bool = _bool("SREAGENT_COOKIE_SECURE", os.getenv("SREAGENT_ENV") == "prod")
    bootstrap_login: str = os.getenv("SREAGENT_ADMIN_LOGIN", "admin")
    bootstrap_password: str = read_secret(
        "SREAGENT_ADMIN_PASSWORD", "SREAGENT_ADMIN_PASSWORD_FILE"
    )
    setup_token: str = read_secret(
        "SREAGENT_SETUP_TOKEN", "SREAGENT_SETUP_TOKEN_FILE"
    )
    internal_token: str = read_secret(
        "SREAGENT_INTERNAL_TOKEN", "SREAGENT_INTERNAL_TOKEN_FILE"
    )
    copilot_url: str = os.getenv("SREAGENT_COPILOT_URL", "http://copilot:8081").rstrip("/")
    outbound_allow_hosts: tuple[str, ...] = _csv("SREAGENT_OUTBOUND_ALLOW_HOSTS")
    outbound_allow_cidrs: tuple[str, ...] = _csv("SREAGENT_OUTBOUND_ALLOW_CIDRS")
    connection_health_interval_s: int = int(
        os.getenv("SREAGENT_CONNECTION_HEALTH_INTERVAL_S", "60")
    )
    delivery_poll_interval_s: float = float(
        os.getenv("SREAGENT_DELIVERY_POLL_INTERVAL_S", "1")
    )
    alert_webhook_token: str = read_secret(
        "SREAGENT_ALERT_WEBHOOK_TOKEN", "SREAGENT_ALERT_WEBHOOK_TOKEN_FILE"
    )
    alert_webhook_org: str = os.getenv("SREAGENT_ALERT_WEBHOOK_ORG", "main").strip()


settings = Settings()
