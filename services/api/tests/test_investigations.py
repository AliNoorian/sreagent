from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from pydantic import TypeAdapter, ValidationError

from app.auth.rbac import Principal
from app.datasources.base import Field_, Frame, QueryRequest, Tenancy
from app.datasources.prometheus import PrometheusDatasource
from app.investigations.models import (
    InternalRunCompletion,
    InternalToolCall,
    InvestigationInput,
    InvestigationPublic,
)
from app.investigations.store import (
    finish_run,
    get_public_run,
    list_public_runs,
    start_run,
)
from app.investigations.tooling import (
    CompareArguments,
    RunbookArguments,
    _compare,
    _bounded_tool_result,
    _runbooks,
    _safe_name,
)
from app.routers.investigations import (
    _internal_token,
    _upstream_detail,
    copilot_status,
    investigate,
)


class InvestigationModelTests(unittest.TestCase):
    def test_question_and_context_are_bounded(self):
        value = InvestigationInput.model_validate(
            {
                "question": "Why is checkout unhealthy?",
                "context": {"view": "watch", "service": "checkout"},
            }
        )
        self.assertEqual(value.context.service, "checkout")
        for payload in (
            {"question": "  ", "context": {}},
            {"question": "valid question", "context": {"unknown": True}},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                InvestigationInput.model_validate(payload)

    def test_internal_tool_contract_rejects_unknown_and_oversized_calls(self):
        with self.assertRaises(ValidationError):
            InternalToolCall.model_validate(
                {
                    "run_id": "11111111-1111-1111-1111-111111111111",
                    "name": "run_shell",
                    "arguments": {},
                }
            )
        with self.assertRaises(ValidationError):
            InternalToolCall.model_validate(
                {
                    "run_id": "11111111-1111-1111-1111-111111111111",
                    "name": "search_logs",
                    "arguments": {"contains": "x" * 20_000},
                }
            )

    def test_runtime_identifiers_cannot_inject_queries(self):
        for value in ('srv"} or vector(1)', "../secrets", "server\nother"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _safe_name(value, "target")


class InternalAuthenticationTests(unittest.TestCase):
    def test_internal_token_fails_closed_and_uses_constant_time_match(self):
        configured = SimpleNamespace(internal_token="expected")
        with patch("app.routers.investigations.settings", configured):
            with self.assertRaisesRegex(Exception, "Invalid internal"):
                _internal_token("Bearer wrong")
            _internal_token("Bearer expected")

    def test_upstream_errors_are_bounded_and_structured(self):
        self.assertEqual(
            _upstream_detail(b'{"detail":"model unavailable"}', 409),
            "model unavailable",
        )
        self.assertEqual(_upstream_detail(b"not-json", 502), "The copilot failed with HTTP 502.")


class CopilotStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.principal = Principal(
            user_id="11111111-1111-1111-1111-111111111111",
            login="owner",
            name="Owner",
            kind="human",
            org_id="22222222-2222-2222-2222-222222222222",
            org_slug="main",
            role="owner",
        )

    async def test_status_exposes_readiness_without_provider_secrets(self):
        provider = SimpleNamespace(
            enabled=True,
            api_key_configured=True,
            provider="openai_compatible",
            model="qwen/tool-model",
            base_url="https://private-model.example/v1",
        )
        with patch(
            "app.routers.investigations.get_public_provider",
            new=AsyncMock(return_value=provider),
        ):
            status = await copilot_status(self.principal)

        self.assertTrue(status.configured)
        self.assertEqual(status.provider, "openai_compatible")
        self.assertEqual(status.model, "qwen/tool-model")
        self.assertNotIn("base_url", status.model_dump())
        self.assertNotIn("api_key", status.model_dump())

    async def test_status_explains_when_no_model_is_connected(self):
        with patch(
            "app.routers.investigations.get_public_provider",
            new=AsyncMock(return_value=None),
        ):
            status = await copilot_status(self.principal)

        self.assertFalse(status.configured)
        self.assertIn("administrator", status.reason)


class InvestigationStoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_is_created_before_model_execution(self):
        principal = Principal(
            user_id="11111111-1111-1111-1111-111111111111",
            login="owner",
            name="Owner",
            kind="human",
            org_id="22222222-2222-2222-2222-222222222222",
            org_slug="main",
            role="owner",
        )
        execute = AsyncMock()
        with (
            patch("app.investigations.store.postgres.execute", new=execute),
            patch(
                "app.investigations.store.uuid4",
                return_value="33333333-3333-3333-3333-333333333333",
            ),
        ):
            run_id = await start_run(
                principal,
                provider="openai_compatible",
                model="qwen",
                question="What is down?",
                context={"view": "one-shot"},
            )
        self.assertEqual(run_id, "33333333-3333-3333-3333-333333333333")
        self.assertIn("status", execute.await_args.args[0])
        self.assertEqual(execute.await_args.args[-1], {"view": "one-shot"})

    async def test_completion_only_transitions_an_active_run(self):
        value = InternalRunCompletion.model_validate(
            {
                "run_id": "33333333-3333-3333-3333-333333333333",
                "status": "completed",
                "answer": "Healthy.",
                "tool_calls": [],
            }
        )
        execute = AsyncMock(return_value="UPDATE 1")
        with patch("app.investigations.store.postgres.execute", new=execute):
            self.assertTrue(await finish_run(value))
        self.assertIn("status='running'", execute.await_args.args[0])

    async def test_public_rows_are_plain_mappings_for_response_validation(self):
        class AsyncpgRecordLike:
            """asyncpg.Record has keys/items but is not a Mapping subclass."""

            def __init__(self, value):
                self.value = value

            def __getitem__(self, key):
                return self.value[key]

            def __iter__(self):
                return iter(self.value.values())

            def __len__(self):
                return len(self.value)

            def keys(self):
                return self.value.keys()

            def items(self):
                return self.value.items()

        now = datetime.now(timezone.utc)
        record = AsyncpgRecordLike(
            {
                "id": "33333333-3333-3333-3333-333333333333",
                "status": "completed",
                "question": "Is the fleet healthy?",
                "answer": "The CI fleet is healthy.",
                "context": {"view": "one-shot"},
                "tool_calls": [{"tool": "get_fleet_status"}],
                "prompt_tokens": 10,
                "output_tokens": 5,
                "latency_ms": 20,
                "stopped_because": "completed",
                "error": None,
                "model": "ci-model",
                "provider": "openai_compatible",
                "created_at": now,
                "completed_at": now,
            }
        )
        with (
            patch(
                "app.investigations.store.postgres.fetch",
                new=AsyncMock(return_value=[record]),
            ),
            patch(
                "app.investigations.store.postgres.fetchrow",
                new=AsyncMock(return_value=record),
            ),
        ):
            listed = await list_public_runs(
                "22222222-2222-2222-2222-222222222222", 1
            )
            fetched = await get_public_run(
                "22222222-2222-2222-2222-222222222222",
                "33333333-3333-3333-3333-333333333333",
            )

        self.assertIsInstance(listed[0], dict)
        self.assertIsInstance(fetched, dict)
        TypeAdapter(list[InvestigationPublic]).validate_python(listed)
        InvestigationPublic.model_validate(fetched)


class InvestigationToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_oversized_tool_results_fail_closed_with_scope_guidance(self):
        result = _bounded_tool_result(
            {
                "query": "safe query",
                "rows": 10_000,
                "values": ["x" * 1000 for _ in range(2000)],
            }
        )
        self.assertTrue(result["truncated"])
        self.assertIn("specific service", result["error"])
        self.assertEqual(result["query"], "safe query")
        self.assertNotIn("values", result)

    async def test_compare_window_reads_current_day_and_week_baselines(self):
        frame = Frame(
            ref_id="copilot",
            fields=[
                Field_("time", "time", values=[1]),
                Field_("value", "number", values=[2.0]),
            ],
            meta={"executed_query": "scoped expression"},
        )
        query = AsyncMock(side_effect=[frame, frame, frame])
        with patch(
            "app.investigations.tooling._prometheus_at",
            new=query,
        ):
            result = await _compare(
                "22222222-2222-2222-2222-222222222222",
                Tenancy("org", "main"),
                CompareArguments(
                    service="checkout",
                    signal="latency_p99",
                    minutes=30,
                ),
            )

        ends = [call.kwargs["end"] for call in query.await_args_list]
        self.assertEqual(ends[0] - ends[1], timedelta(hours=24))
        self.assertEqual(ends[0] - ends[2], timedelta(days=7))
        self.assertEqual(
            set(result["windows"]),
            {"current", "previous_day", "previous_week"},
        )
        self.assertEqual(result["rows"], 3)

    async def test_runbook_search_does_not_follow_file_symlinks_outside_mount(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "runbooks"
            root.mkdir()
            outside = Path(directory) / "private.md"
            outside.write_text("never-expose-this-marker", encoding="utf-8")
            (root / "linked.md").symlink_to(outside)
            with patch(
                "app.investigations.tooling.settings",
                SimpleNamespace(runbooks_dir=str(root)),
            ):
                result = await _runbooks(
                    RunbookArguments(question="never expose this marker")
                )
        self.assertEqual(result["rows"], 0)
        self.assertEqual(result["matches"], [])


class _UpstreamResponse:
    status_code = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def aiter_bytes(self):
        yield (
            b'event: done\ndata: {"type":"done","answer":"Healthy.",'
            b'"evidence":[]}\n\n'
        )


class _UpstreamClient:
    def __init__(self, order):
        self.order = order

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def stream(self, *_args, **_kwargs):
        self.order.append("copilot")
        return _UpstreamResponse()


class InvestigationStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_stream_creates_run_before_calling_copilot(self):
        order = []

        async def create(*_args, **_kwargs):
            order.append("run")
            return "33333333-3333-3333-3333-333333333333"

        principal = Principal(
            user_id="11111111-1111-1111-1111-111111111111",
            login="owner",
            name="Owner",
            kind="human",
            org_id="22222222-2222-2222-2222-222222222222",
            org_slug="main",
            role="owner",
        )
        provider = SimpleNamespace(
            enabled=True,
            api_key_configured=True,
            provider="openai_compatible",
            model="qwen",
        )
        settings = SimpleNamespace(
            internal_token="internal-secret",
            copilot_url="http://copilot:8081",
            catalog_dir="/does/not/exist",
        )
        with (
            patch(
                "app.routers.investigations.get_public_provider",
                new=AsyncMock(return_value=provider),
            ),
            patch(
                "app.routers.investigations.start_run",
                new=AsyncMock(side_effect=create),
            ),
            patch(
                "app.routers.investigations.audit",
                new=AsyncMock(),
            ) as audit,
            patch(
                "app.routers.investigations.get_public_run",
                new=AsyncMock(return_value={"status": "completed"}),
            ),
            patch(
                "app.routers.investigations.httpx.AsyncClient",
                return_value=_UpstreamClient(order),
            ),
            patch("app.routers.investigations.settings", settings),
        ):
            response = await investigate(
                InvestigationInput(
                    question="Is the fleet healthy?",
                    context={"view": "one-shot"},
                ),
                principal,
            )
            body = b"".join(
                [chunk async for chunk in response.body_iterator]
            )

        self.assertEqual(order, ["run", "copilot"])
        self.assertIn(b"event: accepted", body)
        self.assertIn(b"event: done", body)
        self.assertEqual(audit.await_count, 2)


class PrometheusInstantFrameTests(unittest.IsolatedAsyncioTestCase):
    async def test_instant_vector_keeps_the_returned_sample(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "vector",
                        "result": [
                            {
                                "metric": {"__name__": "up", "job": "api"},
                                "value": [1785326400.125, "1"],
                            }
                        ],
                    },
                },
            )

        datasource = PrometheusDatasource(
            "prom",
            "Prometheus",
            "https://prometheus.example",
            {"timeout_s": 5, "tls_verify": True},
            {},
        )
        await datasource._client.aclose()
        datasource._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        )
        end = datetime(2026, 7, 29, 12, 0, 1, tzinfo=timezone.utc)
        try:
            frame = await datasource.query_range(
                QueryRequest(
                    ref_id="A",
                    expr="up",
                    start=end - timedelta(minutes=5),
                    end=end,
                    instant=True,
                ),
                Tenancy("", "", enforced=False),
            )
        finally:
            await datasource.aclose()
        self.assertEqual(frame.rows, 1)
        self.assertEqual(frame.fields[1].values, [1.0])
        self.assertTrue(frame.meta["instant"])


if __name__ == "__main__":
    unittest.main()
