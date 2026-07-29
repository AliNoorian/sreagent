from __future__ import annotations

import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from pydantic import ValidationError

from app.connections.models import ConnectionInput
from app.connections.probes import build_headers, probe_connection
from app.connections.store import seed_connections_from_env
from app.datasources.base import Tenancy
from app.datasources.loki import LokiDatasource
from app.datasources.prometheus import PrometheusDatasource


class ConnectionModelTests(unittest.TestCase):
    def test_connection_supports_all_management_fields(self):
        value = ConnectionInput.model_validate(
            {
                "uid": "prod-prom",
                "kind": "prometheus",
                "name": "Production Prometheus",
                "url": "http://10.1.16.12:9090/",
                "headers": {"X-Cluster": "prod"},
                "multi_tenant_header": "main",
                "tls": {"verify": False},
                "auth": {"kind": "bearer", "bearer_token": "secret"},
            }
        )
        self.assertEqual(value.url, "http://10.1.16.12:9090")
        self.assertEqual(value.auth.secret_payload()["bearer_token"], "secret")

    def test_rejects_transport_control_headers(self):
        with self.assertRaises(ValidationError):
            ConnectionInput.model_validate(
                {
                    "uid": "bad-source",
                    "kind": "loki",
                    "name": "Bad",
                    "url": "https://loki.example",
                    "headers": {"Host": "metadata"},
                }
            )

    def test_common_credential_headers_must_be_encrypted(self):
        with self.assertRaises(ValidationError):
            ConnectionInput.model_validate(
                {
                    "uid": "bad-source",
                    "kind": "loki",
                    "name": "Bad",
                    "url": "https://loki.example",
                    "headers": {"X-API-Key": "do-not-return-this"},
                }
            )

    def test_headers_are_built_without_exposing_config(self):
        headers = build_headers(
            {
                "settings": {"headers": {"X-Cluster": "prod"}},
                "secret_values": {"auth_type": "bearer", "bearer_token": "secret"},
            }
        )
        self.assertEqual(headers["Authorization"], "Bearer secret")
        self.assertEqual(headers["X-Cluster"], "prod")


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_prometheus_probe_uses_documented_buildinfo_endpoint(self):
        seen = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            seen["path"] = request.url.path
            return httpx.Response(
                200,
                json={"status": "success", "data": {"version": "3.5.0"}},
            )

        connection = {
            "kind": "prometheus",
            "url": "https://prometheus.example",
            "settings": {"timeout_s": 5, "tls_verify": True, "headers": {}},
            "secret_values": {"auth_type": "none"},
        }
        with patch(
            "app.connections.probes.validate_outbound_target",
            new=AsyncMock(return_value=connection["url"]),
        ):
            result = await probe_connection(
                connection, transport=httpx.MockTransport(handler)
            )
        self.assertTrue(result.ok)
        self.assertEqual(result.version, "3.5.0")
        self.assertEqual(seen["path"], "/api/v1/status/buildinfo")

    async def test_probe_does_not_follow_redirects(self):
        async def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"Location": "http://metadata/"})

        connection = {
            "kind": "grafana",
            "url": "https://grafana.example",
            "settings": {"timeout_s": 5, "tls_verify": True, "headers": {}},
            "secret_values": {"auth_type": "none"},
        }
        with patch(
            "app.connections.probes.validate_outbound_target",
            new=AsyncMock(return_value=connection["url"]),
        ):
            result = await probe_connection(
                connection, transport=httpx.MockTransport(handler)
            )
        self.assertFalse(result.ok)
        self.assertIn("Redirects are blocked", result.message)


class SeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_unconfigured_legacy_clickhouse_seed_is_retired_once(self):
        fetchval = AsyncMock(return_value="00000000-0000-0000-0000-000000000001")
        execute = AsyncMock()
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("app.connections.store.postgres.fetchval", new=fetchval),
            patch("app.connections.store.postgres.execute", new=execute),
        ):
            await seed_connections_from_env()
        execute.assert_awaited_once()
        query = execute.await_args.args[0]
        self.assertIn("legacy_optional_default_retired", query)
        self.assertIn("health_status='unhealthy'", query)


class PrometheusTenancyTests(unittest.IsolatedAsyncioTestCase):
    async def test_every_selector_is_rewritten_to_the_callers_tenant(self):
        datasource = PrometheusDatasource(
            "prom",
            "Prometheus",
            "https://prometheus.example",
            {"timeout_s": 5, "tls_verify": True},
            {},
        )
        try:
            scoped = datasource.enforce(
                'sum(rate(http_requests_total{org="other",job="api"}[5m])) '
                "/ sum(rate(http_requests_total[5m] offset 1h))",
                Tenancy("org", "main"),
            )
        finally:
            await datasource.aclose()
        self.assertNotIn('org="other"', scoped)
        self.assertEqual(scoped.count('org="main"'), 2)
        self.assertIn("offset 1h", scoped)

    async def test_loki_ignores_braces_inside_filters_and_replaces_tenant(self):
        datasource = LokiDatasource(
            "loki",
            "Loki",
            "https://loki.example",
            {"timeout_s": 5, "tls_verify": True},
            {},
        )
        try:
            scoped = datasource.enforce(
                r'{app="api",org=~"other|main"} |= "literal {not-a-selector}"',
                Tenancy("org", "main"),
            )
        finally:
            await datasource.aclose()
        self.assertEqual(scoped.count('org="main"'), 1)
        self.assertIn('"literal {not-a-selector}"', scoped)
        self.assertNotIn('org=~', scoped)
