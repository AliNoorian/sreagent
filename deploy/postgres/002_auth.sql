-- SREAgent identity and access control.
--
-- Modelled closely on Grafana's org/team/role structure, because SREs already
-- know it and because it turns out to be the right shape: an org is a hard
-- tenancy boundary, teams are how you grant access at scale, folders are how
-- you group dashboards, and permissions attach to folders rather than to
-- individual dashboards so the ACL count stays sane.
--
-- Differences from Grafana, all deliberate:
--   * permissions are explicit rows, not a role enum with special cases
--   * service accounts and human users share a table, so "who ran this query"
--     has one answer regardless of who asked
--   * every mutation lands in audit_log, including reads of secrets

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

-- ---------------------------------------------------------------------------
-- Tenancy
-- ---------------------------------------------------------------------------
CREATE TABLE orgs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug        text UNIQUE NOT NULL,
    name        text NOT NULL,
    -- Query-time tenancy: every datasource query is rewritten to include this
    -- label matcher. A viewer in org 'retail' cannot read 'platform' metrics
    -- even by hand-writing PromQL.
    tenant_label text NOT NULL DEFAULT 'org',
    tenant_value text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind          text NOT NULL DEFAULT 'human' CHECK (kind IN ('human','service_account')),
    login         text UNIQUE NOT NULL,
    email         citext UNIQUE,
    name          text NOT NULL,
    -- argon2id. NULL for SSO-only users and service accounts; a NULL hash can
    -- never match, so there is no "empty password" edge case to get wrong.
    password_hash text,
    password_set_at timestamptz,
    totp_secret   bytea,                      -- pgcrypto-encrypted, NULL = MFA off
    mfa_enforced  boolean NOT NULL DEFAULT false,
    disabled      boolean NOT NULL DEFAULT false,
    last_seen_at  timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE org_members (
    org_id  uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role    text NOT NULL CHECK (role IN ('viewer','editor','admin','owner')),
    PRIMARY KEY (org_id, user_id)
);

CREATE TABLE teams (
    id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id   uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    name     text NOT NULL,
    -- Teams map to on-call rotations and to service ownership, so a page and a
    -- dashboard permission resolve through the same object.
    escalation_target text,
    UNIQUE (org_id, name)
);

CREATE TABLE team_members (
    team_id uuid NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    is_lead boolean NOT NULL DEFAULT false,
    PRIMARY KEY (team_id, user_id)
);

-- ---------------------------------------------------------------------------
-- Permissions
--
-- One row = "this subject may do this action on this object". Roles are just
-- named bundles of these, expanded at grant time. Resolution is a single
-- indexed query, which matters because it runs on every request.
-- ---------------------------------------------------------------------------
CREATE TABLE folders (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id     uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    parent_id  uuid REFERENCES folders(id) ON DELETE CASCADE,
    slug       text NOT NULL,
    title      text NOT NULL,
    UNIQUE (org_id, parent_id, slug)
);

CREATE TABLE permissions (
    id           bigserial PRIMARY KEY,
    org_id       uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    -- exactly one subject
    user_id      uuid REFERENCES users(id) ON DELETE CASCADE,
    team_id      uuid REFERENCES teams(id) ON DELETE CASCADE,
    builtin_role text CHECK (builtin_role IN ('viewer','editor','admin')),
    -- object: scope is 'dashboards:uid:x', 'folders:uid:y', 'datasources:uid:z',
    -- 'alerts:*', 'admin:users', ... wildcards allowed on the last segment
    scope        text NOT NULL,
    action       text NOT NULL,   -- read | write | delete | query | admin | silence | ack
    granted_by   uuid REFERENCES users(id),
    granted_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT one_subject CHECK (
        (user_id IS NOT NULL)::int + (team_id IS NOT NULL)::int + (builtin_role IS NOT NULL)::int = 1
    )
);
CREATE INDEX ON permissions (org_id, scope, action);
CREATE INDEX ON permissions (user_id) WHERE user_id IS NOT NULL;
CREATE INDEX ON permissions (team_id) WHERE team_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- Sessions and tokens
-- ---------------------------------------------------------------------------
CREATE TABLE sessions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    org_id        uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    -- We store only a hash. A leaked database dump does not hand over live
    -- sessions.
    token_hash    bytea NOT NULL UNIQUE,
    rotated_from  uuid REFERENCES sessions(id) ON DELETE SET NULL,
    user_agent    text,
    ip            inet,
    mfa_satisfied boolean NOT NULL DEFAULT false,
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_used_at  timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL
);
CREATE INDEX ON sessions (user_id, expires_at DESC);

CREATE TABLE api_tokens (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id      uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,  -- usually a service account
    name        text NOT NULL,
    prefix      text NOT NULL,               -- sreagent_sa_xxxxx, shown in the UI
    token_hash  bytea NOT NULL UNIQUE,
    scopes      text[] NOT NULL DEFAULT '{}',
    expires_at  timestamptz,                 -- NULL = never, and the UI nags about it
    last_used_at timestamptz,
    revoked_at  timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- External identity: OIDC / SAML / LDAP
-- ---------------------------------------------------------------------------
CREATE TABLE auth_providers (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind          text NOT NULL CHECK (kind IN ('oidc','saml','ldap','github','google')),
    name          text NOT NULL,             -- shown on the login button
    enabled       boolean NOT NULL DEFAULT true,
    config        jsonb NOT NULL,            -- issuer, client_id, scopes, attribute map
    client_secret bytea,                     -- pgcrypto-encrypted at rest
    -- Group claims from the IdP map to SREAgent teams and roles. Sync on every
    -- login so an offboarding in the IdP takes effect on next sign-in, and
    -- revoke_sessions_on_sync makes it immediate.
    group_mappings jsonb NOT NULL DEFAULT '[]',
    auto_create_users boolean NOT NULL DEFAULT true,
    revoke_sessions_on_sync boolean NOT NULL DEFAULT true
);

CREATE TABLE user_identities (
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider_id uuid NOT NULL REFERENCES auth_providers(id) ON DELETE CASCADE,
    subject     text NOT NULL,               -- 'sub' claim, stable across email changes
    claims      jsonb NOT NULL DEFAULT '{}',
    linked_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider_id, subject)
);

-- ---------------------------------------------------------------------------
-- Datasource credentials. Secrets never leave the API process.
-- ---------------------------------------------------------------------------
CREATE TABLE datasources (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id      uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    uid         text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('prometheus','loki','clickhouse','tempo','alertmanager')),
    name        text NOT NULL,
    url         text NOT NULL,
    is_default  boolean NOT NULL DEFAULT false,
    settings    jsonb NOT NULL DEFAULT '{}',  -- scrape interval, http method, tls, headers
    secrets     bytea,                        -- pgcrypto-encrypted basic auth / bearer
    UNIQUE (org_id, uid)
);

-- ---------------------------------------------------------------------------
-- Audit. Append-only; the API role has INSERT and SELECT, no UPDATE or DELETE.
-- ---------------------------------------------------------------------------
CREATE TABLE audit_log (
    id         bigserial PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    org_id     uuid,
    actor_id   uuid,
    actor_login text,
    actor_kind text,
    action     text NOT NULL,      -- auth.login, dashboard.write, alert.silence, query.run
    scope      text,
    outcome    text NOT NULL CHECK (outcome IN ('allow','deny','error')),
    ip         inet,
    detail     jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON audit_log (org_id, at DESC);
CREATE INDEX ON audit_log (actor_id, at DESC);
CREATE INDEX ON audit_log (action, at DESC);

-- ---------------------------------------------------------------------------
-- Seed: one org, the built-in role grants, an admin, and the default folders
-- backing the three dashboards.
-- ---------------------------------------------------------------------------
INSERT INTO orgs (slug, name, tenant_value) VALUES ('main', 'Main', 'main');

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT o.id, r.role, s.scope, s.action
FROM orgs o
CROSS JOIN (VALUES ('viewer'), ('editor'), ('admin')) AS r(role)
CROSS JOIN (VALUES
    ('dashboards:*',  'read'),
    ('datasources:*', 'query'),
    ('alerts:*',      'read')
) AS s(scope, action)
WHERE o.slug = 'main';

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT o.id, r.role, s.scope, s.action
FROM orgs o
CROSS JOIN (VALUES ('editor'), ('admin')) AS r(role)
CROSS JOIN (VALUES
    ('dashboards:*', 'write'),
    ('alerts:*',     'ack'),
    ('alerts:*',     'silence'),
    ('incidents:*',  'write')
) AS s(scope, action)
WHERE o.slug = 'main';

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT o.id, 'admin', s.scope, s.action
FROM orgs o
CROSS JOIN (VALUES
    ('admin:users',       'admin'),
    ('admin:teams',       'admin'),
    ('admin:datasources', 'admin'),
    ('admin:auth',        'admin'),
    ('audit:*',           'read')
) AS s(scope, action)
WHERE o.slug = 'main';

INSERT INTO folders (org_id, slug, title)
SELECT o.id, f.slug, f.title FROM orgs AS o
CROSS JOIN (VALUES
    ('command',  'Command · fleet and SLO management'),
    ('watch',    'Watch · service monitoring'),
    ('alerts',   'Alerts · firing, silences and on-call'),
    ('team',     'Team dashboards')
) AS f(slug, title)
WHERE o.slug = 'main';
