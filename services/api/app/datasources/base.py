"""Datasource layer.

SREAgent reads from Prometheus, Loki, ClickHouse and Tempo through one
interface, so a panel, an SLO and a copilot tool all express "give me this
signal over this range" the same way and the storage choice stays a
deployment detail.

    Panel target ──► Datasource.query_range() ──► Frame

The interesting problem here is not the HTTP calls, it is **tenancy**. A viewer
in org `retail` must not be able to read `platform` series by hand-writing
PromQL in the query editor. Every implementation therefore rewrites the query
to force the org's label matcher in, at the AST level rather than by string
concatenation, because `sum(rate(x[5m]))` has no obvious place to staple a
matcher onto and a naive regex gets it wrong.
"""

from __future__ import annotations

import abc
import ssl
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum


class Kind(str, Enum):
    PROMETHEUS = "prometheus"
    LOKI = "loki"
    CLICKHOUSE = "clickhouse"
    TEMPO = "tempo"
    ALERTMANAGER = "alertmanager"


@dataclass
class Field_:
    name: str
    type: str                      # time | number | string | trace_id
    labels: dict[str, str] = field(default_factory=dict)
    values: list = field(default_factory=list)


@dataclass
class Frame:
    """One result set. Column-oriented; a 5,000-point series is two arrays,
    not 5,000 objects. Charts, tables and log views all render from this."""

    ref_id: str
    fields: list[Field_]
    meta: dict = field(default_factory=dict)   # executed query, stats, warnings

    @property
    def rows(self) -> int:
        return len(self.fields[0].values) if self.fields else 0


@dataclass
class QueryRequest:
    ref_id: str
    expr: str
    start: datetime
    end: datetime
    step_s: int | None = None
    limit: int = 1000
    legend: str | None = None
    instant: bool = False

    @property
    def window(self) -> timedelta:
        return self.end - self.start

    def auto_step(self, target_points: int = 400) -> int:
        if self.step_s:
            return self.step_s
        raw = max(int(self.window.total_seconds() // target_points), 1)
        for candidate in (1, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 21600, 86400):
            if raw <= candidate:
                return candidate
        return 86400


@dataclass
class Tenancy:
    """Injected by the API from the caller's Principal. Never client-supplied."""
    label: str
    value: str
    enforced: bool = True


class Datasource(abc.ABC):
    kind: Kind

    def __init__(self, uid: str, name: str, url: str, settings: dict, secrets: dict | None = None):
        self.uid = uid
        self.name = name
        self.url = url.rstrip("/")
        self.settings = settings
        self._secrets = secrets or {}

    @abc.abstractmethod
    async def query_range(self, req: QueryRequest, tenancy: Tenancy) -> Frame: ...

    @abc.abstractmethod
    async def label_values(self, label: str, tenancy: Tenancy, matcher: str = "") -> list[str]: ...

    @abc.abstractmethod
    async def health(self) -> dict: ...

    def _auth_headers(self) -> dict[str, str]:
        headers = dict(self.settings.get("headers") or {})
        if token := self._secrets.get("bearer_token"):
            headers["Authorization"] = f"Bearer {token}"
        elif (user := self._secrets.get("basic_user")) is not None:
            import base64
            raw = f"{user}:{self._secrets.get('basic_password','')}".encode()
            headers["Authorization"] = f"Basic {base64.b64encode(raw).decode()}"
        elif secret_headers := self._secrets.get("secret_headers"):
            headers.update(secret_headers)
        # Multi-tenant Mimir/Loki behind a gateway want the tenant in a header
        # as well as in the matcher. Belt and braces; they fail differently.
        return headers

    def _tenant_headers(self, tenancy: Tenancy) -> dict[str, str]:
        if self.settings.get("multi_tenant_header"):
            return {"X-Scope-OrgID": tenancy.value}
        return {}

    def _headers(self, tenancy: Tenancy) -> dict[str, str]:
        return {**self._auth_headers(), **self._tenant_headers(tenancy)}

    def _verify(self):
        if not self.settings.get("tls_verify", True):
            return False
        if ca_pem := self.settings.get("ca_pem"):
            return ssl.create_default_context(cadata=ca_pem)
        return True

    async def aclose(self) -> None:
        client = getattr(self, "_client", None)
        if client is not None:
            await client.aclose()


class DatasourceError(Exception):
    """Raised with a message the on-call engineer can act on, not a stack trace.

    Datasources fail constantly and normally — a scrape gap, a rate limit, a
    Loki shard restart. The UI shows this string verbatim next to the panel,
    so it says what happened and what to try, never 'Error: 500'.
    """

    def __init__(self, message: str, *, datasource: str, retryable: bool = True):
        super().__init__(message)
        self.datasource = datasource
        self.retryable = retryable
