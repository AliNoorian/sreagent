"""Small transactional SQL migration runner.

Postgres' docker-entrypoint directory only runs for an empty data volume. The
API instead applies every numbered migration on every deployment, guarded by a
database advisory lock and a migration ledger. Existing pre-ledger installs
are baselined by the tables each historical migration introduced.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .config import settings
from .db import postgres

log = logging.getLogger("sreagent.migrations")

_BASELINE_TABLES = {
    "001_control_plane.sql": "services",
    "002_auth.sql": "users",
    "003_connections_alerting.sql": "notification_channels",
    "004_runtime_settings.sql": "model_providers",
}


async def apply_migrations() -> None:
    directory = Path(settings.migrations_dir)
    files = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
    if not files:
        raise RuntimeError(f"No SQL migrations found in {directory}.")

    async with postgres.acquire() as connection:
        await connection.execute(
            "SELECT pg_advisory_lock(hashtext('sreagent.schema_migrations'))"
        )
        try:
            await connection.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                       name text PRIMARY KEY,
                       applied_at timestamptz NOT NULL DEFAULT now()
                   )"""
            )
            await _baseline_existing_install(connection, files)
            applied = {
                row["name"]
                for row in await connection.fetch("SELECT name FROM schema_migrations")
            }
            for path in files:
                if path.name in applied:
                    continue
                sql = path.read_text(encoding="utf-8")
                async with connection.transaction():
                    await connection.execute(sql)
                    await connection.execute(
                        "INSERT INTO schema_migrations (name) VALUES ($1)", path.name
                    )
                log.info("Applied database migration %s.", path.name)
        finally:
            await connection.execute(
                "SELECT pg_advisory_unlock(hashtext('sreagent.schema_migrations'))"
            )


async def _baseline_existing_install(connection, files: list[Path]) -> None:
    count = await connection.fetchval("SELECT count(*) FROM schema_migrations")
    if count:
        return
    for path in files:
        table = _BASELINE_TABLES.get(path.name)
        if not table:
            continue
        exists = await connection.fetchval("SELECT to_regclass($1) IS NOT NULL", table)
        if exists:
            await connection.execute(
                """INSERT INTO schema_migrations (name)
                   VALUES ($1) ON CONFLICT (name) DO NOTHING""",
                path.name,
            )

