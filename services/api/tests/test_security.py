from __future__ import annotations

import ipaddress
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.security.crypto import decrypt_json, encrypt_json
from app.security.outbound import (
    OutboundPolicyError,
    _allowed_ip,
    normalize_base_url,
    validate_outbound_target,
    validate_uid,
)


class CryptoTests(unittest.TestCase):
    @patch("app.security.crypto._raw_keys", return_value=["unit-test-key"])
    def test_round_trip_and_ciphertext_does_not_contain_secret(self, _keys):
        encrypted = encrypt_json({"bearer_token": "top-secret"})
        self.assertNotIn(b"top-secret", encrypted)
        self.assertEqual(decrypt_json(encrypted), {"bearer_token": "top-secret"})

    @patch("app.security.crypto._raw_keys", return_value=["new-key", "old-key"])
    def test_keyring_reads_ciphertext_written_with_old_key(self, _keys):
        with patch("app.security.crypto._raw_keys", return_value=["old-key"]):
            encrypted = encrypt_json({"password": "secret"})
        self.assertEqual(decrypt_json(encrypted), {"password": "secret"})


class OutboundPolicyTests(unittest.TestCase):
    def test_base_url_normalization(self):
        self.assertEqual(
            normalize_base_url("http://10.1.16.12:9090/"),
            "http://10.1.16.12:9090",
        )
        with self.assertRaises(OutboundPolicyError):
            normalize_base_url("http://user:password@prometheus:9090")
        with self.assertRaises(OutboundPolicyError):
            normalize_base_url("http://prometheus:9090?token=secret")
        with self.assertRaises(OutboundPolicyError):
            normalize_base_url("file:///etc/passwd")
        with self.assertRaises(OutboundPolicyError):
            normalize_base_url("http://prometheus:not-a-port")
        with self.assertRaises(OutboundPolicyError):
            normalize_base_url("http://prometheus:9090/path with spaces")

    def test_uids_are_safe_identifiers(self):
        self.assertEqual(validate_uid("prod-prometheus"), "prod-prometheus")
        with self.assertRaises(OutboundPolicyError):
            validate_uid("../prometheus")

    def test_private_ip_requires_explicit_cidr(self):
        module = "app.security.outbound.settings"
        with patch(module, SimpleNamespace(outbound_allow_cidrs=(), outbound_allow_hosts=())):
            self.assertFalse(_allowed_ip(ipaddress.ip_address("10.1.16.12")))
            self.assertTrue(_allowed_ip(ipaddress.ip_address("1.1.1.1")))
        with patch(
            module,
            SimpleNamespace(
                outbound_allow_cidrs=("10.1.16.12/32",), outbound_allow_hosts=()
            ),
        ):
            self.assertTrue(_allowed_ip(ipaddress.ip_address("10.1.16.12")))

    def test_resource_specific_cidr_does_not_require_global_environment_change(self):
        module = "app.security.outbound.settings"
        with patch(
            module,
            SimpleNamespace(outbound_allow_cidrs=(), outbound_allow_hosts=()),
        ):
            self.assertTrue(
                _allowed_ip(
                    ipaddress.ip_address("10.1.16.12"),
                    ("10.1.16.12/32",),
                )
            )
            self.assertFalse(
                _allowed_ip(
                    ipaddress.ip_address("10.1.16.13"),
                    ("10.1.16.12/32",),
                )
            )

    def test_metadata_and_loopback_stay_blocked(self):
        module = "app.security.outbound.settings"
        with patch(
            module,
            SimpleNamespace(
                outbound_allow_cidrs=("0.0.0.0/0", "::/0"), outbound_allow_hosts=()
            ),
        ):
            self.assertFalse(_allowed_ip(ipaddress.ip_address("169.254.169.254")))
            self.assertFalse(_allowed_ip(ipaddress.ip_address("127.0.0.1")))


class OutboundResolutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_allowlisted_hostname_cannot_alias_loopback(self):
        fake_loop = SimpleNamespace(
            getaddrinfo=AsyncMock(
                return_value=[
                    (2, 1, 6, "", ("127.0.0.1", 0)),
                ]
            )
        )
        with (
            patch("app.security.outbound.asyncio.get_running_loop", return_value=fake_loop),
            patch(
                "app.security.outbound.settings",
                SimpleNamespace(
                    outbound_allow_cidrs=(),
                    outbound_allow_hosts=("internal.example",),
                ),
            ),
        ):
            with self.assertRaisesRegex(OutboundPolicyError, "permanently blocks"):
                await validate_outbound_target("http://internal.example:9090")
