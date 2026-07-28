from __future__ import annotations

import hashlib
import logging
import secrets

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

    A generated password is logged once when no explicit secret was supplied.
    Subsequent starts never replace or print credentials.
    """
    password = settings.bootstrap_password or secrets.token_urlsafe(20)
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
    if settings.bootstrap_password:
        log.info("Created bootstrap administrator %s.", settings.bootstrap_login)
    else:
        log.warning(
            "Created bootstrap administrator %s with one-time password: %s",
            settings.bootstrap_login,
            password,
        )
