from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch

MODULE_PATH = Path(__file__).parents[1] / "agent.py"
SPEC = importlib.util.spec_from_file_location("sreagent_fleet_agent", MODULE_PATH)
agent = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(agent)


class FleetAgentTests(unittest.TestCase):
    def test_control_plane_url_is_bounded_to_http(self):
        self.assertEqual(
            agent._heartbeat_url("https://sre.example/api/v1/"),
            "https://sre.example/api/v1/fleet/heartbeat",
        )
        with self.assertRaises(ValueError):
            agent._heartbeat_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            agent._heartbeat_url("https://operator:secret@sre.example/api/v1")

    def test_custom_probe_inventory_is_validated(self):
        raw = (
            '[{"uid":"custom","name":"Custom Agent","kind":"collector",'
            '"endpoint":"http://custom:9000/health"}]'
        )
        with patch.dict(os.environ, {"SREAGENT_AGENT_PROBES": raw}, clear=False):
            probes = agent._probes()
        self.assertEqual(probes[0]["uid"], "custom")

        with patch.dict(
            os.environ,
            {"SREAGENT_AGENT_PROBES": '[{"uid":"bad","endpoint":"file:///tmp/x"}]'},
            clear=False,
        ):
            with self.assertRaises(ValueError):
                agent._probes()
        with patch.dict(
            os.environ,
            {
                "SREAGENT_AGENT_PROBES": (
                    '[{"uid":"../bad","name":"Bad","kind":"collector",'
                    '"endpoint":"http://bad:9000/health"}]'
                )
            },
            clear=False,
        ):
            with self.assertRaises(ValueError):
                agent._probes()

    def test_payload_rolls_agent_failure_up_to_server(self):
        probes = [
            {"uid": "a", "name": "A", "kind": "metrics", "endpoint": "http://a/"},
            {"uid": "b", "name": "B", "kind": "logs", "endpoint": "http://b/"},
        ]
        reports = [
            {**probes[0], "status": "healthy", "message": "ok"},
            {**probes[1], "status": "unhealthy", "message": "timeout"},
        ]
        with (
            patch.object(agent, "_probe", side_effect=reports),
            patch.object(agent, "_read_os_release", return_value=("Linux", "1")),
            patch.object(agent, "_read_hostname", return_value="host-1"),
            patch.object(agent, "_cpu_cores", return_value=8),
            patch.object(agent, "_memory_bytes", return_value=1024),
        ):
            payload = agent._payload(probes)
        self.assertEqual(payload["status"], "degraded")
        self.assertEqual(payload["hostname"], "host-1")
        self.assertEqual(len(payload["agents"]), 2)
