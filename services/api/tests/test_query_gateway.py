from __future__ import annotations

import unittest
from datetime import datetime, timezone

from fastapi import HTTPException
from pydantic import ValidationError

from app.routers.query import QueryRequest, guard, render


class QueryGatewayTests(unittest.TestCase):
    def request(self, variables=None) -> QueryRequest:
        return QueryRequest.model_validate(
            {
                "sql": "SELECT 1 FROM sreagent.logs",
                "variables": variables or {},
                "from": datetime(2026, 1, 1, tzinfo=timezone.utc),
                "to": datetime(2026, 1, 2, tzinfo=timezone.utc),
            }
        )

    def test_values_are_bound_not_interpolated(self):
        sql, parameters = render(
            "SELECT count() FROM sreagent.logs "
            "WHERE ts BETWEEN {{from}} AND {{to}} AND service={{service}}",
            self.request({"service": "checkout' OR 1=1 --"}),
        )
        self.assertNotIn("OR 1=1", sql)
        self.assertIn("{sreagent_var_service:String}", sql)
        self.assertEqual(parameters["sreagent_var_service"], "checkout' OR 1=1 --")

    def test_only_allowlisted_tables_are_accepted(self):
        guard("SELECT count() FROM sreagent.logs")
        for sql in (
            "SELECT * FROM system.tables",
            "SELECT * FROM url('https://example.test')",
            "WITH x AS (SELECT * FROM sreagent.logs) SELECT * FROM x",
            "SELECT 1; SELECT * FROM sreagent.logs",
        ):
            with self.assertRaises(HTTPException):
                guard(sql)

    def test_request_bounds_rows_and_requires_forward_time(self):
        payload = self.request().model_dump(by_alias=True)
        payload["max_rows"] = 50_001
        with self.assertRaises(ValidationError):
            QueryRequest.model_validate(payload)

        payload["max_rows"] = 10_000
        payload["to"] = payload["from"]
        with self.assertRaises(ValidationError):
            QueryRequest.model_validate(payload)


if __name__ == "__main__":
    unittest.main()
