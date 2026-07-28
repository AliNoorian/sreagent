from __future__ import annotations

import hashlib
import hmac
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from pydantic import ValidationError

from app.alerting.delivery import _MAX_BODY, execute_channel, render_template, route_matches
from app.alerting.models import ChannelInput, RouteInput
from app.alerting.store import _redact_destination


class TemplateAndRouteTests(unittest.TestCase):
    def test_template_has_no_expression_execution(self):
        payload = {"status": "firing", "commonLabels": {"service": "checkout"}}
        rendered = render_template(
            '{"status": {{ status | json }}, "labels": {{ commonLabels | json }}}',
            payload,
        )
        self.assertEqual(
            json.loads(rendered),
            {"status": "firing", "labels": {"service": "checkout"}},
        )

    def test_template_rejects_unrecognized_expression_syntax(self):
        with self.assertRaisesRegex(ValueError, "unresolved expression"):
            render_template('{"value": "{{ 1 + 1 }}"}', {})

    def test_payload_braces_are_rendered_as_data(self):
        self.assertEqual(
            render_template("{{ message | text }}", {"message": "{{ not evaluated }}"}),
            "{{ not evaluated }}",
        )

    def test_channel_rejects_unknown_template_roots(self):
        with self.assertRaises(ValidationError):
            ChannelInput.model_validate(
                {
                    "uid": "unsafe",
                    "name": "Unsafe",
                    "url": "https://hooks.example",
                    "body_template": "{{ __class__.__mro__ }}",
                }
            )

    def test_rendered_body_is_bounded(self):
        with self.assertRaisesRegex(ValueError, "exceeds 2 MiB"):
            render_template(
                "{{ event | text }}{{ event | text }}",
                {"event": "x" * (_MAX_BODY // 2 + 1)},
            )

    def test_matchers_support_equality_regex_and_negation(self):
        labels = {"severity": "page", "service": "checkout"}
        self.assertTrue(
            route_matches(
                [
                    {"name": "severity", "value": "page", "is_regex": False, "is_equal": True},
                    {"name": "service", "value": "check.*", "is_regex": True, "is_equal": True},
                ],
                labels,
            )
        )
        self.assertTrue(
            route_matches(
                [{"name": "environment", "value": "dev", "is_regex": False, "is_equal": False}],
                labels,
            )
        )

    def test_route_requires_at_least_one_channel(self):
        with self.assertRaises(ValidationError):
            RouteInput.model_validate({"name": "page", "channel_ids": []})

    def test_channel_rejects_header_injection_in_content_type(self):
        with self.assertRaises(ValidationError):
            ChannelInput.model_validate(
                {
                    "uid": "bad-content",
                    "name": "Bad content type",
                    "url": "https://hooks.example",
                    "content_type": "application/json\r\nX-Evil: true",
                }
            )

    def test_webhook_destination_path_is_redacted(self):
        self.assertEqual(
            _redact_destination("https://hooks.example/services/TOKEN/SECRET"),
            "https://hooks.example/…",
        )


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_delivery_adds_idempotency_auth_and_hmac(self):
        seen = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            body = await request.aread()
            seen.update(
                {
                    "body": body,
                    "authorization": request.headers.get("Authorization"),
                    "idempotency": request.headers.get("Idempotency-Key"),
                    "signature": request.headers.get("X-SREAgent-Signature"),
                }
            )
            return httpx.Response(202, text="accepted")

        channel = {
            "config": {
                "url": "https://hooks.example/alerts",
                "method": "POST",
                "content_type": "application/json",
                "headers": {},
                "body_template": '{"status": {{ status | json }}}',
                "timeout_s": 5,
                "success_codes": [202],
                "tls_verify": True,
            },
            "secret_values": {
                "auth_type": "bearer",
                "bearer_token": "token",
                "hmac_secret": "signing",
            },
        }
        with patch(
            "app.alerting.delivery.validate_outbound_target",
            new=AsyncMock(return_value=channel["config"]["url"]),
        ):
            result = await execute_channel(
                channel,
                {"status": "firing"},
                "delivery-1",
                transport=httpx.MockTransport(handler),
            )
        self.assertTrue(result.ok)
        self.assertEqual(seen["authorization"], "Bearer token")
        self.assertEqual(seen["idempotency"], "delivery-1")
        expected = hmac.new(b"signing", seen["body"], hashlib.sha256).hexdigest()
        self.assertEqual(seen["signature"], f"sha256={expected}")

    async def test_5xx_is_retryable_but_redirect_is_not_followed(self):
        for code, retryable in [(503, True), (302, False)]:
            async def handler(_request: httpx.Request, status=code) -> httpx.Response:
                return httpx.Response(status)

            channel = {
                "config": {
                    "url": "https://hooks.example/alerts",
                    "method": "POST",
                    "content_type": "application/json",
                    "headers": {},
                    "body_template": "{}",
                    "timeout_s": 5,
                    "success_codes": [200],
                    "tls_verify": True,
                },
                "secret_values": {"auth_type": "none"},
            }
            with patch(
                "app.alerting.delivery.validate_outbound_target",
                new=AsyncMock(return_value=channel["config"]["url"]),
            ):
                result = await execute_channel(
                    channel, {}, "delivery", transport=httpx.MockTransport(handler)
                )
            self.assertEqual(result.retryable, retryable)
