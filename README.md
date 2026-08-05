# SREAgent

**Three dashboards, Grafana-style auth, Prometheus and Loki underneath, and an incident copilot that runs on your own model.**

The name is the thesis. An SRE agent is only worth having if it lives somewhere real: inside a console with error budgets, access control and an audit trail, reading the same Prometheus and Loki everyone else reads. A chat box bolted onto a wiki is not an SRE agent, it is a search engine with opinions.

---

## Product preview

### Command

![SREAgent Command dashboard](docs/images/demo-command.png)

### Watch

![SREAgent Watch dashboard](docs/images/demo-watch.png)

These design previews show the intended production console using the same
navigation, telemetry sources, SLO vocabulary, incident evidence, and visual
system as the web implementation in [`web/`](web/).

---

## The three dashboards

Each answers one question for one audience. That's why there are three, not one with thirty panels.

### Command — *how are we doing?*
For leads and anyone who answers for reliability. SLOs meeting objective, budget consumed, MTTM, pages per shift. An error-budget table sorted by who runs out first, which is the meeting agenda. A 24-hour burn heatmap where chronic burn shows up as a warm band and incidents as single dark cells — different problems, different fixes. DORA metrics with change failure rate next to deploy frequency, because either alone is a number teams learn to game. And an instrumentation-gaps table listing tier-0 services with no runbook.

### Watch — *what is this service doing?*
For whoever is looking right now. Error budget with the burn ladder, which is the alerting rules made visible — what lights up here is exactly what pages. Golden signals from Prometheus with deploy annotations. Log volume and clustered error patterns from Loki, so 11,000 lines become the four distinct failures actually present. Trace list from Tempo, one click from a `trace_id` in a log line. Copilot panel at the bottom.

### Alerts — *what's firing, and is the noise getting worse?*
For on-call and whoever owns alert quality. Alerts grouped by service, because five alerts from one service is one problem. Current rotation with handoff countdown. Active silences, with anything over a week old or missing a reason flagged — a permanent silence is a deleted alert nobody agreed to delete. The routing tree, generated from catalog tiers. And alert quality ranked by *actionable rate*: the fraction of firings where a human did something other than acknowledge. Under 30% belongs in a deletion review, not on the rotation.

Definitions live in [`dashboards/`](dashboards/) as JSON, provisioned into folders with permissions attached.

---

## Auth

Grafana's model, because SREs already know it: **orgs** are tenancy boundaries, **teams** grant access at scale, **folders** group dashboards, permissions attach to folders.

- Password (argon2id), OIDC (Okta / Keycloak / Entra ID / Auth0 / Google), GitHub OAuth, SAML, LDAP
- Service accounts with scoped tokens that can only ever *narrow* their owner's permissions
- Viewer / Editor / Admin / Owner, expressed as `(scope, action)` grants rather than special cases in code
- MFA enforceable per role; sessions 12h with a 2h idle cut
- Append-only audit log — the API role has INSERT and SELECT, no UPDATE, no DELETE

Two parts worth reading in full ([docs/AUTH.md](docs/AUTH.md)):

**Group mapping runs on every sign-in.** Getting SSO login right is easy; getting offboarding right is what counts. Teams the IdP no longer asserts are removed, and existing sessions are cut immediately rather than aging out over twelve hours.

**Tenancy is enforced in the query, not the UI.** Hiding a dashboard is not access control. A user in org `retail` typing PromQL gets it rewritten before execution:

```promql
sum(rate(http_requests_total{job="checkout"}[5m]))
        ↓
sum(rate(http_requests_total{job="checkout",org="retail"}[5m]))
```

Injected at the AST level, on every selector including nested ones, with any user-supplied matcher on that label stripped first. If the parser is unavailable the query is **blocked** rather than run unscoped — a tenancy control that fails open is worse than one that fails loudly.

---

## Data: Prometheus and Loki

SREAgent is not a storage engine. It reads through a datasource interface with five implementations:

| Datasource | Used for |
|---|---|
| **Prometheus** (or Mimir / Thanos / VictoriaMetrics) | metrics, SLO recording rules, burn rates, exemplars |
| **Loki** | logs, pattern clustering, live tail, log-derived SLIs |
| **Tempo** | traces, linked from Loki derived fields |
| **Alertmanager** | alert state, silences, routing tree |
| ClickHouse *(optional)* | high-cardinality analytics Prometheus can't hold |

The SLO engine **generates Prometheus rules rather than evaluating in-app** ([`services/ruler/promrules.py`](services/ruler/promrules.py)). Recording rules precompute error ratios per window; alerting rules implement the multiwindow multi-burn-rate ladder from the SRE Workbook. Three reasons: dashboards get 30-day windows for free, Alertmanager already solves grouping and inhibition better than we would, and — the one that matters — **alerting keeps working when SREAgent is down**. A monitoring system that stops alerting when its own UI restarts is not monitoring.

Prometheus-backed SLIs are reconciled automatically by the ruler. Log-derived
SLIs remain a pre-alpha extension point; they are not emitted into Prometheus
until a Loki ruler and remote-write path are configured.

Already running this stack? Point `.env` at it and delete the bundled containers.

---

## Collect from target runtimes

Install the target bundle on every Linux Docker host you want SREAgent to see:

```bash
cp deploy/target-runtime/.env.example deploy/target-runtime/.env
# Set TARGET_ID, environment, site and the three central ingest endpoints.
make target-up
```

It runs pinned node_exporter and cAdvisor containers, then uses Grafana Alloy
to remote-write metrics, ship Docker and systemd journal logs, collect selected
process metrics, and accept application OTLP on ports 4317/4318. Exporter ports
stay private inside the host's telemetry network.

Promtail is not included because it reached end of life on March 2, 2026.
Alloy is its supported successor and covers logs, metrics and OpenTelemetry in
one target-side pipeline. Full deployment, verification and security guidance:
[`deploy/target-runtime/README.md`](deploy/target-runtime/README.md).

---

## Quickstart

```bash
git clone https://github.com/AliNoorian/sreagent.git && cd sreagent
cp .env.example .env
openssl rand -base64 32   # put the result in SREAGENT_SECRET_KEY
make up
```

Brings up Postgres, Prometheus, Loki, Tempo, Alertmanager, the OTel Collector,
and the SREAgent services. Run `make users` to retrieve a generated bootstrap
password. The fault-injection sample app is still a pre-alpha stub and is not
part of this startup path.

### Connect your LLM

SREAgent supports any OpenAI-compatible provider with a custom `/v1` base URL
and bearer API key:

```bash
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://your-llm.example.com/v1
LLM_MODEL=your-tool-capable-model
LLM_API_KEY=your-key                 # local .env only
make llm-check
```

In production, set `LLM_API_KEY_FILE` to a mounted secret instead of putting
the key in an environment file. The endpoint is normalized to `/v1`, transient
failures are retried, TLS verification is enabled, and status responses never
contain any part of the key. See [the LLM guide](docs/LLM.md).

No GPU? `LLM_PROVIDER=ollama LLM_MODEL=qwen2.5:14b` runs the copilot on a laptop.

### Connect your existing observability stack

Open **Admin → Connections** to add Prometheus-compatible, Loki, Tempo,
Alertmanager, ClickHouse, and Grafana endpoints such as:

```text
Prometheus  http://10.1.16.12:9090
Grafana     http://10.1.16.12:8585
```

Connections support Basic/Bearer/custom-header authentication, encrypted
credentials, TLS/custom CA, health tests, and default selection. Private
addresses require an explicit outbound CIDR allowlist.

**Admin → Alert management** adds live Alertmanager alerts and silences plus
safe custom HTTP notification channels, matcher routes, bounded retries, HMAC
signing, and delivery history. It provides a redacted curl-style preview but
never executes shell commands. See
[Connections and alert management](docs/CONNECTIONS_AND_ALERTING.md).

---

## Architecture

```
  your services ──OTLP──►┌──────────────────┐
  exporters ────scrape──►│ OTel Collector   │ tail sampling, PII scrub
                         └────┬────┬────┬───┘
                              ▼    ▼    ▼
                    Prometheus  Loki  Tempo        Alertmanager
                         │       │      │               ▲
                         └───────┴──────┴───────┬───────┘
                                                │
                          ┌─────────────────────┴──────────────────┐
                          │  api — datasource gateway              │
                          │  · AST-level tenancy injection         │
                          │  · RBAC on every request               │
                          │  · row caps, timeouts, audit           │
                          └──┬──────────────┬──────────────┬───────┘
                             │              │              │
                    ┌────────▼───┐  ┌───────▼──────┐  ┌───▼─────────┐
                    │ ruler      │  │ copilot      │  │ web         │
                    │ SLO → prom │  │ 9 read tools │  │ Command     │
                    │ rules      │  │ 0 write      │  │ Watch       │
                    │ AM routes  │  │ your model   │  │ Alerts      │
                    └────────────┘  └──────────────┘  └─────────────┘
                             │              │              │
                    ┌────────▼──────────────▼──────────────▼────────┐
                    │  Postgres + pgvector                          │
                    │  orgs · users · teams · permissions · folders │
                    │  catalog · SLOs · incidents · runbooks · audit│
                    └───────────────────────────────────────────────┘
```

Detail and reasoning: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Catalog-driven SLO rules

```yaml
# catalog/services/checkout.yaml
metadata: {name: checkout, tier: 0, owner: payments-platform}
spec:
  slos:
    - {name: availability, objective: 99.9, window: 30d, indicator: {...}}
```

The ruler watches these files and reconciles Prometheus recording and
multi-window alerting rules every 30 seconds. Run `make rules` to force an
immediate reconciliation. Dashboard, folder-permission, and runbook generation
remain pre-alpha provisioner work.

## The copilot cannot touch production

Nine read-only tools through the same gateway a human uses, a hard step budget, and an output contract that forces "here's what I couldn't see" next to the answer. Remediation is a `propose_action` card — command, blast radius, verification — that a human clicks. [ADR 0002](docs/adr/0002-copilot-cannot-write.md) argues why auto-remediation is the wrong trade.

## It's measured

`make evals` replays recorded incidents against frozen fixtures with planted red herrings, scoring root-cause accuracy, evidence coverage and decoy-chasing. CI fails on a 5% regression.

```
 0.87  checkout-pool-exhaustion       6 steps, 41.2s
 0.34  dns-partial-resolution         8 steps, 78.1s
        · never called get_dependency_health
        · asserted a ruled-out cause: ['stripe outage']
mean 0.640 — FAIL, below floor 0.65
```

---

## Status

Pre-alpha. Solid: schemas, RBAC, managed connections, encrypted credentials,
connection health, Alertmanager alert/silence management, HTTP notification
routing, SLO rule generation, dashboard specs, copilot contract, and the eval
harness. Stubs: panel renderer internals, faultbox, SAML and LDAP adapters, and
the Grafana dashboard importer.

Deliberately not planned: an agent that remediates unattended, a query language of our own, per-panel permissions, a hosted version.

**Docs:** [Architecture](docs/ARCHITECTURE.md) · [Connections and alerts](docs/CONNECTIONS_AND_ALERTING.md) · [Auth](docs/AUTH.md) · [Running your own model](docs/LLM.md) · [Onboarding](docs/ONBOARDING.md) · [ADRs](docs/adr/)

Apache 2.0.
