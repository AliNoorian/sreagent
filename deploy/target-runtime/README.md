# Target runtime telemetry

Run this bundle on every Linux Docker host that SREAgent should observe. It
collects locally and sends telemetry outbound to the central data plane; the
exporter ports are not published.

## What runs

| Component | Data |
|---|---|
| node_exporter 1.12.1 | CPU, memory, disk, filesystem, network, kernel and textfile metrics |
| cAdvisor 0.60.5 | Per-container CPU, memory, I/O, network and OOM metrics |
| Grafana Alloy 1.18.0 | Docker and journal logs, selected process metrics, Alloy health and OTLP forwarding |
| SREAgent fleet agent | Outbound server heartbeat and health for the registered agents |

Promtail is intentionally not deployed. Grafana ended Promtail support on
March 2, 2026 and directs users to Alloy. Alloy provides the same Loki
shipping path plus Prometheus remote write and OpenTelemetry in one maintained
agent.

## Install

Prerequisites:

- Linux with Docker Engine 20.10 or newer and either the Docker Compose plugin
  (`docker compose`) or the standalone compatibility client
  (`docker-compose`)
- outbound access to the central Prometheus remote-write, Loki push and
  OTLP/HTTP endpoints
- a stable, unique `TARGET_ID`

The bundle has safe local defaults, so it can be started directly:

```bash
cd deploy/target-runtime
docker compose up -d --build
# Or: docker-compose up -d --build
```

This deliberately avoids the `--env-file` option, which is not available in
some Docker/Compose installations. Compose automatically reads an optional
`.env` from the current directory.

The defaults identify the host as `local-docker-host` and address
`host.docker.internal` on the central stack's standard ports. The central
ports are loopback-only by default, so delivery starts only after they are
bound to a private/bridge interface or published through an authenticated
gateway. Before using a remote target in production, open the central
dashboard at **Servers**, register the host and its expected agents, and copy
the generated values into `deploy/target-runtime/.env`. The enrollment token
is shown once. Run the same `up -d --build` command again; the fleet agent then sends a
heartbeat every 30 seconds to the control plane, and **One Shot** shows the
server and agent status on one page.

You can also create the optional file from the repository root with:

```bash
make target-env
make target-up
```

The bundled central stack already enables Prometheus's remote-write receiver,
Loki's push API, and the OTel Collector on ports 9090, 3100 and 4318. Its
default bind address is loopback. Set `OBSERVABILITY_BIND_ADDRESS` to a private
interface or put an authenticated TLS gateway in front of those endpoints.

## Connect applications

The Compose project creates the `sreagent-telemetry` network. Another Compose
application can join it and send OTLP to `alloy:4317`:

```yaml
services:
  app:
    environment:
      OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4317
      OTEL_SERVICE_NAME: checkout
      OTEL_RESOURCE_ATTRIBUTES: deployment.environment=production
    networks: [default, telemetry]

networks:
  telemetry:
    external: true
    name: sreagent-telemetry
```

Host processes can use `http://127.0.0.1:4318` for OTLP/HTTP. Keep OTLP
listeners on loopback unless a firewall and authentication boundary protect
them.

## Verify

On the target:

```bash
curl -fsS http://127.0.0.1:12345/-/ready
cd deploy/target-runtime
docker compose ps
# Or: docker-compose ps
```

In central Prometheus:

```promql
up{target="prod-app-01",job=~"target-(node|cadvisor|process|alloy)"}
```

In Loki:

```logql
{target="prod-app-01"}
```

All four `up` series should be `1`. The runtime alert rules cover exporter
failures, sustained CPU/memory pressure, low disk space and inodes, predicted
disk exhaustion, container CPU throttling, and OOM events.

## Security and operating notes

- cAdvisor needs privileged host access to cgroups and the container runtime.
- Alloy runs as root so it can read the Docker socket and system journal. The
  container filesystem is read-only and capabilities are dropped, but access
  to the Docker socket remains highly privileged. Restrict who can change this
  configuration or its image.
- The fleet agent is unprivileged and does not mount the Docker socket. Its
  enrollment token grants heartbeat access for one registered server; protect
  the generated `.env` and rotate the token if it is exposed.
- Central ingestion endpoints must not be exposed unauthenticated to the
  public internet. Prefer a private network, mTLS gateway, or VPN.
- Only stable, low-cardinality labels are indexed. Container IDs are retained
  for correlation; request IDs, user IDs and trace IDs must stay in log content
  or structured metadata.
- Luhn-valid card-like values are redacted, but this is not a complete DLP
  control. Applications must not log credentials, tokens or personal data.
- Alloy persists its Prometheus WAL and log positions in the `alloy-data`
  volume. Do not delete it during routine upgrades.

Official references:

- <https://grafana.com/docs/loki/latest/send-data/promtail/>
- <https://grafana.com/docs/alloy/latest/monitor/monitor-docker-containers/>
- <https://prometheus.io/docs/guides/node-exporter/>
- <https://github.com/google/cadvisor>
