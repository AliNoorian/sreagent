from __future__ import annotations

import hashlib
import hmac
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..auth.rbac import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    Principal,
    audit,
    current_principal,
    hash_password,
    issue_session,
    load_principal,
    verify_password,
)
from ..config import settings
from ..db import postgres

router = APIRouter()
log = logging.getLogger("sreagent.auth")


class LoginInput(BaseModel):
    login: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=4096)
    org: str = Field(default="main", min_length=1, max_length=80)


class BootstrapInput(BaseModel):
    setup_token: str = Field(min_length=1, max_length=4096)
    login: str = Field(default="admin", min_length=1, max_length=320)
    name: str = Field(default="SREAgent Administrator", min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=4096)


def principal_json(principal: Principal) -> dict:
    return {
        "id": principal.user_id,
        "login": principal.login,
        "name": principal.name,
        "role": principal.role,
        "org": {"id": principal.org_id, "slug": principal.org_slug},
        "teams": principal.teams,
        "mfa_satisfied": principal.mfa_satisfied,
    }


@router.get("/auth/bootstrap")
async def bootstrap_status() -> dict:
    users = await postgres.fetchval("SELECT count(*) FROM users")
    return {
        "required": users == 0,
        "setup_token_required": users == 0,
        "default_login": settings.bootstrap_login,
    }


@router.post("/auth/bootstrap", status_code=201)
async def claim_first_owner(
    value: BootstrapInput, request: Request, response: Response
) -> dict:
    expected = settings.setup_token
    if not expected:
        raise HTTPException(
            503,
            "First-run setup is unavailable because no setup token is configured.",
        )
    if not hmac.compare_digest(value.setup_token, expected):
        await audit(None, "auth", "deny", action="auth.bootstrap")
        raise HTTPException(401, "The setup token is invalid.")

    async with postgres.acquire() as connection:
        async with connection.transaction():
            await connection.execute(
                "SELECT pg_advisory_xact_lock(hashtext('sreagent.bootstrap_admin'))"
            )
            if await connection.fetchval("SELECT EXISTS(SELECT 1 FROM users)"):
                raise HTTPException(409, "Initial setup has already been completed.")
            org_id = await connection.fetchval(
                "SELECT id FROM orgs WHERE slug='main'"
            )
            if org_id is None:
                raise HTTPException(503, "The main organisation is not initialized.")
            user_id = await connection.fetchval(
                """INSERT INTO users (login, email, name, password_hash, password_set_at)
                   VALUES ($1, CASE WHEN position('@' in $1::text)>0
                                   THEN $1::citext ELSE NULL END,
                           $2, $3, now())
                   RETURNING id""",
                value.login,
                value.name,
                hash_password(value.password),
            )
            await connection.execute(
                "INSERT INTO org_members (org_id,user_id,role) VALUES ($1,$2,'owner')",
                org_id,
                user_id,
            )

    await issue_session(
        response, str(user_id), str(org_id), request, mfa_satisfied=True
    )
    principal = await load_principal(str(user_id), str(org_id))
    await audit(principal, "auth", "allow", action="auth.bootstrap")
    return principal_json(principal)


@router.post("/auth/login")
async def login(value: LoginInput, request: Request, response: Response) -> dict:
    row = await postgres.fetchrow(
        """SELECT u.id, u.password_hash, u.disabled, o.id AS org_id
           FROM users u
           JOIN org_members om ON om.user_id=u.id
           JOIN orgs o ON o.id=om.org_id
           WHERE lower(u.login)=lower($1) AND o.slug=$2""",
        value.login,
        value.org,
    )
    stored = row["password_hash"] if row and not row["disabled"] else None
    if not verify_password(stored, value.password):
        await audit(None, "auth", "deny", action="auth.login.password")
        raise HTTPException(401, "The login or password is incorrect.")
    await issue_session(
        response, str(row["id"]), str(row["org_id"]), request, mfa_satisfied=True
    )
    principal = await load_principal(str(row["id"]), str(row["org_id"]))
    await audit(principal, "auth", "allow", action="auth.login.password")
    return principal_json(principal)


@router.get("/auth/me")
async def me(principal: Principal = Depends(current_principal)) -> dict:
    return principal_json(principal)


@router.post("/auth/logout")
async def logout(
    request: Request,
    response: Response,
    principal: Principal = Depends(current_principal),
) -> dict:
    if raw := request.cookies.get(SESSION_COOKIE):
        await postgres.execute(
            "DELETE FROM sessions WHERE token_hash=$1",
            hashlib.sha256(raw.encode()).digest(),
        )
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    await audit(principal, "auth", "allow", action="auth.logout")
    return {"ok": True}


async def bootstrap_admin() -> None:
    """Create exactly one first-run administrator.

    An explicitly configured password supports non-interactive automation.
    Otherwise the browser's token-protected first-run wizard claims the owner.
    """
    if not settings.bootstrap_password:
        if not await postgres.fetchval("SELECT EXISTS(SELECT 1 FROM users)"):
            log.warning(
                "No administrator exists. Complete the token-protected setup "
                "wizard at %s.", settings.base_url
            )
        return
    password = settings.bootstrap_password
    async with postgres.acquire() as connection:
        async with connection.transaction():
            # Uvicorn runs multiple workers; only one may perform first-start
            # bootstrap or the unique login constraint becomes a race.
            await connection.execute(
                "SELECT pg_advisory_xact_lock(hashtext('sreagent.bootstrap_admin'))"
            )
            exists = await connection.fetchval("SELECT EXISTS(SELECT 1 FROM users)")
            if exists:
                return
            org_id = await connection.fetchval("SELECT id FROM orgs WHERE slug='main'")
            if org_id is None:
                raise RuntimeError(
                    "The main organisation was not created by database migrations."
                )
            user_id = await connection.fetchval(
                """INSERT INTO users (login, email, name, password_hash)
                   VALUES ($1, CASE WHEN position('@' in $1::text)>0
                                   THEN $1::citext ELSE NULL END,
                           'SREAgent Administrator', $2)
                   RETURNING id""",
                settings.bootstrap_login,
                hash_password(password),
            )
            await connection.execute(
                "INSERT INTO org_members (org_id,user_id,role) VALUES ($1,$2,'owner')",
                org_id,
                user_id,
            )
    log.info("Created bootstrap administrator %s.", settings.bootstrap_login)
