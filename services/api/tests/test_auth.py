from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from fastapi import Response
from starlette.requests import Request

from app.auth.rbac import issue_session


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_issue_updates_last_seen_atomically(self):
        request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/v1/auth/login",
                "headers": [(b"user-agent", b"unit-test")],
                "client": ("127.0.0.1", 12345),
            }
        )
        response = Response()
        execute = AsyncMock()
        with patch("app.auth.rbac.postgres.execute", new=execute):
            await issue_session(
                response,
                "11111111-1111-1111-1111-111111111111",
                "22222222-2222-2222-2222-222222222222",
                request,
                mfa_satisfied=True,
            )

        query = execute.await_args.args[0]
        self.assertIn("INSERT INTO sessions", query)
        self.assertIn("UPDATE users SET last_seen_at=now()", query)
        cookies = response.headers.getlist("set-cookie")
        self.assertTrue(any("sreagent_session=" in value for value in cookies))
        self.assertTrue(any("sreagent_csrf=" in value for value in cookies))
