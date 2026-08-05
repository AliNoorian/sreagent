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

import json

import httpx

from .base import Datasource, DatasourceError, Field_, Frame, Kind, QueryRequest, Tenancy

try:
    from promql_parser import parse as parse_promql
    from promql_parser import Matcher, Matchers, MatchOp, VectorSelector, transform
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
            verify=self._verify(),
            follow_redirects=False,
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

        def apply_tenant(node):
            if isinstance(node, VectorSelector):
                def scoped(matchers):
                    result = [
                        matcher
                        for matcher in matchers
                        if matcher.name != tenancy.label
                    ]
                    result.append(
                        Matcher(MatchOp.Equal, tenancy.label, tenancy.value)
                    )
                    return result

                replacement_matchers = Matchers(
                    scoped(node.matchers.matchers)
                )
                if node.matchers.or_matchers:
                    replacement_matchers = replacement_matchers.with_or_matchers(
                        [scoped(group) for group in node.matchers.or_matchers]
                    )

                # promql-parser AST nodes are immutable during traversal. Build
                # and parse a replacement selector while retaining @/offset
                # modifiers exactly as the parser formatted them.
                current = str(node)
                prefix = f"{node.name or ''}{node.matchers}"
                if not current.startswith(prefix):
                    raise DatasourceError(
                        "Prometheus selector could not be scoped safely.",
                        datasource=self.name,
                        retryable=False,
                    )
                suffix = current[len(prefix):]
                return parse_promql(
                    f"{node.name or ''}{replacement_matchers}{suffix}"
                )

        scoped_ast = transform(ast, pre_visit=apply_tenant)
        return str(scoped_ast)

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
        # Instant vectors contain one sample per series and must not be aligned
        # onto a range grid: Prometheus normally timestamps that sample a few
        # milliseconds before the caller's requested end time.
        if req.instant:
            sample_times = [
                float(series["value"][0])
                for series in result
                if isinstance(series.get("value"), list) and len(series["value"]) == 2
            ]
            point_time = max(sample_times, default=req.end.timestamp())
            fields = [
                Field_(name="time", type="time", values=[int(point_time * 1000)])
            ]
            for series in result:
                raw = series.get("value")
                value = (
                    float(raw[1])
                    if isinstance(raw, list) and len(raw) == 2
                    else None
                )
                fields.append(
                    Field_(
                        name=_legend(req.legend, series["metric"]),
                        type="number",
                        labels=series["metric"],
                        values=[value],
                    )
                )
            return Frame(ref_id=req.ref_id, fields=fields, meta={
                "datasource": self.name, "kind": "prometheus",
                "executed_query": expr, "instant": True,
                "series": len(result),
                "warnings": body.get("warnings", []),
            })

        # Prometheus can return ragged range series when a target comes and
        # goes, so align onto a common grid instead of trusting lengths.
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
            async with self._client.stream(
                "GET",
                f"{self.url}{path}",
                params=params,
                headers=self._headers(tenancy),
            ) as response:
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 32 * 1024 * 1024:
                        raise DatasourceError(
                            f"{self.name} returned more than 32 MiB. Narrow the query.",
                            datasource=self.name,
                            retryable=False,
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
        except httpx.HTTPError as exc:
            raise DatasourceError(
                f"{self.name} closed the connection unexpectedly ({type(exc).__name__}).",
                datasource=self.name,
            ) from exc

        try:
            body = json.loads(data)
        except json.JSONDecodeError as exc:
            raise DatasourceError(
                f"{self.name} returned invalid JSON.",
                datasource=self.name,
            ) from exc
        if not isinstance(body, dict):
            raise DatasourceError(
                f"{self.name} returned an unexpected JSON shape.",
                datasource=self.name,
                retryable=False,
            )
        if response.status_code in {400, 422}:
            detail = body.get("error", "the expression is not valid")
            raise DatasourceError(f"Prometheus rejected this query: {detail}",
                                  datasource=self.name, retryable=False)
        if response.status_code == 429:
            raise DatasourceError(f"{self.name} is rate limiting SREAgent. Retrying shortly.",
                                  datasource=self.name)
        if response.status_code in {401, 403}:
            raise DatasourceError(
                f"{self.name} rejected its configured credentials.",
                datasource=self.name,
                retryable=False,
            )
        if response.status_code < 200 or response.status_code >= 300:
            raise DatasourceError(
                f"{self.name} returned HTTP {response.status_code}.",
                datasource=self.name,
            )
        if body.get("status") != "success" or not isinstance(body.get("data"), dict):
            raise DatasourceError(
                f"{self.name} returned an unsuccessful Prometheus response.",
                datasource=self.name,
                retryable=False,
            )
        return body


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
