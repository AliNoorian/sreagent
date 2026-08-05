# Architecture

## Design constraints

These came first; everything below follows from them.

1. **An SRE must be able to answer "why" without leaving one window.** Cross-tool
   correlation by copy-pasting a trace id is where investigations go to die.
2. **The model is a guest.** It gets narrow tools, a step budget and no write
   access. Anything it can do, a human can do faster with a click, and must be
   able to verify afterwards.
3. **No proprietary telemetry agent.** Ingest is OTLP, Prometheus remote write,
   and Loki push. A tiny optional fleet heartbeat is bundled only to enumerate
   expected servers and probe the collectors already running beside it.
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
inside its telemetry network. A separate unprivileged fleet process probes
node_exporter, cAdvisor, Alloy, and configured HTTP health endpoints, then
sends a token-authenticated heartbeat. It does not mount the Docker socket. See
[`deploy/target-runtime/`](../deploy/target-runtime/README.md) and
[ADR 0004](adr/0004-target-runtime-telemetry.md).

**Control plane (Postgres + pgvector).** Low volume, human-curated, must not be
lost: orgs, users, teams, permissions, folders, the service catalog, SLO
definitions, dashboards, incidents, timelines, managed connections, registered
servers, agent inventories, bounded heartbeat history, authenticated model
runs, and implemented audit records. The schema also reserves embedding
storage for institutional-memory retrieval. Small enough to back up with
standard Postgres tooling; restore time depends on the operator's tested
backup design.

Managed connection metadata, encrypted credentials, alert routes, queued HTTP
deliveries, and delivery attempts also live here. A separate monitor process
checks connection health and claims notification work with row locks. The API
can scale independently, and restarting it does not lose queued delivery state.

Custom alert actions are structured HTTP requests, never shell commands. Their
outbound path blocks redirects, metadata/loopback targets, unexpected headers,
unbounded responses, and private networks that were not explicitly allowlisted.
Alertmanager remains the primary alerting data plane; the SREAgent receiver is
an additional route rather than a replacement for native paging.

Fleet enrollment follows the same control/data separation. An administrator
defines expected inventory in Postgres. The API returns an enrollment token
once and stores only its hash. A valid target heartbeat can update observed
host facts and the health of agents on that one server; it cannot change
organisation, environment, site, or another server. Missing heartbeats become
offline in the read model after 120 seconds by default.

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

Browser → managed datasource API → gateway → the datasource. The browser never
holds database credentials. The managed gateway:

- injects the caller's tenant into PromQL and LogQL
- binds credentials and tenant headers only inside the API process
- picks a bucket width targeting ~400 points, so a 30-day panel costs about
  the same as a 1-hour one
- caps series, rows, response bodies, and execution time
- returns column-oriented frames and the executed scoped expression

The copilot uses the same gateway. That's the point — one enforcement surface,
so a tool cannot become a bypass.

The legacy `POST /v1/query` ClickHouse SQL endpoint is disabled by default.
When explicitly enabled, it accepts one `SELECT`, binds values separately,
restricts every `FROM`/`JOIN` to allowlisted `sreagent.*` telemetry tables,
and is exposed only to `SREAGENT_RAW_CLICKHOUSE_ORG`. The ClickHouse schema
does not carry an organization label, so this endpoint must not be shared
across tenants.

## Alerting path

The ruler reconciles catalog-defined Prometheus SLIs every 30s. It generates
recording rules for the required windows (5m, 30m, 1h, 2h, 6h, 24h, 3d, plus
the full SLO window) and four fast/slow alert rules. Prometheus performs the
evaluation, and two windows must agree before anything fires. SQL/span and
Loki predicates are not silently translated into PromQL; those sources need
their own evaluator.

Alertmanager remains responsible for grouping, inhibition, silences, and
primary receivers. An optional authenticated webhook copies each group into
the control plane. Identical transport retries are deduplicated for five
minutes, while normal repeat notifications still create a new batch.
Administrator-defined label matchers enqueue one delivery per selected HTTP
channel; workers claim those records with `FOR UPDATE SKIP LOCKED`, preserve
one idempotency key across retries, and retain every attempt in Postgres.

This custom delivery path is deliberately additive. PagerDuty, Slack, ticket,
and other native Alertmanager routes continue to run if the SREAgent API,
worker, or Postgres is unavailable.

## Copilot path

```
alert or human question
   ↓
context assembly   current view/service, catalog entry, frozen current time
   ↓
bounded loop       ≤12 steps, ≤16 tool calls, ≤180s; at most 4 tools per step
   ↓
tool calls         8 bounded evidence tools + 1 non-executing action proposal
   ↓
output contract    IMPACT / CHANGED / HYPOTHESES / RULED OUT / GAPS / NEXT
   ↓
persist            copilot_runs + audit outcome
```

If the budget runs out, the loop asks for a partial answer rather than
returning nothing. A responder with three-quarters of an investigation is
better off than one with an error message.

The browser starts this path through the session- and CSRF-protected control
plane. The API checks `copilot:run`, creates the PostgreSQL row first, and
proxies an internal-token-authenticated SSE stream from the copilot. Every tool
call returns to the control plane with that run id; organisation and tenant are
loaded from PostgreSQL rather than accepted from the model. PromQL and LogQL
therefore use the same tenant enforcement as dashboard queries. Cancelling the
browser stream cancels the agent task and records the run as cancelled.

Automatic attachment of proposals to an active incident timeline remains a
separate human-approved workflow. Ask SREAgent never mutates telemetry systems.

### Why narrow tools instead of `run_sql`

Given raw SQL, models write full table scans, forget the time filter, and
produce technically-correct answers to questions nobody asked. `compare_window`
encodes what an experienced SRE actually does — this window vs 24h ago vs 7d
ago — and gets a useful answer in one call. Tool design
is where most of the quality lives; the model is the smaller variable.

## Failure modes we accept

- **Prometheus down** → dashboards and copilot lose metrics, but alerting was
  already living there, so the blast radius is the same one you had before.
  Monitor this stack from an independent system; SREAgent monitoring itself
  is not sufficient.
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
- **Postgres down** → authentication and the management console are
  unavailable, connection health checks pause, and custom HTTP deliveries
  queue only at Alertmanager's retry boundary. Native Alertmanager receivers
  continue. This is the control-plane dependency to restore first.
