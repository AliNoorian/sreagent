# Target runtime telemetry

## Scope

Use this runbook for `TargetRuntimeExporterDown`, host CPU/memory/disk alerts,
container throttling, and container OOM alerts emitted by
`deploy/prometheus/rules/target-runtime.yml`.

Start by confirming the affected `target`, `environment`, `site`, `job`,
`mountpoint`, and container `name` labels. Do not restart an application until
you know whether the problem is the workload or only its telemetry collector.

## Collector down

On the target host:

```bash
cd /path/to/sreagent
docker compose \
  --env-file deploy/target-runtime/.env \
  -f deploy/target-runtime/docker-compose.yml \
  ps
docker compose \
  --env-file deploy/target-runtime/.env \
  -f deploy/target-runtime/docker-compose.yml \
  logs --since=15m alloy node-exporter cadvisor
curl -fsS http://127.0.0.1:12345/-/ready
```

Then verify DNS, routing and TLS from the host to the three URLs in
`deploy/target-runtime/.env`. A healthy Alloy UI with remote-write or Loki
component errors usually means an egress, certificate, authentication or
central-ingestion problem. `up{job="target-node"} == 0` with Alloy healthy
usually means node_exporter itself is unhealthy; the equivalent applies to
cAdvisor.

If all collector series disappear, check the expected-target inventory or
external readiness probe. Remote-write series alone cannot alert reliably on a
completely silent host after they become stale.

## High CPU

```promql
100 * (
  1 - avg by (target, cpu) (
    rate(node_cpu_seconds_total{target="$target",mode="idle"}[5m])
  )
)
```

Correlate host CPU with container CPU and selected process groups:

```promql
topk(10, rate(container_cpu_usage_seconds_total{target="$target"}[5m]))
```

```promql
topk(10, rate(namedprocess_namegroup_cpu_seconds_total{target="$target"}[5m]))
```

Check run queue, I/O wait and CPU throttling before scaling or restarting.

## Memory pressure or OOM

Confirm whether memory is reclaimable cache, a single container limit, or
host-wide pressure:

```promql
1 - node_memory_MemAvailable_bytes{target="$target"}
  / node_memory_MemTotal_bytes{target="$target"}
```

```promql
topk(10, container_memory_working_set_bytes{target="$target",name!=""})
```

For an OOM event, capture the container logs, kernel journal and deployment
limit before restarting:

```bash
journalctl -k --since "-30 min" | grep -Ei 'oom|out of memory|killed process'
docker inspect <container> --format '{{json .HostConfig.Memory}}'
```

Restart only after preserving evidence and confirming that retrying the
workload is safe.

## Disk space or inodes

```bash
df -hT
df -ih
findmnt
docker system df
```

Identify growth before deleting anything. Check application logs, Docker
JSON logs, database files and unbounded temporary directories. Use the normal
retention or log-rotation path; do not recursively remove Docker data,
database files, or an unresolved mount.

If prediction fired but current free space is healthy, graph the last 24 hours
and verify that a batch job or backup did not create a temporary linear trend.

## Container CPU throttling

Compare requested/limited CPU with actual utilization. Sustained throttling
with spare host CPU usually means the container limit is too low. Sustained
throttling with saturated host CPU requires capacity or workload reduction.
Do not increase limits blindly on an already saturated host.

## Resolution

Resolve only when:

- the four target `up` series are `1`;
- central ingestion queues are draining without retries;
- the triggering resource metric is below threshold for at least one alert
  evaluation period; and
- Docker and journal logs for the target are current in Loki.
