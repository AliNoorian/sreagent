-- User administration and the registered server/agent fleet.
--
-- User credentials stay in the existing users table. Fleet enrollment tokens
-- are stored only as SHA-256 hashes; the plaintext is returned once when a
-- server is registered or its token is rotated.

CREATE UNIQUE INDEX IF NOT EXISTS users_login_lower_unique
    ON users (lower(login));

CREATE TABLE IF NOT EXISTS fleet_servers (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id                uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    uid                   text NOT NULL,
    name                  text NOT NULL,
    hostname              text,
    address               text,
    environment           text NOT NULL DEFAULT 'production',
    site                  text NOT NULL DEFAULT 'default',
    description           text NOT NULL DEFAULT '',
    os_name               text,
    os_version            text,
    architecture          text,
    cpu_cores             integer CHECK (cpu_cores IS NULL OR cpu_cores > 0),
    memory_bytes          bigint CHECK (memory_bytes IS NULL OR memory_bytes > 0),
    labels                jsonb NOT NULL DEFAULT '{}',
    enabled               boolean NOT NULL DEFAULT true,
    health_status         text NOT NULL DEFAULT 'unknown'
                          CHECK (health_status IN (
                              'unknown','healthy','degraded','unhealthy',
                              'offline','disabled'
                          )),
    health_message        text,
    enrollment_token_hash bytea NOT NULL,
    token_prefix          text NOT NULL,
    last_heartbeat_at     timestamptz,
    created_by            uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id, uid)
);
CREATE UNIQUE INDEX IF NOT EXISTS fleet_server_token_hash
    ON fleet_servers (enrollment_token_hash);
CREATE INDEX IF NOT EXISTS fleet_servers_status
    ON fleet_servers (org_id, enabled, last_heartbeat_at DESC);

CREATE TABLE IF NOT EXISTS fleet_agents (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    server_id       uuid NOT NULL REFERENCES fleet_servers(id) ON DELETE CASCADE,
    uid             text NOT NULL,
    name            text NOT NULL,
    kind            text NOT NULL,
    version         text,
    endpoint        text,
    capabilities    text[] NOT NULL DEFAULT '{}',
    metadata        jsonb NOT NULL DEFAULT '{}',
    enabled         boolean NOT NULL DEFAULT true,
    health_status   text NOT NULL DEFAULT 'unknown'
                    CHECK (health_status IN (
                        'unknown','healthy','degraded','unhealthy',
                        'offline','disabled'
                    )),
    health_message  text,
    last_seen_at    timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (server_id, uid)
);
CREATE INDEX IF NOT EXISTS fleet_agents_status
    ON fleet_agents (server_id, enabled, health_status, last_seen_at DESC);

-- Every authenticated user can read fleet health. Server registration and
-- token rotation remain administrator-only.
INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT id, role, 'fleet:*', 'read'
FROM orgs
CROSS JOIN (VALUES ('viewer'), ('editor'), ('admin')) AS roles(role)
WHERE NOT EXISTS (
    SELECT 1
    FROM permissions p
    WHERE p.org_id=orgs.id
      AND p.builtin_role=roles.role
      AND p.scope='fleet:*'
      AND p.action='read'
);

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT id, 'admin', 'admin:fleet', 'admin'
FROM orgs
WHERE NOT EXISTS (
    SELECT 1
    FROM permissions p
    WHERE p.org_id=orgs.id
      AND p.builtin_role='admin'
      AND p.scope='admin:fleet'
      AND p.action='admin'
);
