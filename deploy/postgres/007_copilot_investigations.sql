-- Authenticated, tenant-scoped Ask SREAgent investigation runs.
--
-- A row is created before the model is called. That makes disconnects,
-- provider failures, and container restarts auditable instead of silently
-- losing the question that initiated the run.

ALTER TABLE copilot_runs
    ADD COLUMN IF NOT EXISTS org_id uuid REFERENCES orgs(id) ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS user_id uuid REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'completed',
    ADD COLUMN IF NOT EXISTS context jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS stopped_because text,
    ADD COLUMN IF NOT EXISTS error text,
    ADD COLUMN IF NOT EXISTS completed_at timestamptz;

DO $$
BEGIN
    ALTER TABLE copilot_runs
        ADD CONSTRAINT copilot_runs_status_check
        CHECK (status IN ('running','completed','failed','cancelled'));
EXCEPTION
    WHEN duplicate_object THEN NULL;
END
$$;

-- Historical pre-authentication rows belonged to the original single
-- organisation. Keep them visible after the tenant column is introduced.
UPDATE copilot_runs
SET org_id = (SELECT id FROM orgs WHERE slug='main')
WHERE org_id IS NULL;

ALTER TABLE copilot_runs
    ALTER COLUMN org_id SET NOT NULL;

UPDATE copilot_runs
SET completed_at = created_at
WHERE status='completed' AND completed_at IS NULL;

CREATE INDEX IF NOT EXISTS copilot_runs_org_created
    ON copilot_runs (org_id, created_at DESC);
CREATE INDEX IF NOT EXISTS copilot_runs_org_status
    ON copilot_runs (org_id, status, created_at DESC);

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT o.id, r.role, 'copilot:*', 'read'
FROM orgs o
CROSS JOIN (VALUES ('viewer'), ('editor'), ('admin')) AS r(role)
WHERE NOT EXISTS (
    SELECT 1 FROM permissions p
    WHERE p.org_id=o.id
      AND p.builtin_role=r.role
      AND p.scope='copilot:*'
      AND p.action='read'
);

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT o.id, r.role, 'copilot:*', 'run'
FROM orgs o
CROSS JOIN (VALUES ('editor'), ('admin')) AS r(role)
WHERE NOT EXISTS (
    SELECT 1 FROM permissions p
    WHERE p.org_id=o.id
      AND p.builtin_role=r.role
      AND p.scope='copilot:*'
      AND p.action='run'
);
