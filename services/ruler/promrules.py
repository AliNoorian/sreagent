"""SLO → Prometheus rules.

SREAgent can evaluate burn rates itself (see `burnrate.py`), but when your
metrics already live in Prometheus the better answer is to push the maths down
into Prometheus as recording rules. Reasons:

  * ratio windows get precomputed once per interval instead of on every
    dashboard render, so a 30-day burn window costs nothing to display
  * the rules survive SREAgent being down, which matters because a monitoring
    system that stops alerting when its own UI restarts is not monitoring
  * Alertmanager already solves grouping, inhibition, silencing and delivery,
    and reimplementing it would be a bad use of everyone's time

So: SREAgent owns the *definition* (catalog YAML), generates the rule files,
and reconciles them via the rules API or a mounted ConfigMap. Prometheus owns
the evaluation. SREAgent reads the resulting series back for the burn ladder.

This is the same shape as Sloth and Pyrra. Where it differs: the generated
alerts carry the catalog's ownership, tier and runbook as labels, so routing
in Alertmanager is derived rather than maintained by hand, and the copilot gets
a runbook link with zero extra lookup.
"""

from __future__ import annotations

import json
import textwrap
from dataclasses import dataclass
from urllib.parse import quote

import yaml

# (long window, short window, burn factor, severity)
LADDER = [
    ("1h",  "5m",  14.4, "page"),
    ("6h",  "30m",  6.0, "page"),
    ("24h", "2h",   3.0, "ticket"),
    ("3d",  "6h",   1.0, "ticket"),
]
WINDOWS = ["5m", "30m", "1h", "2h", "6h", "24h", "3d"]


@dataclass
class SLO:
    service: str
    name: str
    objective: float          # 99.9
    window_days: int
    good_expr: str            # a PromQL counter expression, or a LogQL one for Loki-backed SLIs
    total_expr: str
    tier: int
    owner: str
    runbook: str
    source: str = "prometheus"

    @property
    def id(self) -> str:
        return f"{self.service}:{self.name}"

    @property
    def budget(self) -> float:
        return 1 - self.objective / 100


def _label(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def recording_rules(slo: SLO) -> dict:
    """One error-ratio series per window, plus the objective as a series so
    dashboards and alerts never hardcode the number in two places."""
    rules = []
    for window in WINDOWS + [f"{slo.window_days}d"]:
        good = f"(sum(rate({slo.good_expr}[{window}])) or vector(0))"
        total = f"(sum(rate({slo.total_expr}[{window}])) or vector(0))"
        rules.append({
            "record": "slo:error_ratio",
            "expr": textwrap.dedent(f"""
                clamp_max(
                  clamp_min(
                    ({total} - {good})
                    /
                    clamp_min({total}, 0.000000000001),
                    0
                  ),
                  1
                )
            """).strip(),
            "labels": {
                "window": window, "service": slo.service, "slo": slo.name,
                "tier": str(slo.tier), "owner": slo.owner,
            },
        })

    rules.append({
        "record": "slo:objective",
        "expr": f"{slo.objective / 100:.12g}",
        "labels": {"service": slo.service, "slo": slo.name},
    })

    # Burn rate = error ratio ÷ budget. Recording it separately means the
    # dashboard, the alert and the copilot all read the same number.
    rules.append({
        "record": "slo:burn_rate",
        "expr": (
            f"slo:error_ratio{{service={_label(slo.service)},slo={_label(slo.name)}}} "
            f"/ {slo.budget:.12g}"
        ),
        "labels": {"service": slo.service, "slo": slo.name},
    })

    # Remaining budget over the full SLO window, as a fraction. This is what
    # the gauge on every dashboard reads.
    rules.append({
        "record": "slo:budget_remaining",
        "expr": (
            f"clamp_min(1 - (slo:error_ratio{{service={_label(slo.service)},"
            f"slo={_label(slo.name)},window={_label(f'{slo.window_days}d')}}} "
            f"/ {slo.budget:.12g}), 0)"
        ),
        "labels": {"service": slo.service, "slo": slo.name},
    })
    return {"name": f"slo:{slo.id}:recordings", "interval": "30s", "rules": rules}


def alerting_rules(slo: SLO) -> dict:
    """Multiwindow multi-burn-rate alerts. Both windows must exceed the factor,
    which is what prevents flapping and prevents an alert staying latched after
    recovery."""
    rules = []
    for long_w, short_w, factor, severity in LADDER:
        selector = f"service={_label(slo.service)},slo={_label(slo.name)}"
        rules.append({
            "alert": f"SLOBurn{severity.title()}{long_w}",
            "expr": (
                f'slo:burn_rate{{{selector},window="{long_w}"}} > {factor}\n'
                f'and ignoring(window)\n'
                f'slo:burn_rate{{{selector},window="{short_w}"}} > {factor}'
            ),
            # Short `for` on purpose: the short window already provides the
            # confirmation that a `for` clause normally buys, and adding both
            # just delays the page.
            "for": "2m" if severity == "page" else "15m",
            "labels": {
                "severity": severity,
                "service": slo.service,
                "slo": slo.name,
                "tier": str(slo.tier),
                "owner": slo.owner,
                "long_window": long_w,
                "short_window": short_w,
                # Routing key. Alertmanager routes on this alone, so adding a
                # service to the catalog never means editing Alertmanager.
                "route": f"tier{slo.tier}-{severity}",
            },
            "annotations": {
                "summary": (
                    f"{slo.service} {slo.name} SLO burning "
                    f"{{{{ $value | printf \"%.1f\" }}}}x over {long_w}"
                ),
                "description": (
                    f"Both the {long_w} and {short_w} windows exceeded the "
                    f"{factor:g}x burn threshold. Review remaining budget and "
                    "recent changes in SREAgent."
                ),
                "runbook_url": slo.runbook,
                "sreagent_url": (
                    f"/watch/{quote(slo.service, safe='')}?"
                    f"focus=slo:{quote(slo.name, safe='')}&from=now-6h"
                ),
                # The copilot picks this up and starts an investigation the
                # moment the alert fires, so a first pass is waiting when the
                # human opens the page.
                "sreagent_investigate": "true",
            },
        })
    return {"name": f"slo:{slo.id}:alerts", "rules": rules}


def loki_sli_to_prometheus(slo: SLO) -> dict:
    """Log-derived SLIs.

    Loki can emit recording rules into a Prometheus-compatible ruler, so an SLI
    defined over logs produces the same `slo:error_ratio` series as one defined
    over metrics. The burn-rate engine downstream cannot tell the difference,
    which is the point — teams whose only reliable signal is an nginx access log
    get real SLOs without instrumenting anything.
    """
    return {
        "name": f"slo:{slo.id}:loki",
        "interval": "1m",
        "rules": [
            {
                "record": "slo:events_total",
                "expr": f'sum(count_over_time({slo.total_expr}[1m]))',
                "labels": {"service": slo.service, "slo": slo.name, "result": "total"},
            },
            {
                "record": "slo:events_total",
                "expr": f'sum(count_over_time({slo.good_expr}[1m]))',
                "labels": {"service": slo.service, "slo": slo.name, "result": "good"},
            },
        ],
    }


def render(slos: list[SLO]) -> str:
    groups = []
    for slo in slos:
        if slo.source == "loki":
            groups.append(loki_sli_to_prometheus(slo))
        groups.append(recording_rules(slo))
        groups.append(alerting_rules(slo))
    try:
        from promql_parser import parse
    except ImportError:  # Developer-only fallback; the runtime image pins it.
        parse = None
    if parse is not None:
        for group in groups:
            for rule in group["rules"]:
                try:
                    parse(rule["expr"])
                except Exception as exc:
                    name = rule.get("alert") or rule.get("record") or "unnamed rule"
                    raise ValueError(
                        f"Generated PromQL is invalid in {group['name']}/{name}: {exc}"
                    ) from exc
    header = (
        "# Generated by SREAgent from catalog/services/*.yaml — do not edit.\n"
        "# Regenerate with: PYTHONPATH=services/ruler python -m ruler render\n"
    )
    return header + yaml.safe_dump({"groups": groups}, sort_keys=False, width=100)


def alertmanager_routes(tiers: list[int]) -> dict:
    """Routing derived from the catalog. Tier decides urgency; owner decides
    destination; nothing here is hand-maintained."""
    return {
        "route": {
            "receiver": "default",
            "group_by": ["service", "slo"],
            "group_wait": "30s",
            "group_interval": "5m",
            "repeat_interval": "4h",
            "routes": [
                {"matchers": [f'route="tier{t}-page"'],
                 "receiver": f"tier{t}-page",
                 "group_wait": "10s" if t == 0 else "30s",
                 "repeat_interval": "1h" if t == 0 else "4h"}
                for t in tiers
            ] + [
                {"matchers": [f'route="tier{t}-ticket"'], "receiver": "tickets",
                 "group_interval": "1h", "repeat_interval": "24h"}
                for t in tiers
            ],
        },
        "inhibit_rules": [
            # A page for a service suppresses its own tickets. Two notifications
            # for one problem is how people learn to ignore the second one.
            {"source_matchers": ['severity="page"'],
             "target_matchers": ['severity="ticket"'],
             "equal": ["service", "slo"]},
        ],
    }
