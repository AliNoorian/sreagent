# Authentication and access control

Grafana's model, because SREs already know it: an **org** is a tenancy
boundary, **teams** grant access at scale, **folders** group dashboards, and
permissions attach to folders rather than to individual dashboards.

## Roles

| Role | Can |
|---|---|
| Viewer | read dashboards, query datasources, read alerts, One Shot, and saved investigation results |
| Editor | the above, plus run Ask SREAgent investigations, write dashboards, acknowledge and silence alerts, and declare incidents |
| Admin | the above, plus manage users, servers, teams, datasources, auth providers, read the audit log |
| Owner | the above, plus create or change Owner accounts and transfer ownership |

Roles are bundles of `(scope, action)` grants, not special cases in code. A
handler declares what it needs:

```python
@router.post("/alerts/{id}/silence",
             dependencies=[Depends(require("alerts:*", "silence"))])
```

A denial names the missing grant, so "why can't I see this" is answerable in
one line instead of a support thread.

## Sign-in methods

- **Password is active.** It uses argon2id, a 12-character minimum, and
  constant-time handling for missing users.
- **OIDC is an incomplete integration.** The callback, PKCE, and group-sync
  runtime exist, but provider provisioning, encryption-key wiring, and
  lifecycle management are not exposed in the dashboard yet.
- **GitHub OAuth, SAML, LDAP, service-account issuance, MFA
  enrollment/recovery, and anonymous access management are pre-alpha
  extension points**, not finished sign-in methods.

## First owner

A fresh Compose deployment does not ship a default password. It generates a
one-time setup token in a dedicated Docker volume:

```bash
docker compose logs bootstrap-secrets
# Or: docker-compose logs bootstrap-secrets
```

Enter that token in the browser's first-run page and create a password of at
least 12 characters. The server serializes the claim with a database advisory
lock, creates the owner, and makes the token unusable once any user exists.
For non-interactive provisioning, an explicitly managed
`SREAGENT_ADMIN_PASSWORD` remains available as a deployment override.

## Dashboard user administration

Open **Admin → Users & access** to create a password user as Viewer, Editor,
Admin, or Owner. Admins can create and manage Viewer, Editor, and Admin
accounts. Only an Owner can create, promote, demote, disable, or re-enable
another Owner. A user cannot disable or change their own role, and the API
prevents removal of the last active Owner. Disabling an account deletes its
active sessions immediately.

## Group mapping is the part that matters

Getting SSO login right is easy. Getting *offboarding* right is what counts.
The OIDC runtime is designed to re-apply group mappings on **every** sign-in:

```json
[{"group": "sre-*",  "org": "main", "role": "admin",  "team": "sre"},
 {"group": "eng-*",  "org": "main", "role": "editor"},
 {"group": "*",      "org": "main", "role": "viewer"}]
```

First match sets the role; every match contributes a team. Teams the IdP no
longer asserts are removed, and with `revoke_sessions_on_sync` (the default)
existing sessions are cut immediately rather than aging out over 12 hours.
This behavior becomes operational only after the missing provider-management
and secret-lifecycle path is completed.

## Tenancy is enforced in the query, not the UI

Hiding a dashboard is not access control. Every datasource query is rewritten
to force the org's label matcher in:

```promql
# typed by a user in org "retail"
sum(rate(http_requests_total{job="checkout"}[5m]))

# actually executed
sum(rate(http_requests_total{job="checkout",org="retail"}[5m]))
```

This happens at the AST level for PromQL and structurally for LogQL selectors,
on every selector including nested ones, with any user-supplied matcher on that
label stripped first. If the PromQL parser is unavailable the query is
**blocked** rather than run unscoped — a tenancy control that fails open is
worse than one that fails loudly.

## Audit

Implemented authentication events, permission denials, Ask SREAgent run
starts/completions/failures, and management mutations such as user, connection,
alert-route, and server changes land in `audit_log`. Questions are represented
there by SHA-256 rather than plaintext; the complete run stays in
`copilot_runs`. High-frequency fleet heartbeats do not create audit rows; their
current state and bounded time-range history live in the fleet tables. Ship the
audit table to your SIEM as part of the production hardening path.

## What we deliberately did not build

Per-panel permissions. They sound useful, produce an unmaintainable ACL count,
and every deployment that has them ends up with one folder per person. If a
panel is too sensitive for the folder's audience, it belongs in another folder.
