"""Single sign-on.

Supports any OIDC provider (Okta, Keycloak, Entra ID, Auth0, Google Workspace)
plus GitHub OAuth, which is not OIDC but is what half of infra teams actually
use. SAML lives in `saml.py`; LDAP in `ldap.py`. All four converge on the same
`upsert_identity` call, so group mapping and session issuance have exactly one
implementation.

The part worth reading is `sync_groups`. Getting SSO login right is easy;
getting *offboarding* right is what matters, and that means group claims are
re-applied on every sign-in and stale sessions are cut.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from ..db import postgres
from .rbac import Principal, audit, issue_session, load_principal

router = APIRouter()
_STATE_TTL = 600


@router.get("/auth/providers")
async def list_providers() -> dict:
    """Drives the buttons on the login screen. Never returns secrets."""
    rows = await postgres.fetch(
        "SELECT id, kind, name FROM auth_providers WHERE enabled ORDER BY name"
    )
    local = await postgres.fetchval("SELECT count(*) FROM users WHERE password_hash IS NOT NULL")
    return {
        "password_enabled": local > 0,
        "providers": [
            {"id": str(r["id"]), "kind": r["kind"], "name": r["name"],
             "start_url": f"/v1/auth/sso/{r['id']}/start"}
            for r in rows
        ],
    }


@router.get("/auth/sso/{provider_id}/start")
async def start(provider_id: str, request: Request, next: str = "/") -> RedirectResponse:
    provider = await _provider(provider_id)
    cfg = provider["config"]

    # PKCE, always. Public-client flows without it are replayable, and there is
    # no cost to using it with a confidential client.
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)

    await postgres.execute(
        "INSERT INTO sso_states (state, provider_id, verifier, next, expires_at) "
        "VALUES ($1,$2,$3,$4, now() + make_interval(secs => $5))",
        state, provider_id, verifier, next, _STATE_TTL,
    )

    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": cfg["redirect_uri"],
        "response_type": "code",
        "scope": cfg.get("scopes", "openid profile email groups"),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return RedirectResponse(f"{cfg['authorize_endpoint']}?{urlencode(params)}")


@router.get("/auth/sso/{provider_id}/callback")
async def callback(provider_id: str, code: str, state: str,
                   request: Request, response: Response):
    row = await postgres.fetchrow(
        "DELETE FROM sso_states WHERE state = $1 AND provider_id = $2 "
        "AND expires_at > now() RETURNING verifier, next",
        state, provider_id,
    )
    if row is None:
        # Single-use, time-bounded, provider-bound. A replayed or cross-provider
        # state fails here rather than three steps later.
        raise HTTPException(400, "This sign-in link has expired or was already used. Start again.")

    provider = await _provider(provider_id)
    cfg = provider["config"]
    secret = await _decrypt_secret(provider_id)

    async with httpx.AsyncClient(timeout=15) as client:
        token_response = await client.post(cfg["token_endpoint"], data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": cfg["redirect_uri"],
            "client_id": cfg["client_id"],
            "client_secret": secret,
            "code_verifier": row["verifier"],
        })
        token_response.raise_for_status()
        tokens = token_response.json()

        userinfo_response = await client.get(
            cfg["userinfo_endpoint"],
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        userinfo_response.raise_for_status()
        claims = userinfo_response.json()

    principal = await upsert_identity(provider, claims, request, response)
    await audit(principal, "auth", "allow", action="auth.login.sso",
                detail={"provider": provider["name"]})
    return RedirectResponse(row["next"] or "/", status_code=303)


async def upsert_identity(provider: dict, claims: dict,
                          request: Request, response: Response) -> Principal:
    attr = provider["config"].get("attribute_map", {})
    subject = claims[attr.get("subject", "sub")]
    email = claims.get(attr.get("email", "email"))
    name = claims.get(attr.get("name", "name")) or email
    groups = claims.get(attr.get("groups", "groups"), []) or []

    existing = await postgres.fetchrow(
        "SELECT user_id FROM user_identities WHERE provider_id = $1 AND subject = $2",
        provider["id"], subject,
    )

    if existing:
        user_id = existing["user_id"]
    elif provider["auto_create_users"]:
        # Match on email first so a person who had a local account before SSO
        # was turned on keeps their dashboards and permissions.
        user_id = await postgres.fetchval("SELECT id FROM users WHERE email = $1", email)
        if user_id is None:
            user_id = await postgres.fetchval(
                "INSERT INTO users (login, email, name) VALUES ($1,$2,$3) RETURNING id",
                email or subject, email, name,
            )
        await postgres.execute(
            "INSERT INTO user_identities (user_id, provider_id, subject, claims) "
            "VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING",
            user_id, provider["id"], subject, claims,
        )
    else:
        raise HTTPException(403, "No SREAgent account is linked to this identity, "
                                 "and this provider does not create accounts automatically.")

    org_id, role = await sync_groups(user_id, provider, groups)
    await issue_session(response, str(user_id), str(org_id), request, mfa_satisfied=True)
    return await load_principal(str(user_id), str(org_id))


async def sync_groups(user_id, provider: dict, groups: list[str]) -> tuple[str, str]:
    """Re-apply IdP group mappings on every login.

    Mappings look like:
        [{"group": "sre-leads",  "org": "main", "role": "admin",  "team": "sre"},
         {"group": "eng-*",      "org": "main", "role": "editor"},
         {"group": "*",          "org": "main", "role": "viewer"}]

    First match wins for the role; every match contributes its team. Teams the
    IdP no longer asserts are removed — that is the whole point.
    """
    import fnmatch

    mappings = provider["group_mappings"]
    role, org_slug, wanted_teams = None, None, set()

    for mapping in mappings:
        if any(fnmatch.fnmatch(g, mapping["group"]) for g in groups) or mapping["group"] == "*":
            if role is None:
                role, org_slug = mapping["role"], mapping["org"]
            if team := mapping.get("team"):
                wanted_teams.add(team)

    if role is None:
        raise HTTPException(403, "Your identity provider groups do not grant access to any "
                                 "SREAgent organisation. Ask your admin about group mappings.")

    org_id = await postgres.fetchval("SELECT id FROM orgs WHERE slug = $1", org_slug)
    await postgres.execute(
        """INSERT INTO org_members (org_id, user_id, role) VALUES ($1,$2,$3)
           ON CONFLICT (org_id, user_id) DO UPDATE SET role = EXCLUDED.role""",
        org_id, user_id, role,
    )

    current = {r["name"]: r["id"] for r in await postgres.fetch(
        "SELECT t.name, t.id FROM teams t JOIN team_members m ON m.team_id = t.id "
        "WHERE m.user_id = $1 AND t.org_id = $2", user_id, org_id)}

    for team in wanted_teams - current.keys():
        team_id = await postgres.fetchval(
            "INSERT INTO teams (org_id, name) VALUES ($1,$2) "
            "ON CONFLICT (org_id, name) DO UPDATE SET name = EXCLUDED.name RETURNING id",
            org_id, team,
        )
        await postgres.execute(
            "INSERT INTO team_members (team_id, user_id) VALUES ($1,$2) ON CONFLICT DO NOTHING",
            team_id, user_id,
        )

    for stale in current.keys() - wanted_teams:
        await postgres.execute("DELETE FROM team_members WHERE team_id = $1 AND user_id = $2",
                               current[stale], user_id)

    if provider["revoke_sessions_on_sync"] and (current.keys() - wanted_teams):
        # Access was removed. Do not wait for the old session to age out.
        await postgres.execute("DELETE FROM sessions WHERE user_id = $1", user_id)

    return org_id, role


async def _provider(provider_id: str) -> dict:
    row = await postgres.fetchrow(
        "SELECT * FROM auth_providers WHERE id = $1 AND enabled", provider_id)
    if row is None:
        raise HTTPException(404, "That sign-in method is not available.")
    return dict(row)


async def _decrypt_secret(provider_id: str) -> str:
    return await postgres.fetchval(
        "SELECT pgp_sym_decrypt(client_secret, current_setting('sreagent.secret_key')) "
        "FROM auth_providers WHERE id = $1", provider_id,
    )
