-- Dashboard-managed runtime settings.
--
-- Secrets are encrypted by the API before they reach Postgres. The table
-- stores one active model provider per organisation so the copilot can reload
-- configuration without restarting containers or editing environment files.

CREATE TABLE IF NOT EXISTS model_providers (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id      uuid NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    provider    text NOT NULL,
    base_url    text NOT NULL,
    model       text NOT NULL,
    enabled     boolean NOT NULL DEFAULT true,
    settings    jsonb NOT NULL DEFAULT '{}',
    secrets     bytea,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id)
);

INSERT INTO permissions (org_id, builtin_role, scope, action)
SELECT id, 'admin', 'admin:model', 'admin'
FROM orgs
WHERE NOT EXISTS (
    SELECT 1
    FROM permissions p
    WHERE p.org_id=orgs.id
      AND p.builtin_role='admin'
      AND p.scope='admin:model'
      AND p.action='admin'
);

