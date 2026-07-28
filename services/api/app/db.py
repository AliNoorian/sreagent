"""Lazy database clients shared by API routers and background workers."""

from __future__ import annotations

from dataclasses import dataclass
import json
from time import perf_counter
from urllib.parse import urlparse

import asyncpg
import clickhouse_connect

from .config import settings


class Postgres:
    def __init__(self) -> None:
        self.pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        if self.pool is None:
            async def initialise(connection: asyncpg.Connection) -> None:
                await connection.set_type_codec(
                    "uuid",
                    schema="pg_catalog",
                    encoder=str,
                    decoder=str,
                    format="text",
                )
                for type_name in ("json", "jsonb"):
                    await connection.set_type_codec(
                        type_name,
                        schema="pg_catalog",
                        encoder=lambda value: json.dumps(
                            value, separators=(",", ":"), default=str
                        ),
                        decoder=json.loads,
                        format="text",
                    )

            self.pool = await asyncpg.create_pool(
                settings.postgres_dsn,
                min_size=1,
                max_size=10,
                command_timeout=30,
                max_inactive_connection_lifetime=300,
                init=initialise,
            )

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()
            self.pool = None

    def _pool(self) -> asyncpg.Pool:
        if self.pool is None:
            raise RuntimeError("Postgres is not connected")
        return self.pool

    async def execute(self, query: str, *args):
        return await self._pool().execute(query, *args)

    async def executemany(self, query: str, args):
        return await self._pool().executemany(query, args)

    async def fetch(self, query: str, *args):
        return await self._pool().fetch(query, *args)

    async def fetchrow(self, query: str, *args):
        return await self._pool().fetchrow(query, *args)

    async def fetchval(self, query: str, *args):
        return await self._pool().fetchval(query, *args)

    def acquire(self):
        return self._pool().acquire()

    async def ping(self) -> bool:
        try:
            return await self.fetchval("SELECT 1") == 1
        except Exception:
            return False


@dataclass
class ClickHouseResult:
    columns: list[str]
    types: list[str]
    columns_data: list[list]
    rows_data: list[tuple]
    rows: int
    elapsed_ms: float


class ClickHouse:
    def __init__(self) -> None:
        self.client = None

    async def connect(self) -> None:
        if self.client is not None:
            return
        parsed = urlparse(settings.clickhouse_url)
        self.client = await clickhouse_connect.get_async_client(
            host=parsed.hostname or "clickhouse",
            port=parsed.port or (8443 if parsed.scheme == "https" else 8123),
            username=settings.clickhouse_user,
            password=settings.clickhouse_password,
            secure=parsed.scheme == "https",
            database=(parsed.path or "/sreagent").strip("/") or "sreagent",
        )

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()
            self.client = None

    async def ping(self) -> bool:
        try:
            await self.connect()
            return bool(await self.client.ping())
        except Exception:
            return False

    async def query(self, sql: str, params: dict | None = None, settings: dict | None = None):
        await self.connect()
        started = perf_counter()
        result = await self.client.query(
            sql,
            parameters=params or {},
            settings=settings or {},
        )
        return ClickHouseResult(
            columns=list(result.column_names),
            types=[str(t) for t in result.column_types],
            columns_data=[list(col) for col in result.column_oriented_data],
            rows_data=list(result.result_rows),
            rows=result.row_count,
            elapsed_ms=(perf_counter() - started) * 1000,
        )


postgres = Postgres()
clickhouse = ClickHouse()
