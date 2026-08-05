-- SREAgent telemetry plane.
-- One database for metrics, logs, traces and change events so that correlation
-- is a JOIN instead of a cross-vendor integration project.

CREATE DATABASE IF NOT EXISTS sreagent;

-- ---------------------------------------------------------------------------
-- Metrics: raw samples + a 1-minute rollup used by every dashboard panel.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sreagent.metric_samples
(
    ts        DateTime64(3, 'UTC') CODEC(DoubleDelta, ZSTD(1)),
    service   LowCardinality(String),
    env       LowCardinality(String),
    name      LowCardinality(String),
    value     Float64 CODEC(Gorilla, ZSTD(1)),
    attrs     Map(LowCardinality(String), String)
)
ENGINE = MergeTree
PARTITION BY toDate(ts)
ORDER BY (env, service, name, ts)
TTL toDateTime(ts) + INTERVAL 15 DAY
SETTINGS index_granularity = 8192;

CREATE TABLE IF NOT EXISTS sreagent.metric_1m
(
    ts        DateTime CODEC(DoubleDelta, ZSTD(1)),
    service   LowCardinality(String),
    env       LowCardinality(String),
    name      LowCardinality(String),
    attrs     Map(LowCardinality(String), String),
    count     AggregateFunction(count, UInt64),
    sum       AggregateFunction(sum, Float64),
    min       AggregateFunction(min, Float64),
    max       AggregateFunction(max, Float64),
    quantiles AggregateFunction(quantiles(0.5, 0.9, 0.95, 0.99), Float64)
)
ENGINE = AggregatingMergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (env, service, name, attrs, ts)
TTL ts + INTERVAL 400 DAY;

CREATE MATERIALIZED VIEW IF NOT EXISTS sreagent.metric_1m_mv TO sreagent.metric_1m AS
SELECT
    toStartOfMinute(ts)          AS ts,
    service, env, name, attrs,
    countState()                 AS count,
    sumState(value)              AS sum,
    minState(value)              AS min,
    maxState(value)              AS max,
    quantilesState(0.5, 0.9, 0.95, 0.99)(value) AS quantiles
FROM sreagent.metric_samples
GROUP BY ts, service, env, name, attrs;

-- ---------------------------------------------------------------------------
-- Logs. trace_id is first-class so "show me the logs for this span" is cheap.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sreagent.logs
(
    ts        DateTime64(3, 'UTC') CODEC(DoubleDelta, ZSTD(1)),
    service   LowCardinality(String),
    env       LowCardinality(String),
    severity  Enum8('trace'=1,'debug'=2,'info'=3,'warn'=4,'error'=5,'fatal'=6),
    body      String CODEC(ZSTD(3)),
    trace_id  String CODEC(ZSTD(1)),
    span_id   String CODEC(ZSTD(1)),
    attrs     Map(LowCardinality(String), String),

    INDEX idx_body body TYPE tokenbf_v1(32768, 3, 0) GRANULARITY 4,
    INDEX idx_trace trace_id TYPE bloom_filter(0.01) GRANULARITY 4
)
ENGINE = MergeTree
PARTITION BY toDate(ts)
ORDER BY (env, service, severity, ts)
TTL toDateTime(ts) + INTERVAL 15 DAY;

-- ---------------------------------------------------------------------------
-- Traces. Kept flat; the service graph is derived, not stored twice.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sreagent.spans
(
    ts             DateTime64(3, 'UTC') CODEC(DoubleDelta, ZSTD(1)),
    trace_id       String CODEC(ZSTD(1)),
    span_id        String CODEC(ZSTD(1)),
    parent_span_id String CODEC(ZSTD(1)),
    service        LowCardinality(String),
    env            LowCardinality(String),
    name           LowCardinality(String),
    kind           LowCardinality(String),
    duration_ms    Float64 CODEC(Gorilla, ZSTD(1)),
    status         Enum8('unset'=0,'ok'=1,'error'=2),
    http_status    UInt16,
    peer_service   LowCardinality(String),
    attrs          Map(LowCardinality(String), String),

    INDEX idx_trace trace_id TYPE bloom_filter(0.01) GRANULARITY 4
)
ENGINE = MergeTree
PARTITION BY toDate(ts)
ORDER BY (env, service, name, ts)
TTL toDateTime(ts) + INTERVAL 15 DAY;

-- Service dependency edges, refreshed from spans. The copilot uses this to
-- walk from a symptom to plausible upstreams instead of guessing.
CREATE TABLE IF NOT EXISTS sreagent.service_edges
(
    ts       DateTime,
    env      LowCardinality(String),
    client   LowCardinality(String),
    server   LowCardinality(String),
    calls    AggregateFunction(count, UInt64),
    errors   AggregateFunction(sum, UInt64),
    latency  AggregateFunction(quantiles(0.5, 0.99), Float64)
)
ENGINE = AggregatingMergeTree
ORDER BY (env, client, server, ts)
TTL ts + INTERVAL 90 DAY;

CREATE MATERIALIZED VIEW IF NOT EXISTS sreagent.service_edges_mv TO sreagent.service_edges AS
SELECT
    toStartOfMinute(ts) AS ts,
    env,
    peer_service        AS client,
    service             AS server,
    countState()        AS calls,
    sumState(toUInt64(status = 'error')) AS errors,
    quantilesState(0.5, 0.99)(duration_ms) AS latency
FROM sreagent.spans
WHERE peer_service != ''
GROUP BY ts, env, client, server;

-- ---------------------------------------------------------------------------
-- Change events. ~70% of incidents start with a change; treating deploys,
-- flag flips and config pushes as telemetry is the cheapest RCA win there is.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sreagent.changes
(
    ts        DateTime64(3, 'UTC'),
    service   LowCardinality(String),
    env       LowCardinality(String),
    kind      Enum8('deploy'=1,'rollback'=2,'flag'=3,'config'=4,'infra'=5,'scale'=6),
    version   String,
    commit_sha String,
    actor     String,
    summary   String,
    url       String,
    attrs     Map(LowCardinality(String), String)
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (env, service, ts)
TTL toDateTime(ts) + INTERVAL 400 DAY;
