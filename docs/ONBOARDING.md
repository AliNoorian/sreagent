# Zero to productive in 30 days

This path uses commands and screens that exist in the current pre-alpha
runtime. Each stage ends with a result you can verify.

## Hour 1 — start the control plane

```bash
git clone https://github.com/AliNoorian/sreagent.git
cd sreagent
docker compose up -d --build
# Or, with the legacy standalone client:
# docker-compose up -d --build
```

No `.env` file is required. The first container start generates the encryption
key and internal service tokens, applies every database migration, and creates
the bundled Prometheus, Loki, Tempo, and Alertmanager connections.

Retrieve the one-time owner setup token:

```bash
docker compose logs bootstrap-secrets
# Or: docker-compose logs bootstrap-secrets
```

Open `http://localhost:3000`, enter the token, and create the owner account.
The default Admin page is **Setup**, where each remaining item links directly
to the correct dashboard panel.

In **Admin → Connections**, test the bundled services or replace them with
telemetry services you already operate. For an internal endpoint such as
`http://10.1.16.12:9090`, enter `10.1.16.12/32` in that connection's
**Allowed private CIDRs** field. No API restart is required.

Configure the model in **Admin → LLM provider** with its `/v1` URL, model,
API key, TLS policy, and any exact private CIDR. Save it, then choose
**Test connection**. Configure custom HTTP alert destinations and matcher
routes in **Admin → Alert management**.

**Done when:** Prometheus, Loki, Tempo, Alertmanager, and any Grafana link you
intend to use show the expected health result, the model test succeeds, and
**Admin → Setup** reports the intended checklist items complete.

## Day 1 — collect one real target

On one Linux Docker host:

```bash
cd deploy/target-runtime
docker compose up -d --build
# Or: docker-compose up -d --build
```

The bundle runs node_exporter and cAdvisor and uses Grafana Alloy for host,
container, process, Docker, journald, and OTLP telemetry. Exporter ports remain
inside the target telemetry network. Its fleet agent sends a bounded outbound
heartbeat without mounting the Docker socket.

These defaults start the collectors and address the Docker host gateway. The
central host must bind its ingest ports to a private/bridge interface with the
deployment-level `OBSERVABILITY_BIND_ADDRESS` override or expose them through
an authenticated TLS gateway before delivery can succeed. Before the
production start, open **Servers**, register the host and its expected agents,
then save the one-time generated environment to
`deploy/target-runtime/.env`. It includes the stable target identity, central
telemetry endpoints, control-plane URL, custom agent probes, and enrollment
token.

Run `docker compose up -d --build`, verify the collectors with
`docker compose logs -f alloy fleet-agent`, then open **One Shot**. You can
also query the new `target` label in Prometheus and Loki.

**Done when:** host/container metrics and one log stream from the target carry
the expected `target`, `environment`, `site`, and `org` labels, while One Shot
shows the server and its agents healthy.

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

Keep native Alertmanager paging routes in place. The bundled Alertmanager
already sends a copy of each alert group to SREAgent with an automatically
generated shared token. For an external Alertmanager, follow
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
