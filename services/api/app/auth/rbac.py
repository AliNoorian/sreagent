"""Authentication and authorisation.

Three ways in, one way out:

    session cookie ─┐
    bearer token   ─┼─► Principal ─► permission set ─► require(scope, action)
    OIDC callback  ─┘

Every request resolves to a `Principal` before any handler runs. Handlers never
check roles by name — they declare the permission they need and the dependency
either grants it or returns 403 with the scope that was missing, which turns
"why can't I see this dashboard" into a one-line answer instead of a support
ticket.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response

from ..db import postgres
from ..config import settings

hasher = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4)

SESSION_COOKIE = "sreagent_session"
CSRF_COOKIE = "sreagent_csrf"
SESSION_TTL = timedelta(hours=int(os.getenv("AUTH_SESSION_TTL_HOURS", "12")))
SESSION_IDLE = timedelta(hours=int(os.getenv("AUTH_SESSION_IDLE_HOURS", "2")))
ROLE_ORDER = {"viewer": 0, "editor": 1, "admin": 2, "owner": 3}


@dataclass
class Principal:
    user_id: str
    login: str
    name: str
    kind: str                       # human | service_account
    org_id: str
    org_slug: str
    role: str                       # highest built-in role in this org
    teams: list[str] = field(default_factory=list)
    permissions: set[tuple[str, str]] = field(default_factory=set)
    tenant: tuple[str, str] = ("org", "main")
    mfa_satisfied: bool = True
    session_id: str | None = None

    def can(self, scope: str, action: str) -> bool:
        """Wildcards match on any trailing segment: a grant on 'dashboards:*'
        covers 'dashboards:uid:checkout-slo'."""
        if (scope, action) in self.permissions:
            return True
        parts = scope.split(":")
        for i in range(len(parts), 0, -1):
            candidate = ":".join(parts[:i - 1] + ["*"]) if i > 1 else "*"
            if (candidate, action) in self.permissions:
                return True
        return False

    def at_least(self, role: str) -> bool:
        return ROLE_ORDER[self.role] >= ROLE_ORDER[role]


# ---------------------------------------------------------------------------
# Password and token primitives
# ---------------------------------------------------------------------------

def hash_password(raw: str) -> str:
    if len(raw) < 12:
        raise ValueError("Passwords must be at least 12 characters.")
    return hasher.hash(raw)


def verify_password(stored: str | None, raw: str) -> bool:
    # Hash regardless so a missing user and a wrong password take the same
    # time. Login endpoints leak account existence through timing otherwise.
    if stored is None:
        hasher.hash(raw)
        return False
    try:
        return hasher.verify(stored, raw)
    except VerifyMismatchError:
        return False


def new_token(prefix: str) -> tuple[str, bytes]:
    """Returns (plaintext shown once, hash to store)."""
    raw = f"{prefix}_{secrets.token_urlsafe(32)}"
    return raw, hashlib.sha256(raw.encode()).digest()


def token_matches(raw: str, stored_hash: bytes) -> bool:
    return hmac.compare_digest(hashlib.sha256(raw.encode()).digest(), stored_hash)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

PERMISSION_SQL = """
WITH me AS (SELECT $1::uuid AS user_id, $2::uuid AS org_id),
     my_teams AS (
        SELECT tm.team_id FROM team_members tm, me WHERE tm.user_id = me.user_id
     ),
     my_role AS (
        SELECT om.role FROM org_members om, me
        WHERE om.user_id = me.user_id AND om.org_id = me.org_id
     )
SELECT DISTINCT p.scope, p.action
FROM permissions p, me
WHERE p.org_id = me.org_id
  AND (
        p.user_id = me.user_id
     OR p.team_id IN (SELECT team_id FROM my_teams)
     OR p.builtin_role = (SELECT role FROM my_role)
     OR (p.builtin_role = 'admin' AND (SELECT role FROM my_role) = 'owner')
     OR (p.builtin_role = 'editor' AND (SELECT role FROM my_role) IN ('admin','owner'))
     OR (p.builtin_role = 'viewer' AND (SELECT role FROM my_role) IN ('editor','admin','owner'))
  )
"""


async def load_principal(user_id: str, org_id: str, session_id: str | None = None,
                         mfa: bool = True) -> Principal:
    row = await postgres.fetchrow(
        """SELECT u.id, u.login, u.name, u.kind, u.disabled,
                  o.id AS org_id, o.slug, o.tenant_label, o.tenant_value,
                  om.role
           FROM users u
           JOIN org_members om ON om.user_id = u.id
           JOIN orgs o ON o.id = om.org_id
           WHERE u.id = $1 AND o.id = $2""",
        user_id, org_id,
    )
    if row is None:
        raise HTTPException(403, "You are not a member of this organisation.")
    if row["disabled"]:
        raise HTTPException(403, "This account is disabled.")

    perms = await postgres.fetch(PERMISSION_SQL, user_id, org_id)
    teams = await postgres.fetch(
        "SELECT t.name FROM teams t JOIN team_members m ON m.team_id = t.id "
        "WHERE m.user_id = $1 AND t.org_id = $2", user_id, org_id,
    )
    return Principal(
        user_id=str(row["id"]), login=row["login"], name=row["name"], kind=row["kind"],
        org_id=str(row["org_id"]), org_slug=row["slug"], role=row["role"],
        teams=[t["name"] for t in teams],
        permissions={(p["scope"], p["action"]) for p in perms},
        tenant=(row["tenant_label"], row["tenant_value"]),
        mfa_satisfied=mfa, session_id=session_id,
    )


async def current_principal(request: Request) -> Principal:
    if raw := request.headers.get("Authorization", "").removeprefix("Bearer ").strip():
        return await _from_api_token(raw, request)
    if cookie := request.cookies.get(SESSION_COOKIE):
        return await _from_session(cookie, request)
    if anon := await _anonymous():
        return anon
    raise HTTPException(401, "Sign in to continue.")


async def _from_session(raw: str, request: Request) -> Principal:
    digest = hashlib.sha256(raw.encode()).digest()
    row = await postgres.fetchrow(
        "SELECT id, user_id, org_id, expires_at, last_used_at, mfa_satisfied "
        "FROM sessions WHERE token_hash = $1", digest,
    )
    now = datetime.now(timezone.utc)
    if row is None or row["expires_at"] < now:
        raise HTTPException(401, "Your session has expired. Sign in again.")
    if now - row["last_used_at"] > SESSION_IDLE:
        await postgres.execute("DELETE FROM sessions WHERE id = $1", row["id"])
        raise HTTPException(401, "Signed out after inactivity.")

    await postgres.execute("UPDATE sessions SET last_used_at = now() WHERE id = $1", row["id"])
    return await load_principal(str(row["user_id"]), str(row["org_id"]),
                                str(row["id"]), row["mfa_satisfied"])


async def _from_api_token(raw: str, request: Request) -> Principal:
    digest = hashlib.sha256(raw.encode()).digest()
    row = await postgres.fetchrow(
        "SELECT id, user_id, org_id, scopes, expires_at, revoked_at "
        "FROM api_tokens WHERE token_hash = $1", digest,
    )
    if row is None or row["revoked_at"] is not None:
        raise HTTPException(401, "This API token is not valid.")
    if row["expires_at"] and row["expires_at"] < datetime.now(timezone.utc):
        raise HTTPException(401, "This API token has expired.")

    await postgres.execute("UPDATE api_tokens SET last_used_at = now() WHERE id = $1", row["id"])
    principal = await load_principal(str(row["user_id"]), str(row["org_id"]))

    # A token can only ever narrow what its owner may do, never widen it.
    if row["scopes"]:
        allowed = {tuple(s.split("#", 1)) for s in row["scopes"]}
        principal.permissions &= allowed
    return principal


async def _anonymous() -> Principal | None:
    """Read-only public access, off by default. Some teams want the Command
    dashboard on a wall display without a kiosk login."""
    row = await postgres.fetchrow(
        "SELECT config FROM auth_providers WHERE kind = 'oidc' AND enabled "
        "AND config ? 'anonymous_org' LIMIT 1"
    )
    if row is None:
        return None
    org = await postgres.fetchrow("SELECT id, slug, tenant_label, tenant_value FROM orgs WHERE slug = $1",
                                  row["config"]["anonymous_org"])
    return Principal(
        user_id="anonymous", login="anonymous", name="Anonymous", kind="human",
        org_id=str(org["id"]), org_slug=org["slug"], role="viewer",
        permissions={("dashboards:*", "read"), ("datasources:*", "query")},
        tenant=(org["tenant_label"], org["tenant_value"]),
    )


# ---------------------------------------------------------------------------
# Dependencies used by routers
# ---------------------------------------------------------------------------

def require(scope: str, action: str):
    """Usage:  @router.post(..., dependencies=[Depends(require('alerts:*','silence'))])"""

    async def dep(principal: Principal = Depends(current_principal)) -> Principal:
        if not principal.can(scope, action):
            await audit(principal, f"{scope}#{action}", "deny")
            raise HTTPException(403, f"You need '{action}' on '{scope}'. "
                                     f"Ask an org admin, or your team lead if this is a team folder.")
        return principal

    return dep


def require_mfa(principal: Principal = Depends(current_principal)) -> Principal:
    if not principal.mfa_satisfied:
        raise HTTPException(403, "Confirm your second factor to perform this action.")
    return principal


async def audit(principal: Principal | None, scope: str, outcome: str,
                action: str = "access", detail: dict | None = None) -> None:
    await postgres.execute(
        """INSERT INTO audit_log (org_id, actor_id, actor_login, actor_kind,
                                  action, scope, outcome, detail)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
        principal.org_id if principal else None,
        principal.user_id if principal and principal.user_id != "anonymous" else None,
        principal.login if principal else None,
        principal.kind if principal else None,
        action, scope, outcome, detail or {},
    )


async def issue_session(response: Response, user_id: str, org_id: str,
                        request: Request, mfa_satisfied: bool) -> tuple[str, str]:
    raw, digest = new_token("sre_sess")
    csrf = secrets.token_urlsafe(32)
    await postgres.execute(
        """WITH issued AS (
               INSERT INTO sessions (
                   user_id, org_id, token_hash, user_agent, ip,
                   mfa_satisfied, expires_at
               )
               VALUES ($1,$2,$3,$4,$5,$6, now() + $7::interval)
               RETURNING user_id
           )
           UPDATE users SET last_seen_at=now()
           WHERE id=(SELECT user_id FROM issued)""",
        user_id, org_id, digest, request.headers.get("user-agent"),
        request.client.host if request.client else None, mfa_satisfied, SESSION_TTL,
    )
    response.set_cookie(
        SESSION_COOKIE, raw,
        httponly=True, secure=settings.cookie_secure, samesite="strict",
        max_age=int(SESSION_TTL.total_seconds()), path="/",
    )
    response.set_cookie(
        CSRF_COOKIE, csrf,
        httponly=False, secure=settings.cookie_secure, samesite="strict",
        max_age=int(SESSION_TTL.total_seconds()), path="/",
    )
    response.headers["X-CSRF-Token"] = csrf
    return raw, csrf
