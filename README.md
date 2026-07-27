# SRAgent

**Three dashboards, Grafana-style auth, Prometheus and Loki underneath, and an incident copilot that runs on your own model.**

The name is the thesis. An SRE agent is only worth having if it lives somewhere real: inside a console with error budgets, access control and an audit trail, reading the same Prometheus and Loki everyone else reads. A chat box bolted onto a wiki is not an SRE agent, it is a search engine with opinions.

---

## Why not just OpenSRE

[OpenSRE](https://github.com/Tracer-Cloud/opensre) is a CLI agent that reads your observability tools and writes an investigation report. Useful the moment an alert fires, invisible the rest of the time — no surface to look at, no definition of "healthy," no access control, no memory, nothing a new hire can be onboarded into.

SRAgent keeps the agent and builds the platform around it.

| | OpenSRE | SRAgent |
|---|---|---|
| Interface | CLI / REPL | Three dashboards + CLI + API |
| Auth | none | orgs, teams, roles, OIDC/SAML/LDAP, service accounts, audit |
| Data | reads vendor APIs ad hoc | Prometheus, Loki, Tempo, Alertmanager as first-class datasources |
| "Healthy" means | undefined | SLOs from a git-versioned service catalog |
| Alerting | consumes alerts | generates burn-rate rules into Prometheus, routes via Alertmanager |
| Memory | per session | incidents, timelines, postmortems, embedded and searchable |
| Model | BYO, cloud-first | BYO, self-hosted-first; nothing leaves your network by default |
| Getting better | manual | scored replay of past incidents in CI |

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

SRAgent is not a storage engine. It reads through a datasource interface with five implementations:

| Datasource | Used for |
|---|---|
| **Prometheus** (or Mimir / Thanos / VictoriaMetrics) | metrics, SLO recording rules, burn rates, exemplars |
| **Loki** | logs, pattern clustering, live tail, log-derived SLIs |
| **Tempo** | traces, linked from Loki derived fields |
| **Alertmanager** | alert state, silences, routing tree |
| ClickHouse *(optional)* | high-cardinality analytics Prometheus can't hold |

The SLO engine **generates Prometheus rules rather than evaluating in-app** ([`services/ruler/promrules.py`](services/ruler/promrules.py)). Recording rules precompute error ratios per window; alerting rules implement the multiwindow multi-burn-rate ladder from the SRE Workbook. Three reasons: dashboards get 30-day windows for free, Alertmanager already solves grouping and inhibition better than we would, and — the one that matters — **alerting keeps working when SRAgent is down**. A monitoring system that stops alerting when its own UI restarts is not monitoring.

Loki-defined SLIs write into the same `slo:*` series through Loki's ruler, so a team whose only reliable signal is an nginx access log gets real SLOs without instrumenting anything, and the burn-rate engine can't tell the difference.

Already running this stack? Point `.env` at it and delete the bundled containers.

---

## Collect from target runtimes

Install the target bundle on every Linux Docker host you want SRAgent to see:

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
openssl rand -base64 32   # → SRAGENT_SECRET_KEY
make demo
```

Brings up Postgres, Prometheus, Loki, Tempo, Alertmanager, the OTel Collector, the four SRAgent services, and **faultbox** — a checkout service you're allowed to break. The bootstrap admin password prints to the log.

```bash
make chaos KIND=latency      # p99 climbs, errors flat, budget burns slowly
make chaos KIND=errors       # pages in about four minutes
make chaos KIND=leak         # memory climbs 20 min, then errors — the slow one
make chaos KIND=dependency   # checkout looks broken, fraud-scoring is the cause
```

The fourth is the one to sit with: symptom and cause in different services, which is what nearly every real incident looks like and nearly no tutorial covers.

No GPU? `LLM_PROVIDER=ollama LLM_MODEL=qwen2.5:14b` runs the copilot on a laptop.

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

## One service file produces everything

```yaml
# catalog/services/checkout.yaml
metadata: {name: checkout, tier: 0, owner: payments-platform}
spec:
  slos:
    - {name: availability, objective: 99.9, window: 30d, indicator: {...}}
```

`make apply` turns that into Prometheus recording and alerting rules, an Alertmanager route matched on tier, a Watch dashboard, a Command table row, folder permissions for the owning team, and a runbook stub. A team that registers a service on Monday is monitored on Monday.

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

Pre-alpha. Solid: schemas, RBAC and tenancy enforcement, the datasource layer, SLO rule generation, dashboard specs, copilot contract, eval harness. Stubs: panel renderer internals, faultbox, SAML and LDAP adapters, the Grafana dashboard importer.

Deliberately not planned: an agent that remediates unattended, a query language of our own, per-panel permissions, a hosted version.

**Docs:** [Architecture](docs/ARCHITECTURE.md) · [Auth](docs/AUTH.md) · [Running your own model](docs/LLM.md) · [Onboarding](docs/ONBOARDING.md) · [ADRs](docs/adr/)

Apache 2.0.
