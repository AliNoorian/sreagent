# Connections and alert management

SREAgent can manage external Prometheus-compatible, Loki, Tempo, Alertmanager,
ClickHouse, and Grafana endpoints from **Admin → Connections**. The address is
used by the API container, so `http://10.1.16.12:9090` must be reachable from
that container—not only from an operator's browser.

## What is implemented

- Create, edit, disable, delete, and choose a default connection per type.
- None, Basic, Bearer, and arbitrary secret-header authentication.
- Public headers, `X-Scope-OrgID`, TLS verification, and a custom CA.
- Encrypted credentials; responses only report whether a secret is present.
- Manual tests and periodic health checks with status, message, and latency.
- Prometheus/compatible PromQL and Loki/LogQL queries through the managed
  connection. Alertmanager and Grafana use their dedicated APIs.
- Live Alertmanager alerts and active silences, including creating and
  expiring silences from SREAgent.
- Custom HTTP notification channels, matcher-based routes, exponential
  retries, idempotency keys, optional HMAC signatures, and delivery history.

Grafana is treated as an external UI/API connection, not as a telemetry
datasource. Its row provides a tested external-dashboard link and the health
probe uses `GET /api/health`. Managed query execution currently covers
Prometheus-compatible and Loki-compatible sources; Alertmanager uses its
dedicated API, while Tempo trace querying remains pre-alpha.

## Installation and upgrades

The API applies versioned SQL migrations under an advisory lock whenever it
starts. This works for both fresh databases and existing Postgres volumes, so
operators do not run individual migration files by hand. Back up Postgres
before upgrading, pull the new version, and rebuild:

```bash
docker compose exec -T postgres \
  pg_dump -U sreagent -d sreagent -Fc > sreagent-before-upgrade.dump
docker compose up -d --build
```

The migration ledger is idempotent, and concurrent API replicas cannot apply
the same migration twice.

## Internal endpoints and SSRF policy

Public destinations are accepted. Loopback, link-local, instance-metadata,
multicast, and private/reserved addresses are blocked unless an administrator
allowlists the exact private network on that connection or notification
channel. Instance-metadata and loopback remain blocked even under a broad
allowlist.

For `http://10.1.16.12:9090`, enter this in the connection editor:

```text
URL:                   http://10.1.16.12:9090
Allowed private CIDRs: 10.1.16.12/32
```

Use the narrowest practical CIDR. The bundled Docker service names are
allowlisted automatically. A global `SREAGENT_OUTBOUND_ALLOW_CIDRS` deployment
override remains available for legacy automation, but per-resource dashboard
allowlists are safer and do not require a container restart.

Redirects are never followed. If a test reports a redirect, store the final
service URL. User information, query strings, and fragments are rejected in
base URLs, so credentials cannot accidentally land in logs.

## Credential encryption and rotation

On a zero-configuration start, SREAgent generates an encryption key in a
dedicated persistent Docker volume. It encrypts connection and notification
secrets with authenticated encryption before they reach Postgres. Notification
destination URLs are encrypted too because Slack-, Teams-, and vendor-style
webhook paths often contain credentials. Saved channels return only a redacted
origin.

Production deployments should replace the generated volume with a key from a
secret manager by setting a mounted file path:

```env
SREAGENT_SECRET_KEY_FILE=/run/secrets/sreagent/control-plane-key
```

For rotation, set `SREAGENT_SECRET_KEY` to a comma-separated key ring with the
new key first and old key second. New secret writes use the first key; reads
try all keys. Edit each connection/channel, choose **replace stored
credentials**, re-enter or preserve the applicable secret fields, and save.
Only remove the old key after every stored secret has been rewritten.

## Alertmanager webhook

SREAgent does not replace Alertmanager. Prometheus still evaluates rules and
Alertmanager still owns grouping, inhibition, and primary paging. The
SREAgent webhook is an additional route for custom channels, so native paging
continues if SREAgent is unavailable.

The bundled Compose stack generates a dedicated webhook token, mounts only
that token into Alertmanager, and installs the SREAgent receiver automatically.
There is nothing to copy into `.env`.

For an external Alertmanager, create a shared token in your secret manager,
mount it into the API and Alertmanager, set the corresponding
`SREAGENT_ALERT_WEBHOOK_TOKEN_FILE` deployment override, and add this catch-all
child route *before* the existing specific routes:

```yaml
route:
  receiver: default
  routes:
    - receiver: sreagent-control-plane
      continue: true
    # Existing PagerDuty, Slack, ticket, and other routes follow.

receivers:
  - name: sreagent-control-plane
    webhook_configs:
      - url: http://api:8080/v1/integrations/alertmanager/main
        send_resolved: true
        http_config:
          authorization:
            type: Bearer
            credentials_file: /run/secrets/sreagent/alert-webhook-token
```

Validate and reload Alertmanager after changing its configuration.

## Custom HTTP actions

The UI describes a channel with fields familiar from `curl`:

- method: `POST`, `PUT`, or `PATCH`;
- URL;
- public and encrypted headers;
- Basic, Bearer, or custom-header authentication;
- body template;
- timeout, accepted 2xx codes, retry count, and backoff;
- TLS verification/custom CA;
- optional HMAC-SHA256 signing secret.

SREAgent never invokes a shell. It renders a bounded template and sends one
HTTP request from its own client. Templates only support field lookup and
`json`/`text` formatting; there are no functions, imports, loops, or code
evaluation.

Example body:

```json
{
  "status": {{ status | json }},
  "receiver": {{ receiver | json }},
  "labels": {{ commonLabels | json }},
  "annotations": {{ commonAnnotations | json }},
  "alerts": {{ alerts | json }}
}
```

Available roots are `status`, `receiver`, `groupKey`, `externalURL`,
`commonLabels`, `commonAnnotations`, `alerts`, and `event`. A request includes
`Idempotency-Key` and `X-SREAgent-Delivery`. When HMAC is configured, it also
includes:

```text
X-SREAgent-Signature: sha256=<hex HMAC of the exact request body>
```

HTTP 429 and 5xx responses, connection failures, and timeouts are retryable.
Other 4xx responses fail immediately. The monitor worker claims queued
deliveries with `FOR UPDATE SKIP LOCKED`, so multiple replicas do not deliver
the same queue record concurrently. Identical Alertmanager webhook retries are
deduplicated for five minutes; normal repeat notifications outside that
transport-retry window still create a new delivery.

Route matchers are checked against Alertmanager's common labels and each alert
in the group. If any alert matches, the complete Alertmanager group is sent;
include `severity` in Alertmanager `group_by` when severity-specific channels
must never receive a mixed group.

## API summary

| Purpose | Endpoint |
|---|---|
| Installation checklist | `/v1/admin/setup` |
| LLM provider save/test | `/v1/admin/llm`, `/v1/admin/llm/test` |
| Connections CRUD | `/v1/admin/connections` |
| Connection test/default | `/v1/admin/connections/{id}/test`, `/default` |
| Managed Prometheus/Loki query | `/v1/datasources/{uid}/query` |
| Live alerts and silences | `/v1/alerting/alerts`, `/v1/alerting/silences` |
| Redacted webhook settings | `/v1/admin/alerting-settings` |
| HTTP channels | `/v1/admin/alert-channels` |
| Matcher routes | `/v1/admin/alert-routes` |
| Delivery history | `/v1/admin/alert-deliveries` |
| Alertmanager receiver | `/v1/integrations/alertmanager/{org}` |

Every management mutation requires an authenticated admin and is written to
the audit log. The dependency also honors the session's MFA-satisfied flag;
full MFA enrollment and recovery flows remain pre-alpha.

The inbound token is accepted only for `SREAGENT_ALERT_WEBHOOK_ORG`; one
deployment-wide token cannot be used to inject alerts into a different
organization by changing the URL.

Upstream endpoint references:

- [Grafana Health API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/other/#health-api)
- [Loki HTTP API](https://grafana.com/docs/loki/latest/reference/loki-http-api/)
- [Tempo HTTP API](https://grafana.com/docs/tempo/latest/api_docs/)
- [Alertmanager management API](https://prometheus.io/docs/alerting/latest/management_api/)
- [Alertmanager API v2 specification](https://github.com/prometheus/alertmanager/blob/main/api/v2/openapi.yaml)
