# Architecture

## Design constraints

These came first; everything below follows from them.

1. **An SRE must be able to answer "why" without leaving one window.** Cross-tool
   correlation by copy-pasting a trace id is where investigations go to die.
2. **The model is a guest.** It gets narrow tools, a step budget and no write
   access. Anything it can do, a human can do faster with a click, and must be
   able to verify afterwards.
3. **No custom agent to roll out.** Ingest is OTLP. If you can't get the data in
   without a platform migration, nobody will adopt this.
4. **Adoptable on day one.** If getting value requires replatforming your
   telemetry first, nobody gets value. Point SREAgent at the Prometheus and
   Loki you already run.
5. **Alerting must outlive us.** Rules that evaluate inside SREAgent stop when
   SREAgent restarts. Rules compiled into Prometheus do not.

## The two planes

**Telemetry plane (yours).** Prometheus for metrics, Loki for logs, Tempo for
traces, Alertmanager for alert state. SREAgent reads them through one
`Datasource` interface and writes nothing to them except generated rule files.
ClickHouse sits behind an optional profile for high-cardinality analytics —
per-customer or per-order breakdowns that a TSDB cannot hold.

**Target runtime collectors.** Linux Docker hosts run node_exporter and
cAdvisor locally. Grafana Alloy scrapes those exporters, collects selected
process metrics plus Docker and system journal logs, and provides a local OTLP
gateway for applications. Metrics remote-write to Prometheus, logs push to
Loki, and OTLP flows through the central collector to Prometheus, Loki and
Tempo. The target needs outbound connectivity only; exporter ports remain
inside its telemetry network. See
[`deploy/target-runtime/`](../deploy/target-runtime/README.md) and
[ADR 0004](adr/0004-target-runtime-telemetry.md).

**Control plane (Postgres + pgvector).** Low volume, human-curated, must not be
lost: orgs, users, teams, permissions, folders, the service catalog, SLO
definitions, dashboards, incidents, timelines, runbook embeddings, and a full
audit of every model call and permission decision. Small enough to back up
trivially and restore in minutes. pgvector rather than a dedicated vector DB
because the corpus is thousands of chunks, not billions, and one fewer system
to operate is worth more than marginal recall.

### What we give up

Correlation is no longer a single JOIN. Getting from a latency spike to the
log line to the span depends on `trace_id` being carried end to end — through
Loki derived fields into Tempo. Where instrumentation drops it, the chain
breaks and the copilot says so rather than guessing.

Tenancy enforcement becomes a per-language problem. PromQL needs AST
rewriting; LogQL needs structural selector rewriting. Two implementations,
either of which is a cross-tenant leak if subtly wrong. This is the single
riskiest code in the system, which is why the Prometheus adapter blocks the
query outright when its parser is unavailable rather than falling back to a
regex.

Four datasources means four sets of failure semantics, four timeout profiles,
and four ways a panel can show an error. `DatasourceError` carries a message
written for the on-call engineer — what happened and what to try — because
"Error: 500" next to a graph during an incident is worse than a blank panel.

## Query path

Browser → `POST /v1/query` → gateway → the datasource. The browser never holds
database credentials and never sends arbitrary SQL. The gateway:

- allowlists `SELECT`/`WITH`, rejects DDL and writes
- validates every referenced table against a known set
- substitutes `{{from}}`, `{{to}}`, `{{step}}` and dashboard variables
- picks a bucket width targeting ~400 points, so a 30-day panel costs about
  the same as a 1-hour one
- caps rows and execution time, and sets `readonly=1` on the connection
- returns column-oriented frames, plus the rendered SQL so any chart can show
  exactly what produced it

The copilot uses the same gateway. That's the point — one enforcement surface,
so a tool cannot become a bypass.

## Alerting path

The ruler ticks every 30s. For each active SLO it evaluates nine distinct
windows (5m, 30m, 1h, 2h, 6h, 24h, 3d, plus the full SLO window), computes
burn rate per window, and applies four fast/slow rules. Two windows must agree
before anything fires, which kills both the flapping alert and the alert that
stays latched an hour after recovery.

Firing alerts are deduplicated on a fingerprint of (slo, rule, env), grouped
per service, and routed by tier: tier 0 pages, tier 1 pages during business
hours and tickets overnight, tier 2+ always tickets. Routing lives in the
catalog next to the service, not in a separate Alertmanager config that drifts.

Every evaluation is written to `slo_evaluations`, which makes "was it already
burning before the deploy?" a query instead of an argument.

## Copilot path

```
alert or human question
   ↓
context assembly   catalog entry, active alert, incident timeline, frozen now
   ↓
bounded loop       ≤12 steps, ≤180s wall clock, tools run concurrently per step
   ↓
tool calls         9 read-only tools, each returns its own SQL
   ↓
output contract    IMPACT / CHANGED / HYPOTHESES / RULED OUT / GAPS / NEXT
   ↓
persist            copilot_runs + incident_timeline, with every query
```

If the budget runs out, the loop asks for a partial answer rather than
returning nothing. A responder with three-quarters of an investigation is
better off than one with an error message.

### Why narrow tools instead of `run_sql`

Given raw SQL, models write full table scans, forget the time filter, and
produce technically-correct answers to questions nobody asked. `compare_window`
encodes what an experienced SRE actually does — this window vs 24h ago vs 7d
ago, grouped by something — and gets a useful answer in one call. Tool design
is where most of the quality lives; the model is the smaller variable.

## Failure modes we accept

- **Prometheus down** → dashboards and copilot lose metrics, but alerting was
  already living there, so the blast radius is the same one you had before.
  SREAgent emits a dead-man's-switch so external monitoring notices.
  SREAgent monitoring SREAgent is not sufficient and we don't pretend otherwise.
- **SREAgent down** → alerting continues. Prometheus holds the rules,
  Alertmanager holds the routes. You lose the console, the copilot and the
  incident timeline, not the pages. This is the whole reason rules are
  compiled down rather than evaluated in-app.
- **Loki down** → log panels and log-derived SLIs fail; metric SLOs are
  unaffected. Panels say which datasource failed, not just that something did.
- **Model unavailable** → console works normally, copilot panels show
  "model unreachable" and the investigation button is disabled. Never a
  silent degradation to worse answers.
- **Ingest backlog** → the collector queues, then drops oldest-first, and
  raises a platform alert. Dropping telemetry beats stalling the app emitting it.
- **Postgres down** → read-only console from cache, no new incidents, no
  alert state changes. This is the one to restore first.
