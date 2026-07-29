from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from ..auth.rbac import Principal, audit, hash_password, require, require_mfa
from ..db import postgres

router = APIRouter()
Role = Literal["viewer", "editor", "admin", "owner"]
_LOGIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+-]{1,319}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class UserCreate(BaseModel):
    login: str = Field(min_length=2, max_length=320)
    name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    password: str = Field(min_length=12, max_length=4096)
    role: Role = "viewer"

    @field_validator("login")
    @classmethod
    def login_is_safe(cls, value: str) -> str:
        clean = value.strip()
        if not _LOGIN.fullmatch(clean):
            raise ValueError(
                "Login may contain letters, numbers, dot, underscore, @, +, and -."
            )
        return clean

    @field_validator("name")
    @classmethod
    def name_is_clean(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Display name must not be blank.")
        return clean

    @field_validator("email")
    @classmethod
    def email_is_clean(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        clean = value.strip()
        if not _EMAIL.fullmatch(clean):
            raise ValueError("Enter a valid email address.")
        return clean


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    role: Role | None = None
    disabled: bool | None = None

    @field_validator("name")
    @classmethod
    def name_is_clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if not clean:
            raise ValueError("Display name must not be blank.")
        return clean

    @field_validator("email")
    @classmethod
    def email_is_clean(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        clean = value.strip()
        if not _EMAIL.fullmatch(clean):
            raise ValueError("Enter a valid email address.")
        return clean


class UserPublic(BaseModel):
    id: str
    login: str
    name: str
    email: str | None
    role: Role
    disabled: bool
    password_set: bool
    last_seen_at: datetime | None
    created_at: datetime
    is_self: bool


async def _user_admin(
    principal: Principal = Depends(require("admin:users", "admin")),
) -> Principal:
    return require_mfa(principal)


def _public(row, principal: Principal) -> dict:
    return {
        "id": str(row["id"]),
        "login": row["login"],
        "name": row["name"],
        "email": str(row["email"]) if row["email"] else None,
        "role": row["role"],
        "disabled": row["disabled"],
        "password_set": row["password_hash"] is not None,
        "last_seen_at": row["last_seen_at"],
        "created_at": row["created_at"],
        "is_self": str(row["id"]) == principal.user_id,
    }


@router.get("/admin/users", response_model=list[UserPublic])
async def list_users(principal: Principal = Depends(_user_admin)) -> list[dict]:
    rows = await postgres.fetch(
        """SELECT u.id,u.login,u.name,u.email,u.disabled,u.password_hash,
                  u.last_seen_at,u.created_at,om.role
           FROM users u
           JOIN org_members om ON om.user_id=u.id
           WHERE om.org_id=$1
           ORDER BY
             CASE om.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1
                          WHEN 'editor' THEN 2 ELSE 3 END,
             lower(u.name), lower(u.login)""",
        principal.org_id,
    )
    return [_public(row, principal) for row in rows]


@router.post(
    "/admin/users", response_model=UserPublic, status_code=status.HTTP_201_CREATED
)
async def create_user(
    value: UserCreate, principal: Principal = Depends(_user_admin)
) -> dict:
    if value.role == "owner" and principal.role != "owner":
        raise HTTPException(403, "Only an owner can create another owner.")
    try:
        async with postgres.acquire() as connection:
            async with connection.transaction():
                user_id = await connection.fetchval(
                    """INSERT INTO users (
                           login,email,name,password_hash,password_set_at
                       ) VALUES ($1,$2,$3,$4,now()) RETURNING id""",
                    value.login,
                    value.email,
                    value.name,
                    hash_password(value.password),
                )
                await connection.execute(
                    "INSERT INTO org_members (org_id,user_id,role) VALUES ($1,$2,$3)",
                    principal.org_id,
                    user_id,
                    value.role,
                )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(409, "That login or email is already in use.") from exc
    row = await postgres.fetchrow(
        """SELECT u.id,u.login,u.name,u.email,u.disabled,u.password_hash,
                  u.last_seen_at,u.created_at,om.role
           FROM users u JOIN org_members om ON om.user_id=u.id
           WHERE u.id=$1 AND om.org_id=$2""",
        user_id,
        principal.org_id,
    )
    await audit(
        principal,
        f"admin:users:{user_id}",
        "allow",
        action="user.create",
        detail={"login": value.login, "role": value.role},
    )
    return _public(row, principal)


@router.patch("/admin/users/{user_id}", response_model=UserPublic)
async def update_user(
    user_id: str,
    value: UserUpdate,
    principal: Principal = Depends(_user_admin),
) -> dict:
    try:
        async with postgres.acquire() as connection:
            async with connection.transaction():
                target = await connection.fetchrow(
                    """SELECT u.id,u.login,u.name,u.email,u.disabled,
                              u.password_hash,u.last_seen_at,u.created_at,om.role
                       FROM users u
                       JOIN org_members om ON om.user_id=u.id
                       WHERE u.id=$1 AND om.org_id=$2
                       FOR UPDATE OF u,om""",
                    user_id,
                    principal.org_id,
                )
                if target is None:
                    raise HTTPException(404, "User not found.")
                if user_id == principal.user_id and (
                    value.disabled is True
                    or (
                        value.role is not None
                        and value.role != target["role"]
                    )
                ):
                    raise HTTPException(
                        409, "You cannot disable or change your own role."
                    )
                if (
                    target["role"] == "owner" or value.role == "owner"
                ) and principal.role != "owner":
                    raise HTTPException(
                        403, "Only an owner can change owner accounts."
                    )
                removing_owner = target["role"] == "owner" and (
                    value.disabled is True
                    or (
                        value.role is not None
                        and value.role != "owner"
                    )
                )
                next_name = (
                    value.name if value.name is not None else target["name"]
                )
                next_email = (
                    value.email
                    if "email" in value.model_fields_set
                    else target["email"]
                )
                next_disabled = (
                    value.disabled
                    if value.disabled is not None
                    else target["disabled"]
                )
                next_role = value.role or target["role"]
                if removing_owner:
                    await connection.execute(
                        "SELECT pg_advisory_xact_lock(hashtext($1))",
                        f"sreagent.active_owner:{principal.org_id}",
                    )
                    owner_count = await connection.fetchval(
                        """SELECT count(*) FROM org_members om
                           JOIN users u ON u.id=om.user_id
                           WHERE om.org_id=$1 AND om.role='owner'
                             AND NOT u.disabled""",
                        principal.org_id,
                    )
                    if owner_count <= 1:
                        raise HTTPException(
                            409, "The organisation must keep one active owner."
                        )
                await connection.execute(
                    """UPDATE users SET name=$2,email=$3,disabled=$4
                       WHERE id=$1""",
                    user_id,
                    next_name,
                    next_email,
                    next_disabled,
                )
                await connection.execute(
                    """UPDATE org_members SET role=$3
                       WHERE org_id=$1 AND user_id=$2""",
                    principal.org_id,
                    user_id,
                    next_role,
                )
                if next_disabled:
                    await connection.execute(
                        "DELETE FROM sessions WHERE org_id=$1 AND user_id=$2",
                        principal.org_id,
                        user_id,
                    )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(409, "That email is already in use.") from exc
    row = await postgres.fetchrow(
        """SELECT u.id,u.login,u.name,u.email,u.disabled,u.password_hash,
                  u.last_seen_at,u.created_at,om.role
           FROM users u JOIN org_members om ON om.user_id=u.id
           WHERE u.id=$1 AND om.org_id=$2""",
        user_id,
        principal.org_id,
    )
    await audit(
        principal,
        f"admin:users:{user_id}",
        "allow",
        action="user.update",
        detail={"role": next_role, "disabled": next_disabled},
    )
    return _public(row, principal)
