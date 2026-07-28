-- Managed connections and alert delivery control plane.
-- Existing installs apply this with the migration command documented in
-- docs/CONNECTIONS_AND_ALERTING.md; fresh installs run it automatically.

CREATE EXTENSION IF NOT EXISTS citext;

ALTER TABLE datasources DROP CONSTRAINT IF EXISTS datasources_kind_check;
ALTER TABLE datasources
    ADD CONSTRAINT datasources_kind_check
    CHECK (kind IN ('prometheus','loki','clickhouse','tempo','alertmanager','grafana'));

ALTER TABLE datasources
    ADD COLUMN IF NOT EXISTS enabled boolean NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS health_status text NOT NULL DEFAULT 'unknown',
    ADD COLUMN IF NOT EXISTS health_message text,
    ADD COLUMN IF NOT EXISTS last_checked_at timestamptz,
    ADD COLUMN IF NOT EXISTS last_latency_ms integer,
    ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

ALTER TABLE datasources DROP CONSTRAINT IF EXISTS datasources_health_status_check;
ALTER TABLE datasources
    ADD CONSTRAINT datasources_health_status_check
    CHECK (health_status IN ('unknown','healthy','unhealthy'));

-- Older hand-written records may have more than one default for a type.
-- Keep the oldest deterministically before enforcing the invariant.
WITH ranked_defaults AS (
    SELECT id,
           row_number() OVER (
               PARTITION BY org_id, kind
               ORDER BY created_at, id
           ) AS position
    FROM datasources
    WHERE is_default
)
UPDATE datasources AS datasource
SET is_default=false, updated_at=now()
FROM ranked_defaults
WHERE datasource.id=ranked_defaults.id
  AND ranked_defaults.position > 1;

CREATE UNIQUE INDEX IF NOT EXISTS one_default_datasource_per_kind
    ON datasources (org_id, kind) WHERE is_default;
CREATE INDEX IF NOT EXISTS datasources_health_due
    ON datasources (last_checked_at) WHERE enabled;

-- A channel is a safe, structured HTTP action. SREAgent never executes a
-- shell or accepts an arbitrary curl command.
CREATE TABLE IF NOT EXISTS notification_channels (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id            uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    uid               text NOT NULL,
    name              text NOT NULL,
    kind              text NOT NULL DEFAULT 'http'
                      CHECK (kind IN ('http')),
    enabled           boolean NOT NULL DEFAULT true,
    config            jsonb NOT NULL DEFAULT '{}',
    secrets           bytea,
    health_status     text NOT NULL DEFAULT 'unknown'
                      CHECK (health_status IN ('unknown','healthy','unhealthy')),
    health_message    text,
    last_checked_at   timestamptz,
    last_latency_ms   integer,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id, uid)
);

CREATE TABLE IF NOT EXISTS alert_routes (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id      uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    name        text NOT NULL,
    enabled     boolean NOT NULL DEFAULT true,
    priority    integer NOT NULL DEFAULT 100,
    matchers    jsonb NOT NULL DEFAULT '[]',
    continue    boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id, name)
);
CREATE INDEX IF NOT EXISTS alert_routes_order
    ON alert_routes (org_id, enabled, priority, created_at);

CREATE TABLE IF NOT EXISTS alert_route_channels (
    route_id    uuid NOT NULL REFERENCES alert_routes(id) ON DELETE CASCADE,
    channel_id  uuid NOT NULL REFERENCES notification_channels(id) ON DELETE RESTRICT,
    PRIMARY KEY (route_id, channel_id)
);

ALTER TABLE alert_route_channels
    DROP CONSTRAINT IF EXISTS alert_route_channels_channel_id_fkey;
ALTER TABLE alert_route_channels
    ADD CONSTRAINT alert_route_channels_channel_id_fkey
    FOREIGN KEY (channel_id) REFERENCES notification_channels(id) ON DELETE RESTRICT;

CREATE TABLE IF NOT EXISTS alert_batches (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id       uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    status       text NOT NULL CHECK (status IN ('firing','resolved')),
    receiver     text,
    group_key    text,
    labels       jsonb NOT NULL DEFAULT '{}',
    annotations  jsonb NOT NULL DEFAULT '{}',
    payload      jsonb NOT NULL,
    dedupe_key   text,
    received_at  timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE alert_batches ADD COLUMN IF NOT EXISTS dedupe_key text;
CREATE INDEX IF NOT EXISTS alert_batches_recent
    ON alert_batches (org_id, received_at DESC);
CREATE INDEX IF NOT EXISTS alert_batches_dedupe
    ON alert_batches (org_id, dedupe_key, received_at DESC);

CREATE TABLE IF NOT EXISTS managed_alerts (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    fingerprint   text NOT NULL,
    state         text NOT NULL CHECK (state IN ('firing','resolved')),
    labels        jsonb NOT NULL DEFAULT '{}',
    annotations   jsonb NOT NULL DEFAULT '{}',
    starts_at     timestamptz,
    ends_at       timestamptz,
    generator_url text,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS managed_alerts_state
    ON managed_alerts (org_id, state, last_seen_at DESC);

CREATE TABLE IF NOT EXISTS notification_deliveries (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id            uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    batch_id          uuid NOT NULL REFERENCES alert_batches(id) ON DELETE CASCADE,
    route_id          uuid REFERENCES alert_routes(id) ON DELETE SET NULL,
    channel_id        uuid NOT NULL REFERENCES notification_channels(id) ON DELETE CASCADE,
    status            text NOT NULL DEFAULT 'queued'
                      CHECK (status IN ('queued','attempting','retrying','delivered','failed')),
    attempt           integer NOT NULL DEFAULT 0,
    next_attempt_at   timestamptz NOT NULL DEFAULT now(),
    response_status   integer,
    response_excerpt  text,
    error             text,
    latency_ms        integer,
    created_at        timestamptz NOT NULL DEFAULT now(),
    delivered_at      timestamptz,
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (batch_id, route_id, channel_id)
);
CREATE INDEX IF NOT EXISTS notification_delivery_queue
    ON notification_deliveries (next_attempt_at, created_at)
    WHERE status IN ('queued','retrying');
CREATE INDEX IF NOT EXISTS notification_delivery_recent
    ON notification_deliveries (org_id, created_at DESC);

CREATE TABLE IF NOT EXISTS notification_delivery_attempts (
    id                bigserial PRIMARY KEY,
    delivery_id       uuid NOT NULL REFERENCES notification_deliveries(id) ON DELETE CASCADE,
    attempt           integer NOT NULL,
    at                timestamptz NOT NULL DEFAULT now(),
    response_status   integer,
    response_excerpt  text,
    error             text,
    latency_ms        integer
);

-- Delivery records are audit evidence. Removing a channel may remove its
-- active route joins, but it must never cascade-delete delivery history.
ALTER TABLE notification_deliveries
    DROP CONSTRAINT IF EXISTS notification_deliveries_channel_id_fkey;
ALTER TABLE notification_deliveries
    ADD CONSTRAINT notification_deliveries_channel_id_fkey
    FOREIGN KEY (channel_id) REFERENCES notification_channels(id) ON DELETE RESTRICT;

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT id, 'admin', 'admin:alerting', 'admin'
FROM orgs
WHERE NOT EXISTS (
    SELECT 1 FROM permissions p
    WHERE p.org_id=orgs.id
      AND p.builtin_role='admin'
      AND p.scope='admin:alerting'
      AND p.action='admin'
);

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT id, 'admin', 'alerts:*', action
FROM orgs
CROSS JOIN (VALUES ('read'), ('ack'), ('silence')) AS actions(action)
WHERE NOT EXISTS (
    SELECT 1 FROM permissions p
    WHERE p.org_id=orgs.id
      AND p.builtin_role='admin'
      AND p.scope='alerts:*'
      AND p.action=actions.action
);
