-- Time-range history for the One Shot fleet view.
--
-- One row represents one accepted server heartbeat and contains the complete
-- agent status inventory observed at that instant. Keeping the agents in JSON
-- makes the write atomic while the current-state tables remain normalized.

CREATE TABLE IF NOT EXISTS fleet_heartbeat_history (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    org_id          uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    server_id       uuid NOT NULL REFERENCES fleet_servers(id) ON DELETE CASCADE,
    observed_at     timestamptz NOT NULL DEFAULT now(),
    server_status   text NOT NULL CHECK (server_status IN (
                        'unknown','healthy','degraded','unhealthy',
                        'offline','disabled'
                    )),
    server_message  text,
    agents          jsonb NOT NULL DEFAULT '[]'::jsonb
                    CHECK (jsonb_typeof(agents) = 'array')
);

CREATE INDEX IF NOT EXISTS fleet_heartbeat_history_org_time
    ON fleet_heartbeat_history (org_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS fleet_heartbeat_history_server_time
    ON fleet_heartbeat_history (server_id, observed_at DESC);
