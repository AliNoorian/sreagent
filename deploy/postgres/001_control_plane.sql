-- SREAgent control plane. Small, transactional, boring on purpose.
-- Telemetry lives in ClickHouse; everything a human curates lives here.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- The service catalog is the root object. Register a service once and the
-- provisioner derives dashboards, SLOs, alert routes and a runbook stub.
CREATE TABLE services (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name          text UNIQUE NOT NULL,
    tier          int  NOT NULL CHECK (tier BETWEEN 0 AND 3),   -- 0 = revenue path
    owner_team    text NOT NULL,
    escalation    text NOT NULL,                                -- pagerduty/opsgenie key
    repo_url      text,
    runbook_url   text,
    depends_on    text[] DEFAULT '{}',
    spec          jsonb NOT NULL DEFAULT '{}',                  -- full catalog YAML
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE slos (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    service_id    uuid NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    name          text NOT NULL,                 -- availability | latency | freshness
    objective     numeric(7,4) NOT NULL,         -- 99.9
    window_days   int NOT NULL DEFAULT 30,
    indicator     jsonb NOT NULL,                -- source, good/total predicates
    paused        boolean NOT NULL DEFAULT false,
    UNIQUE (service_id, name)
);

-- Burn-rate evaluations, one row per rule window per tick. Cheap to keep and
-- it makes "was the SLO already burning before the deploy?" answerable.
CREATE TABLE slo_evaluations (
    id            bigserial PRIMARY KEY,
    slo_id        uuid NOT NULL REFERENCES slos(id) ON DELETE CASCADE,
    evaluated_at  timestamptz NOT NULL DEFAULT now(),
    window_label  text NOT NULL,                 -- 5m | 1h | 6h | 3d ...
    good          bigint NOT NULL,
    total         bigint NOT NULL,
    burn_rate     numeric(10,4) NOT NULL,
    budget_left   numeric(7,4) NOT NULL          -- fraction remaining, 0..1
);
CREATE INDEX ON slo_evaluations (slo_id, evaluated_at DESC);

CREATE TABLE dashboards (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug          text UNIQUE NOT NULL,
    title         text NOT NULL,
    service_id    uuid REFERENCES services(id) ON DELETE CASCADE,
    managed_by    text NOT NULL DEFAULT 'user',  -- user | provisioner | git
    spec          jsonb NOT NULL,                -- dashboard JSON model, see /dashboards
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE alerts (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slo_id        uuid REFERENCES slos(id) ON DELETE CASCADE,
    service_id    uuid NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    severity      text NOT NULL CHECK (severity IN ('page','ticket','info')),
    state         text NOT NULL CHECK (state IN ('firing','resolved')),
    fingerprint   text NOT NULL,
    summary       text NOT NULL,
    labels        jsonb NOT NULL DEFAULT '{}',
    started_at    timestamptz NOT NULL DEFAULT now(),
    resolved_at   timestamptz,
    incident_id   uuid
);
CREATE UNIQUE INDEX ON alerts (fingerprint) WHERE state = 'firing';

CREATE TABLE incidents (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    ref           text UNIQUE NOT NULL,          -- INC-2026-0142
    title         text NOT NULL,
    severity      text NOT NULL CHECK (severity IN ('sev1','sev2','sev3','sev4')),
    status        text NOT NULL CHECK (status IN ('open','mitigated','resolved','postmortem','closed')),
    service_id    uuid REFERENCES services(id),
    commander     text,
    started_at    timestamptz NOT NULL DEFAULT now(),
    mitigated_at  timestamptz,
    resolved_at   timestamptz,
    root_cause    text,
    postmortem    text,
    labels        jsonb NOT NULL DEFAULT '{}'
);

-- Every entry is either a human action or a machine observation, and machine
-- observations must carry the query that produced them.
CREATE TABLE incident_timeline (
    id            bigserial PRIMARY KEY,
    incident_id   uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    at            timestamptz NOT NULL DEFAULT now(),
    author        text NOT NULL,                 -- user email or 'copilot'
    kind          text NOT NULL,                 -- note|action|evidence|status|hypothesis
    body          text NOT NULL,
    evidence      jsonb                          -- {tool, args, query, result_ref}
);
CREATE INDEX ON incident_timeline (incident_id, at);

-- Runbooks and past postmortems, chunked and embedded. This is the corpus the
-- copilot is allowed to cite from; nothing else counts as institutional memory.
CREATE TABLE knowledge_chunks (
    id            bigserial PRIMARY KEY,
    source_kind   text NOT NULL,                 -- runbook | postmortem | adr | wiki
    source_ref    text NOT NULL,
    title         text NOT NULL,
    service_name  text,
    chunk_no      int NOT NULL,
    body          text NOT NULL,
    embedding     vector(1024),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON knowledge_chunks (service_name);

-- Full audit of every model call: prompt hash, tools used, tokens, cost,
-- and whether a human accepted the answer. Required for the eval loop.
CREATE TABLE copilot_runs (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id   uuid REFERENCES incidents(id) ON DELETE SET NULL,
    user_email    text,
    model         text NOT NULL,
    provider      text NOT NULL,
    question      text NOT NULL,
    answer        text,
    tool_calls    jsonb NOT NULL DEFAULT '[]',
    prompt_tokens int, output_tokens int, latency_ms int,
    verdict       text CHECK (verdict IN ('helpful','wrong','partial','unrated')) DEFAULT 'unrated',
    created_at    timestamptz NOT NULL DEFAULT now()
);
