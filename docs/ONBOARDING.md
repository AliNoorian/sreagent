# Zero to productive in 30 days

This path uses commands and screens that exist in the current pre-alpha
runtime. Each stage ends with a result you can verify.

## Hour 1 — start the control plane

```bash
cp .env.example .env
openssl rand -base64 32
# Put the generated value in SREAGENT_SECRET_KEY in .env.
make up
make users
```

Open `http://localhost:3000` and sign in with the bootstrap account. In
**Admin → Connections**, add the telemetry services you already operate. For
an internal address such as `http://10.1.16.12:9090`, add the narrowest
possible network to `.env` first:

```env
SREAGENT_OUTBOUND_ALLOW_CIDRS=10.1.16.12/32
```

Restart `api` and `monitor`, then use **Test** on each connection:

```bash
docker compose up -d --build api monitor
```

**Done when:** Prometheus, Loki, Tempo, Alertmanager, and any Grafana link you
intend to use show the expected health result from inside the API container.

## Day 1 — collect one real target

On one Linux Docker host:

```bash
cp deploy/target-runtime/.env.example deploy/target-runtime/.env
# Set a stable TARGET_ID, environment, site, and central ingest endpoints.
make target-config
make target-up
```

The bundle runs node_exporter and cAdvisor and uses Grafana Alloy for host,
container, process, Docker, journald, and OTLP telemetry. Exporter ports remain
inside the target telemetry network.

Verify the collectors locally with `make target-logs`, then query the new
`target_id` in Prometheus and Loki through their normal APIs.

**Done when:** host/container metrics and one log stream from the target carry
the expected `target_id`, `environment`, `site`, and `org` labels.

## Week 1 — define one defensible SLO

Copy `catalog/services/checkout.yaml` and replace its sample selectors with
counter metrics emitted by a service you own. Choose an objective from actual
user impact and historical performance, not from the number of nines that
looks best in a meeting.

```bash
make rules
docker compose logs --tail=100 ruler
```

The ruler accepts explicit Prometheus counter expressions, writes recording
and multi-window burn-rate rules, and asks Prometheus to reload them. Span/SQL
predicates and Loki rules are skipped rather than being emitted as invalid
PromQL.

**Done when:** Prometheus lists the generated `slo:error_ratio`,
`slo:burn_rate`, and `slo:budget_remaining` series for the service.

## Week 2 — shadow custom alert delivery

Keep native Alertmanager paging routes in place. Add the authenticated
SREAgent webhook as a second route by following
[Connections and alert management](CONNECTIONS_AND_ALERTING.md).

In **Admin → Alert management**:

1. Add an HTTP channel and send a test.
2. Add a narrow matcher route, initially for a non-paging test label.
3. Fire a controlled Alertmanager alert.
4. Confirm one delivery and its attempt history.
5. Verify the receiver got the same `Idempotency-Key` on any retry.

Destination URLs, authorization values, and HMAC keys are encrypted. The
curl-style preview is informational; SREAgent never executes a shell command.

**Done when:** the controlled alert reaches both its native Alertmanager
receiver and the custom HTTP destination, and native delivery still succeeds
with the SREAgent worker stopped.

## Weeks 3–4 — make it operable

Before putting the management plane in an on-call path:

- put Postgres on a tested backup/restore schedule;
- terminate TLS at an ingress and set secure cookies;
- mount encryption, LLM, and webhook secrets from a secret manager;
- restrict outbound CIDRs/hosts to intended destinations;
- set CPU/memory limits and an external uptime check;
- review Alertmanager grouping, inhibition, and native receivers;
- replace sample catalog selectors and runbook URLs;
- rehearse Postgres loss, datasource loss, and a failed HTTP delivery;
- keep the GitHub validation workflow green for every configuration change.

**Done at day 30 when:** another engineer can restore the control plane, trace
one alert from Prometheus through Alertmanager and delivery history, and
explain which alerting functions continue when SREAgent is unavailable.
