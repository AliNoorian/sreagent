"""Loki.

Three things SREAgent asks of Loki that a plain log viewer does not:

1. **Pattern clustering.** During an incident nobody reads 40,000 lines. Loki's
   `pattern` parser collapses them into the dozen distinct shapes actually
   present, with counts. That is the view that gets rendered by default; raw
   lines are one click away.

2. **Derived fields.** A `trace_id` in a log line becomes a link into Tempo,
   and a `service` label becomes a link to that service's Watch dashboard.
   This is how you get from a log to a trace without copy-paste, which is the
   single biggest time sink in a split-stack investigation.

3. **Metric queries.** `sum(rate({app="checkout"} |= "error" [5m]))` returns a
   time series, so a log-derived SLI works exactly like a metric-derived one
   and the burn-rate engine does not care which it got.

Tenancy uses the same rule as Prometheus: the org matcher is forced into every
stream selector, and any user-supplied matcher on that label is stripped first.
LogQL selectors are simpler than PromQL, so this is a scan rather than a parse
— but it is still structural, not a regex over the whole query.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

import httpx

from .base import Datasource, DatasourceError, Field_, Frame, Kind, QueryRequest, Tenancy

_SELECTOR = re.compile(r"\{[^}]*\}")


class LokiDatasource(Datasource):
    kind = Kind.LOKI

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._client = httpx.AsyncClient(timeout=float(self.settings.get("timeout_s", 60)))
        self.derived_fields = self.settings.get("derived_fields", [
            {"name": "trace_id", "pattern": r"trace_id=([0-9a-f]{16,32})", "link": "tempo:{value}"},
            {"name": "order_id", "pattern": r"order[_-]?id[=:]\s*(\w+)", "link": None},
        ])

    # -- tenancy -----------------------------------------------------------
    def enforce(self, expr: str, tenancy: Tenancy) -> str:
        if not tenancy.enforced:
            return expr

        def rewrite(match: re.Match[str]) -> str:
            inner = match.group(0)[1:-1].strip()
            parts = [
                p for p in _split_matchers(inner)
                if not p.strip().startswith(f"{tenancy.label}=")
                and not p.strip().startswith(f"{tenancy.label}=~")
            ]
            parts.append(f'{tenancy.label}="{tenancy.value}"')
            return "{" + ", ".join(parts) + "}"

        rewritten, count = _SELECTOR.subn(rewrite, expr)
        if count == 0:
            raise DatasourceError(
                "A LogQL query needs at least one stream selector, e.g. {app=\"checkout\"}.",
                datasource=self.name, retryable=False,
            )
        return rewritten

    # -- queries -----------------------------------------------------------
    async def query_range(self, req: QueryRequest, tenancy: Tenancy) -> Frame:
        expr = self.enforce(req.expr, tenancy)
        params = {
            "query": expr,
            "start": int(req.start.timestamp() * 1e9),
            "end": int(req.end.timestamp() * 1e9),
            "limit": min(req.limit, self.settings.get("max_lines", 5000)),
            "direction": "backward",
        }
        if _is_metric_query(expr):
            params["step"] = req.auto_step()

        body = await self._get("/loki/api/v1/query_range", params, tenancy)
        data = body["data"]

        if data["resultType"] == "matrix":
            return self._matrix(req, data["result"], expr)
        return self._streams(req, data["result"], expr, body.get("data", {}).get("stats", {}))

    async def patterns(self, expr: str, req: QueryRequest, tenancy: Tenancy) -> Frame:
        """The default log view: distinct shapes with counts, not a firehose."""
        clustered = f'sum by (pattern) (count_over_time({self.enforce(expr, tenancy)} | pattern `<_>` [{_dur(req)}]))'
        body = await self._get("/loki/api/v1/query", {
            "query": clustered, "time": int(req.end.timestamp() * 1e9),
        }, tenancy)

        rows = sorted(body["data"]["result"], key=lambda r: -float(r["value"][1]))
        return Frame(
            ref_id=req.ref_id,
            fields=[
                Field_("count", "number", values=[int(float(r["value"][1])) for r in rows]),
                Field_("pattern", "string", values=[r["metric"].get("pattern", "") for r in rows]),
            ],
            meta={"datasource": self.name, "kind": "loki", "view": "patterns",
                  "executed_query": clustered},
        )

    async def tail(self, expr: str, tenancy: Tenancy):
        """Live tail over websocket. Used by the Watch dashboard's log panel and
        by nothing else — the copilot is never given a live stream, because an
        unbounded feed into a context window is how you burn a token budget in
        ninety seconds."""
        import websockets

        url = self.url.replace("http", "ws", 1) + "/loki/api/v1/tail"
        query = self.enforce(expr, tenancy)
        async with websockets.connect(f"{url}?query={query}",
                                      extra_headers=self._auth_headers()) as socket:
            async for message in socket:
                payload = json.loads(message)
                for stream in payload.get("streams", []):
                    for ts, line in stream["values"]:
                        yield {"ts": int(ts) // 1_000_000, "labels": stream["stream"],
                               "line": line, "derived": self._derive(line)}

    async def label_values(self, label: str, tenancy: Tenancy, matcher: str = "") -> list[str]:
        body = await self._get(f"/loki/api/v1/label/{label}/values", {}, tenancy)
        return body.get("data", [])

    async def health(self) -> dict:
        try:
            response = await self._client.get(f"{self.url}/ready", headers=self._auth_headers())
            return {"ok": response.status_code == 200, "kind": "loki"}
        except Exception as exc:
            return {"ok": False, "kind": "loki", "error": str(exc)}

    # -- shaping -----------------------------------------------------------
    def _streams(self, req: QueryRequest, result: list, expr: str, stats: dict) -> Frame:
        times, lines, labels, derived = [], [], [], []
        for stream in result:
            for ts, line in stream["values"]:
                times.append(int(ts) // 1_000_000)
                lines.append(line)
                labels.append(stream["stream"])
                derived.append(self._derive(line))

        order = sorted(range(len(times)), key=lambda i: times[i], reverse=True)
        pick = lambda xs: [xs[i] for i in order]

        return Frame(
            ref_id=req.ref_id,
            fields=[
                Field_("time", "time", values=pick(times)),
                Field_("line", "string", values=pick(lines)),
                Field_("labels", "string", values=pick(labels)),
                Field_("derived", "string", values=pick(derived)),
            ],
            meta={
                "datasource": self.name, "kind": "loki", "view": "lines",
                "executed_query": expr,
                "bytes_processed": stats.get("summary", {}).get("totalBytesProcessed"),
                "truncated": len(times) >= req.limit,
            },
        )

    def _matrix(self, req: QueryRequest, result: list, expr: str) -> Frame:
        step = req.auto_step()
        grid = [req.start.timestamp() + i * step
                for i in range(int(req.window.total_seconds() // step) + 1)]
        fields = [Field_("time", "time", values=[int(t * 1000) for t in grid])]
        for series in result:
            points = {float(ts): float(v) for ts, v in series["values"]}
            fields.append(Field_(
                name=req.legend or str(series["metric"]),
                type="number", labels=series["metric"],
                values=[points.get(t) for t in grid],
            ))
        return Frame(ref_id=req.ref_id, fields=fields,
                     meta={"datasource": self.name, "kind": "loki",
                           "view": "metric", "executed_query": expr, "step_s": step})

    def _derive(self, line: str) -> dict:
        out = {}
        for spec in self.derived_fields:
            if match := re.search(spec["pattern"], line):
                out[spec["name"]] = {"value": match.group(1), "link": spec.get("link")}
        return out

    async def _get(self, path: str, params: dict, tenancy: Tenancy) -> dict:
        try:
            response = await self._client.get(
                f"{self.url}{path}", params=params,
                headers={**self._auth_headers(), **self._tenant_headers(tenancy)},
            )
        except httpx.TimeoutException:
            raise DatasourceError(
                f"{self.name} timed out. Loki scans by time range — try a shorter window "
                "or add a label matcher to narrow the streams.",
                datasource=self.name,
            )
        if response.status_code == 400:
            raise DatasourceError(f"Loki rejected this query: {response.text[:200]}",
                                  datasource=self.name, retryable=False)
        if response.status_code == 429:
            raise DatasourceError(
                f"{self.name} hit its per-tenant query limit. This usually means the range "
                "is too wide for the ingester; try under 1h or query the store directly.",
                datasource=self.name,
            )
        response.raise_for_status()
        return response.json()


def _split_matchers(inner: str) -> list[str]:
    """Split on commas that are not inside quotes."""
    parts, buf, quote = [], [], None
    for ch in inner:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
            buf.append(ch)
        elif ch == ",":
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if tail := "".join(buf).strip():
        parts.append(tail)
    return [p for p in parts if p]


def _is_metric_query(expr: str) -> bool:
    return bool(re.search(r"\b(rate|count_over_time|sum|bytes_rate|avg_over_time|quantile_over_time)\s*\(",
                          expr))


def _dur(req: QueryRequest) -> str:
    seconds = int(req.window.total_seconds())
    return f"{seconds}s"
