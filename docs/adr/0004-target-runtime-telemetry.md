# ADR 0004: collect telemetry at the target runtime

**Status:** accepted
**Date:** 2026-07-27

## Context

Central Prometheus, Loki and Tempo cannot observe host namespaces, container
cgroups, local Docker logs or a private system journal without a collector on
the machine being observed. Pull-only exporters also require inbound firewall
rules on every target and do not work well across NAT.

Promtail was originally considered for logs. It reached end of life on March
2, 2026; Grafana states that it will receive no future support or updates and
that future development is in Grafana Alloy.

## Decision

Every Linux Docker runtime gets an outbound telemetry bundle:

- standalone node_exporter for host metrics;
- standalone cAdvisor for container and cgroup metrics;
- Grafana Alloy for scraping and remote writing those exporters, selected
  process metrics, Docker and journal logs, its own health, and an OTLP gateway
  for application metrics, logs and traces.

Every sample and log stream receives stable `org`, `environment`, `site`,
`target` and `runtime` labels. Application identity remains `service.name`.
High-cardinality request, customer and trace identifiers are not metric or
Loki index labels.

Prometheus remote write, Loki push, and OTLP/HTTP are outbound from the target.
The central stack fans OTLP metrics to Prometheus, logs to Loki and traces to
Tempo. Exporter endpoints remain private inside the target Compose network.

## Consequences

- Targets work behind NAT and require no public exporter ports.
- Prometheus's remote-write receiver must be enabled centrally.
- Completely silent targets cannot be enumerated from stale remote-write
  series alone. The service catalog or an external host inventory must remain
  the source of expected targets and should probe Alloy readiness separately.
- cAdvisor and Docker discovery require privileged access to host resources
  and the Docker socket. The containers are pinned, read-only where possible,
  and resource-limited, but access to deployment configuration remains a
  privileged operation.
- Promtail is not an available compatibility mode. Existing Promtail
  installations must be migrated to Alloy.
