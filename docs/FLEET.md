# Server inventory and One Shot

SREAgent keeps an explicit inventory because telemetry alone cannot tell the
difference between a server that was intentionally removed and one that
silently stopped sending.

## Register a server

Sign in as Admin or Owner and open **Servers**.

1. Enter a stable UID, display name, hostname/address, environment, and site.
2. Add the agents expected on the server. The standard target bundle preloads
   Node Exporter, cAdvisor, and Grafana Alloy.
3. Choose **Register server**.
4. Copy the generated environment immediately. The enrollment token is shown
   only in this response.
5. Save it as `deploy/target-runtime/.env` on the target and run:

   ```bash
   docker compose up -d --build
   # Or: docker-compose up -d --build
   ```

The generated environment includes `SREAGENT_AGENT_PROBES`, so custom agents
with HTTP health endpoints are reported by the same fleet process.

## Status semantics

| Status | Meaning |
|---|---|
| `unknown` | Registered but no heartbeat has arrived |
| `healthy` | A recent heartbeat and all enabled registered agents are healthy |
| `degraded` | The server is reachable but one or more expected agents are unknown or need attention |
| `unhealthy` | The target reports host-level failure |
| `offline` | No heartbeat arrived inside the stale window |

The default stale window is 120 seconds and can be changed with
`SREAGENT_FLEET_STALE_AFTER_S` between 60 and 3600 seconds. One Shot sorts
attention states before healthy systems.

## Refresh and historical ranges

The One Shot toolbar controls these independently:

- **Auto refresh:** Off, 5s, 10s, 30s, 1m, or 5m. The selected value is saved
  in the browser. **Refresh now** always takes an immediate snapshot.
- **Time range:** Last 15m, 1h, 6h, 24h, 7d, 30d, or custom local From/To
  timestamps.

Every accepted heartbeat is stored atomically with the complete server and
agent status inventory. The history API downsamples long ranges before sending
them to the browser. Empty timeline segments mean no heartbeat sample was
received; they are not counted as healthy.

History is retained for 30 days by default. Set
`SREAGENT_FLEET_HISTORY_RETENTION_DAYS` to a value from 1 through 365 before
starting the API to change it. A requested range cannot be longer than the
configured retention period.

## Token handling

Enrollment uses `Authorization: Bearer sre_fleet_…` on
`POST /api/v1/fleet/heartbeat`. The API stores only the SHA-256 token hash and
a non-secret display prefix. Rotating a token invalidates the previous value
immediately and returns the replacement once.

Treat the generated `.env` as a secret. Keep the control-plane URL on a private
network or authenticated TLS ingress, restrict file permissions, and do not
commit it. The heartbeat reporter sends no command output, log content,
credentials, container configuration, or Docker-socket data.
