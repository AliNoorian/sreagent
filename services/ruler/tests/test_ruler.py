from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml

from ruler import load_catalog, render_catalog


class CatalogTests(unittest.TestCase):
    def test_repository_catalog_renders_prometheus_rules(self):
        root = Path(__file__).parents[3] / "catalog" / "services"
        slos = load_catalog(root)
        self.assertEqual({slo.name for slo in slos}, {"availability", "latency"})

        document = yaml.safe_load(render_catalog(root))
        groups = document["groups"]
        self.assertEqual(len(groups), 4)
        expressions = [
            rule["expr"]
            for group in groups
            for rule in group["rules"]
            if rule.get("record") == "slo:error_ratio"
        ]
        self.assertTrue(expressions)
        self.assertTrue(all("or vector(0)" in expression for expression in expressions))
        alerts = [
            rule["expr"]
            for group in groups
            for rule in group["rules"]
            if "alert" in rule
        ]
        self.assertTrue(alerts)
        self.assertTrue(all("and ignoring(window)" in expression for expression in alerts))

    def test_span_predicates_are_skipped_instead_of_emitted_as_promql(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "legacy.yaml").write_text(
                """
metadata: {name: checkout, tier: 0, owner: payments}
spec:
  runbook: runbooks/checkout.md
  slos:
    - name: availability
      objective: 99.9
      window: 30d
      indicator: {source: spans, good: "status = 'ok'", total: "1"}
""",
                encoding="utf-8",
            )
            self.assertEqual(load_catalog(directory), [])

    def test_zero_error_budget_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "bad.yaml").write_text(
                """
metadata: {name: checkout, tier: 0}
spec:
  slos:
    - name: impossible
      objective: 100
      window: 30d
      indicator:
        source: prometheus
        good: requests_total
        total: requests_total
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "between 0 and 100"):
                load_catalog(directory)


if __name__ == "__main__":
    unittest.main()
