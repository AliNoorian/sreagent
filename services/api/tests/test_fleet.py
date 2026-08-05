from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.fleet.models import FleetHeartbeat, ServerInput
from app.fleet.store import (
    effective_status,
    fleet_history,
    fleet_snapshot,
    history_retention_days,
    stale_after_seconds,
)
from app.routers.users import UserCreate, UserUpdate, create_user


class FleetModelTests(unittest.TestCase):
    def test_server_accepts_agent_inventory(self):
        value = ServerInput.model_validate(
            {
                "uid": "prod-app-01",
                "name": "Production application host",
                "environment": "production",
                "site": "dc1",
                "agents": [
                    {
                        "uid": "alloy",
                        "name": "Grafana Alloy",
                        "kind": "collector",
                        "version": "1.18.0",
                        "endpoint": "http://alloy:12345/-/ready",
                    }
                ],
            }
        )
        self.assertEqual(value.uid, "prod-app-01")
        self.assertEqual(value.agents[0].kind, "collector")

    def test_agent_uids_must_be_unique_per_server(self):
        with self.assertRaises(ValidationError):
            ServerInput.model_validate(
                {
                    "uid": "prod-app-01",
                    "name": "Production application host",
                    "agents": [
                        {"uid": "alloy", "name": "A", "kind": "collector"},
                        {"uid": "alloy", "name": "B", "kind": "collector"},
                    ],
                }
            )

    def test_agent_endpoint_rejects_embedded_credentials(self):
        with self.assertRaises(ValidationError):
            ServerInput.model_validate(
                {
                    "uid": "prod-app-01",
                    "name": "Production application host",
                    "agents": [
                        {
                            "uid": "alloy",
                            "name": "Grafana Alloy",
                            "kind": "collector",
                            "endpoint": "http://operator:secret@alloy:12345/-/ready",
                        }
                    ],
                }
            )

    def test_heartbeat_rejects_duplicate_agent_reports(self):
        with self.assertRaises(ValidationError):
            FleetHeartbeat.model_validate(
                {
                    "agents": [
                        {"uid": "alloy", "status": "healthy"},
                        {"uid": "alloy", "status": "unhealthy"},
                    ]
                }
            )

    def test_effective_status_marks_stale_heartbeat_offline(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(
            effective_status("healthy", now - timedelta(seconds=121), True, now, 120),
            "offline",
        )
        self.assertEqual(
            effective_status("healthy", now - timedelta(seconds=30), True, now, 120),
            "healthy",
        )
        self.assertEqual(
            effective_status("healthy", now, False, now, 120),
            "disabled",
        )
        self.assertEqual(
            effective_status("offline", None, True, now, 120),
            "offline",
        )
        self.assertEqual(
            effective_status("unknown", None, True, now, 120),
            "unknown",
        )

    def test_invalid_stale_window_falls_back_safely(self):
        with patch.dict(
            "os.environ", {"SREAGENT_FLEET_STALE_AFTER_S": "not-a-number"}
        ):
            self.assertEqual(stale_after_seconds(), 120)

    def test_history_retention_is_bounded(self):
        with patch.dict(
            "os.environ", {"SREAGENT_FLEET_HISTORY_RETENTION_DAYS": "9999"}
        ):
            self.assertEqual(history_retention_days(), 365)
        with patch.dict(
            "os.environ", {"SREAGENT_FLEET_HISTORY_RETENTION_DAYS": "invalid"}
        ):
            self.assertEqual(history_retention_days(), 30)


class FleetSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_snapshot_rolls_unhealthy_agent_up_to_degraded_server(self):
        now = datetime.now(timezone.utc)
        server = {
            "id": "11111111-1111-1111-1111-111111111111",
            "org_id": "22222222-2222-2222-2222-222222222222",
            "uid": "prod-app-01",
            "name": "Production App 01",
            "hostname": "app01",
            "address": "10.0.1.20",
            "environment": "production",
            "site": "dc1",
            "description": "",
            "os_name": "Linux",
            "os_version": "24.04",
            "architecture": "x86_64",
            "cpu_cores": 8,
            "memory_bytes": 16 * 1024**3,
            "labels": {},
            "enabled": True,
            "health_status": "healthy",
            "health_message": "Host is reachable.",
            "token_prefix": "sre_fleet_prefix",
            "last_heartbeat_at": now,
            "created_at": now,
            "updated_at": now,
        }
        fleet_agent = {
            "id": "33333333-3333-3333-3333-333333333333",
            "server_id": server["id"],
            "uid": "alloy",
            "name": "Grafana Alloy",
            "kind": "collector",
            "version": "1.18.0",
            "endpoint": "http://alloy:12345/-/ready",
            "capabilities": ["logs", "metrics", "traces"],
            "metadata": {},
            "enabled": True,
            "health_status": "unhealthy",
            "health_message": "HTTP 503",
            "last_seen_at": now,
            "created_at": now,
            "updated_at": now,
        }
        with patch(
            "app.fleet.store.postgres.fetch",
            new=AsyncMock(side_effect=[[server], [fleet_agent]]),
        ):
            snapshot = await fleet_snapshot(server["org_id"])
        self.assertEqual(snapshot.servers[0].status, "degraded")
        self.assertIn("unhealthy or offline", snapshot.servers[0].message)
        self.assertEqual(snapshot.summary.attention_servers, 1)
        self.assertEqual(snapshot.summary.attention_agents, 1)


class FleetHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_history_builds_server_and_agent_series(self):
        now = datetime.now(timezone.utc)
        server_id = "11111111-1111-1111-1111-111111111111"
        agent_id = "33333333-3333-3333-3333-333333333333"
        rows = [
            {
                "server_id": server_id,
                "observed_at": now - timedelta(minutes=5),
                "server_status": "degraded",
                "server_message": "Collector needs attention.",
                "server_uid": "prod-app-01",
                "server_name": "Production App 01",
                "agents": [
                    {
                        "id": agent_id,
                        "uid": "alloy",
                        "name": "Grafana Alloy",
                        "kind": "collector",
                        "status": "unhealthy",
                        "message": "HTTP 503",
                    }
                ],
            },
            {
                "server_id": server_id,
                "observed_at": now - timedelta(minutes=1),
                "server_status": "healthy",
                "server_message": "Ready.",
                "server_uid": "prod-app-01",
                "server_name": "Production App 01",
                "agents": [
                    {
                        "id": agent_id,
                        "uid": "alloy",
                        "name": "Grafana Alloy",
                        "kind": "collector",
                        "status": "healthy",
                        "message": "Ready.",
                    }
                ],
            },
        ]
        with patch("app.fleet.store.postgres.fetch", new=AsyncMock(return_value=rows)):
            result = await fleet_history(
                "22222222-2222-2222-2222-222222222222",
                now - timedelta(hours=1),
                now,
                max_points=120,
            )

        self.assertEqual(result.resolution_seconds, 30)
        self.assertEqual(len(result.series), 2)
        server = next(item for item in result.series if item.entity_type == "server")
        agent = next(item for item in result.series if item.entity_type == "agent")
        self.assertEqual([point.status for point in server.points], ["degraded", "healthy"])
        self.assertEqual(agent.server_uid, "prod-app-01")
        self.assertEqual(agent.points[0].message, "HTTP 503")

    async def test_history_rejects_ranges_beyond_retention(self):
        now = datetime.now(timezone.utc)
        with patch.dict(
            "os.environ", {"SREAGENT_FLEET_HISTORY_RETENTION_DAYS": "7"}
        ):
            with self.assertRaisesRegex(ValueError, "7-day retention"):
                await fleet_history(
                    "22222222-2222-2222-2222-222222222222",
                    now - timedelta(days=8),
                    now,
                )


class UserAdministrationModelTests(unittest.TestCase):
    def test_new_user_accepts_each_builtin_role(self):
        for role in ("viewer", "editor", "admin", "owner"):
            value = UserCreate.model_validate(
                {
                    "login": f"user-{role}",
                    "name": role.title(),
                    "email": f"{role}@example.com",
                    "password": "long-test-password",
                    "role": role,
                }
            )
            self.assertEqual(value.role, role)

    def test_login_and_email_validation(self):
        with self.assertRaises(ValidationError):
            UserCreate.model_validate(
                {
                    "login": "../operator",
                    "name": "Operator",
                    "password": "long-test-password",
                }
            )
        with self.assertRaises(ValidationError):
            UserUpdate.model_validate({"email": "not-an-email"})


class UserAdministrationPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_cannot_create_an_owner(self):
        value = UserCreate.model_validate(
            {
                "login": "next-owner",
                "name": "Next Owner",
                "password": "long-test-password",
                "role": "owner",
            }
        )
        principal = SimpleNamespace(role="admin")
        with self.assertRaises(HTTPException) as raised:
            await create_user(value, principal)
        self.assertEqual(raised.exception.status_code, 403)
