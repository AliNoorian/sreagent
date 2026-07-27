# Authentication and access control

Grafana's model, because SREs already know it: an **org** is a tenancy
boundary, **teams** grant access at scale, **folders** group dashboards, and
permissions attach to folders rather than to individual dashboards.

## Roles

| Role | Can |
|---|---|
| Viewer | read dashboards, query datasources, read alerts |
| Editor | the above, plus write dashboards, acknowledge and silence alerts, run copilot investigations, declare incidents |
| Admin | the above, plus manage users, teams, datasources, auth providers, read the audit log |
| Owner | the above, plus delete the org and transfer ownership |

Roles are bundles of `(scope, action)` grants, not special cases in code. A
handler declares what it needs:

```python
@router.post("/alerts/{id}/silence",
             dependencies=[Depends(require("alerts:*", "silence"))])
```

A denial names the missing grant, so "why can't I see this" is answerable in
one line instead of a support thread.

## Sign-in methods

- **Password.** argon2id, 12-character minimum, constant-time on missing users.
- **OIDC.** Okta, Keycloak, Entra ID, Auth0, Google Workspace. PKCE always.
- **GitHub OAuth**, because it's what half of infra teams actually use.
- **SAML** and **LDAP** for the environments that require them.
- **Service accounts** with scoped tokens for CI, Terraform and scripts.
- **Anonymous read-only**, off by default, for wall displays.

## Group mapping is the part that matters

Getting SSO login right is easy. Getting *offboarding* right is what counts.
SREAgent re-applies group mappings on **every** sign-in:

```json
[{"group": "sre-*",  "org": "main", "role": "admin",  "team": "sre"},
 {"group": "eng-*",  "org": "main", "role": "editor"},
 {"group": "*",      "org": "main", "role": "viewer"}]
```

First match sets the role; every match contributes a team. Teams the IdP no
longer asserts are removed, and with `revoke_sessions_on_sync` (the default)
existing sessions are cut immediately rather than aging out over 12 hours.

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

Every authentication, permission denial, dashboard write, silence, token use
and copilot run lands in `audit_log`. The API role has INSERT and SELECT only;
no UPDATE, no DELETE. Admins read it in-app; ship it to your SIEM with the
webhook exporter.

## What we deliberately did not build

Per-panel permissions. They sound useful, produce an unmaintainable ACL count,
and every deployment that has them ends up with one folder per person. If a
panel is too sensitive for the folder's audience, it belongs in another folder.
