"""Multiwindow, multi-burn-rate SLO alerting.

Threshold alerts ("CPU > 80%") page people for things that do not matter and
stay quiet for things that do. Burn-rate alerting pages on one question only:
*at the current rate, will we run out of error budget before we can react?*

The four rules below are the standard fast/slow pairs from the Google SRE
Workbook, tuned so that a page means "a meaningful fraction of the 30-day
budget is being consumed right now" and a ticket means "this will hurt by
the end of the month".

    severity  long window  burn  short window  budget consumed if sustained
    page      1h           14.4  5m            2%  of a 30d budget in 1h
    page      6h            6.0  30m           5%  in 6h
    ticket    24h           3.0  2h            10% in a day
    ticket    72h           1.0  6h            10% in three days

Both windows must be over threshold. The short window is what stops a rule
from staying latched for an hour after the incident is already over.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

log = logging.getLogger("ruler.burnrate")


@dataclass(frozen=True)
class Rule:
    severity: str          # page | ticket
    long_window: timedelta
    short_window: timedelta
    factor: float

    @property
    def label(self) -> str:
        return f"{_human(self.long_window)}/{_human(self.short_window)}@{self.factor:g}x"


def _human(td: timedelta) -> str:
    s = int(td.total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if s % size == 0 and s >= size:
            return f"{s // size}{unit}"
    return f"{s}s"


RULES: tuple[Rule, ...] = (
    Rule("page", timedelta(hours=1), timedelta(minutes=5), 14.4),
    Rule("page", timedelta(hours=6), timedelta(minutes=30), 6.0),
    Rule("ticket", timedelta(hours=24), timedelta(hours=2), 3.0),
    Rule("ticket", timedelta(days=3), timedelta(hours=6), 1.0),
)


@dataclass
class WindowResult:
    label: str
    good: int
    total: int

    @property
    def error_ratio(self) -> float:
        # No traffic is not a violation. Low-traffic services need a synthetic
        # prober or a minimum-volume gate, not a fabricated 100% error rate.
        return 0.0 if self.total == 0 else 1.0 - (self.good / self.total)

    def burn_rate(self, objective: float) -> float:
        budget = 1.0 - (objective / 100.0)
        return 0.0 if budget <= 0 else self.error_ratio / budget


@dataclass
class Decision:
    firing: bool
    severity: str | None
    triggered_by: str | None
    burn_rates: dict[str, float]
    budget_remaining: float
    exhaustion_eta_hours: float | None
    reason: str


def build_sql(indicator: dict, service: str, env: str, window: timedelta) -> str:
    """Turn an SLI definition from the catalog into one counting query.

    Every SLI is a ratio of good events to valid events. Latency SLOs are not
    a different mechanism — they are a ratio where 'good' means 'fast enough'.
    """
    source = indicator["source"]                       # spans | logs | metric_samples
    if source not in {"spans", "logs", "metric_samples"}:
        raise ValueError(f"unsupported SLI source: {source}")

    filter_clause = indicator.get("filter", "1")
    good = indicator["good"]
    total = indicator.get("total", "1")
    seconds = int(window.total_seconds())

    return f"""
        SELECT
            countIf({good})  AS good,
            countIf({total}) AS total
        FROM sreagent.{source}
        WHERE service = '{service}'
          AND env = '{env}'
          AND ts >= now() - INTERVAL {seconds} SECOND
          AND ({filter_clause})
    """


def evaluate(objective: float, windows: dict[str, WindowResult], long_lookback: WindowResult) -> Decision:
    """Apply every rule; the most severe match wins.

    `long_lookback` is the full SLO window (usually 30d) and is only used for
    the budget gauge and the exhaustion estimate shown on the dashboard.
    """
    rates = {label: w.burn_rate(objective) for label, w in windows.items()}

    firing_rule: Rule | None = None
    for rule in RULES:
        long_key, short_key = _human(rule.long_window), _human(rule.short_window)
        if long_key not in rates or short_key not in rates:
            continue
        if rates[long_key] >= rule.factor and rates[short_key] >= rule.factor:
            if firing_rule is None or (firing_rule.severity == "ticket" and rule.severity == "page"):
                firing_rule = rule

    consumed = min(long_lookback.burn_rate(objective), 1.0) if long_lookback.total else 0.0
    remaining = max(0.0, 1.0 - consumed)

    current = rates.get("1h", 0.0)
    eta = None
    if current > 0 and remaining > 0:
        # 30-day budget at 1x burn lasts exactly the SLO window.
        eta = (remaining * 30 * 24) / current

    if firing_rule is None:
        return Decision(
            firing=False, severity=None, triggered_by=None, burn_rates=rates,
            budget_remaining=remaining, exhaustion_eta_hours=eta,
            reason="All burn-rate windows are below threshold.",
        )

    long_key = _human(firing_rule.long_window)
    return Decision(
        firing=True,
        severity=firing_rule.severity,
        triggered_by=firing_rule.label,
        burn_rates=rates,
        budget_remaining=remaining,
        exhaustion_eta_hours=eta,
        reason=(
            f"Burning {rates[long_key]:.1f}x budget over {long_key} "
            f"(threshold {firing_rule.factor:g}x), confirmed over "
            f"{_human(firing_rule.short_window)}. "
            + (f"Budget exhausted in ~{eta:.1f}h at this rate." if eta else "Budget already exhausted.")
        ),
    )


def required_windows() -> list[timedelta]:
    """Distinct windows the ruler must query each tick — nine total, not sixteen."""
    seen: list[timedelta] = []
    for rule in RULES:
        for window in (rule.long_window, rule.short_window):
            if window not in seen:
                seen.append(window)
    return seen
