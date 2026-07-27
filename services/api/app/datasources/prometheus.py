"""Prometheus / Mimir / Thanos / VictoriaMetrics.

Anything serving the Prometheus HTTP API works. Tested against vanilla
Prometheus 2.x, Grafana Mimir and Thanos Query.

## Label enforcement

The security-relevant part. Given org label `org="retail"` and a user-typed
query:

    sum by (pod) (rate(http_requests_total{job="checkout"}[5m])) / on() group_left
    sum(rate(http_requests_total[5m]))

we must produce:

    sum by (pod) (rate(http_requests_total{job="checkout",org="retail"}[5m])) / on() group_left
    sum(rate(http_requests_total{org="retail"}[5m]))

That is, the matcher goes on *every* vector selector including ones nested in
binary operations and subqueries — and any user-supplied `org=` matcher is
stripped first, so `{org="platform"}` cannot override it. String surgery gets
this wrong on the second selector every time, so we parse.

`promql-parser` does the parse. If it is unavailable, `enforce()` refuses to
run rather than falling back to a regex, because a tenancy control that fails
open is worse than one that fails loudly.
"""

from __future__ import annotations

import httpx

from .base import Datasource, DatasourceError, Field_, Frame, Kind, QueryRequest, Tenancy

try:
    from promql_parser import parse as parse_promql
    from promql_parser import VectorSelector, Matcher, MatchOp
    PARSER_AVAILABLE = True
except ImportError:  # pragma: no cover
    PARSER_AVAILABLE = False


class PrometheusDatasource(Datasource):
    kind = Kind.PROMETHEUS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._client = httpx.AsyncClient(
            timeout=float(self.settings.get("timeout_s", 30)),
            limits=httpx.Limits(max_connections=32),
        )

    # -- tenancy -----------------------------------------------------------
    def enforce(self, expr: str, tenancy: Tenancy) -> str:
        if not tenancy.enforced:
            return expr
        if not PARSER_AVAILABLE:
            raise DatasourceError(
                "Tenancy enforcement needs promql-parser, which is not installed. "
                "Queries are blocked rather than run unscoped.",
                datasource=self.name, retryable=False,
            )

        ast = parse_promql(expr)
        for node in _walk(ast):
            if isinstance(node, VectorSelector):
                node.matchers = [m for m in node.matchers if m.name != tenancy.label]
                node.matchers.append(Matcher(MatchOp.Equal, tenancy.label, tenancy.value))
        return str(ast)

    # -- queries -----------------------------------------------------------
    async def query_range(self, req: QueryRequest, tenancy: Tenancy) -> Frame:
        expr = self.enforce(req.expr, tenancy)
        step = req.auto_step()
        endpoint = "query" if req.instant else "query_range"
        params = (
            {"query": expr, "time": req.end.timestamp()}
            if req.instant
            else {"query": expr, "start": req.start.timestamp(),
                  "end": req.end.timestamp(), "step": step}
        )

        body = await self._get(f"/api/v1/{endpoint}", params, tenancy)
        result = body["data"]["result"]

        if len(result) > self.settings.get("max_series", 500):
            raise DatasourceError(
                f"This query returns {len(result)} series, over the {self.settings.get('max_series', 500)} "
                f"limit. Add a label matcher or aggregate with sum by (...).",
                datasource=self.name, retryable=False,
            )

        # One time field shared by all series, then one number field per series.
        # Prometheus can return ragged series when a target comes and goes, so
        # align onto a common grid instead of trusting the lengths to match.
        grid = _grid(req.start.timestamp(), req.end.timestamp(), step)
        fields = [Field_(name="time", type="time", values=[int(t * 1000) for t in grid])]

        for series in result:
            points = {float(ts): float(v) for ts, v in series.get("values", [series.get("value")])}
            fields.append(Field_(
                name=_legend(req.legend, series["metric"]),
                type="number",
                labels=series["metric"],
                values=[points.get(t) for t in grid],   # None renders as a gap, not a zero
            ))

        return Frame(ref_id=req.ref_id, fields=fields, meta={
            "datasource": self.name, "kind": "prometheus",
            "executed_query": expr, "step_s": step,
            "series": len(result),
            "warnings": body.get("warnings", []),
        })

    async def label_values(self, label: str, tenancy: Tenancy, matcher: str = "") -> list[str]:
        selector = f'{{{tenancy.label}="{tenancy.value}"}}' if tenancy.enforced else ""
        if matcher:
            selector = matcher.rstrip("}") + f',{tenancy.label}="{tenancy.value}"}}'
        body = await self._get(f"/api/v1/label/{label}/values",
                               {"match[]": selector} if selector else {}, tenancy)
        return body["data"]

    async def health(self) -> dict:
        try:
            body = await self._get("/api/v1/query", {"query": "vector(1)"},
                                   Tenancy("", "", enforced=False))
            return {"ok": body["status"] == "success", "kind": "prometheus"}
        except Exception as exc:
            return {"ok": False, "kind": "prometheus", "error": str(exc)}

    # -- transport ---------------------------------------------------------
    async def _get(self, path: str, params: dict, tenancy: Tenancy) -> dict:
        try:
            response = await self._client.get(
                f"{self.url}{path}", params=params,
                headers={**self._auth_headers(), **self._tenant_headers(tenancy)},
            )
        except httpx.TimeoutException:
            raise DatasourceError(
                f"{self.name} did not respond within {self.settings.get('timeout_s', 30)}s. "
                "Narrow the time range or increase the step.",
                datasource=self.name,
            )
        except httpx.ConnectError:
            raise DatasourceError(
                f"Cannot reach {self.name} at {self.url}.",
                datasource=self.name,
            )

        if response.status_code == 422:
            detail = response.json().get("error", "the expression is not valid")
            raise DatasourceError(f"Prometheus rejected this query: {detail}",
                                  datasource=self.name, retryable=False)
        if response.status_code == 429:
            raise DatasourceError(f"{self.name} is rate limiting SREAgent. Retrying shortly.",
                                  datasource=self.name)
        response.raise_for_status()
        return response.json()


def _walk(node):
    """Depth-first over whatever node shape the parser hands back."""
    yield node
    for attr in ("expr", "lhs", "rhs", "param"):
        if child := getattr(node, attr, None):
            yield from _walk(child)
    for child in getattr(node, "args", None) or []:
        yield from _walk(child)


def _grid(start: float, end: float, step: int) -> list[float]:
    aligned = start - (start % step)
    return [aligned + i * step for i in range(int((end - aligned) // step) + 1)]


def _legend(template: str | None, labels: dict) -> str:
    if not template:
        if not labels:
            return "value"
        name = labels.get("__name__", "")
        rest = {k: v for k, v in labels.items() if k != "__name__"}
        return f"{name}{{{', '.join(f'{k}={v}' for k, v in rest.items())}}}" if rest else name
    out = template
    for key, value in labels.items():
        out = out.replace(f"{{{{{key}}}}}", value)
    return out
