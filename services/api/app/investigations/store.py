from __future__ import annotations

from typing import Any
from uuid import uuid4

from ..auth.rbac import Principal
from ..db import postgres
from .models import InternalRunCompletion

_PUBLIC_COLUMNS = """
id, status, question, answer, context, tool_calls, prompt_tokens,
output_tokens, latency_ms, stopped_because, error, model, provider,
created_at, completed_at
"""


async def start_run(
    principal: Principal,
    *,
    provider: str,
    model: str,
    question: str,
    context: dict[str, Any],
) -> str:
    run_id = str(uuid4())
    await postgres.execute(
        """INSERT INTO copilot_runs (
               id, org_id, user_id, user_email, model, provider, question,
               context, status
           ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'running')""",
        run_id,
        principal.org_id,
        None if principal.user_id == "anonymous" else principal.user_id,
        principal.login,
        model,
        provider,
        question,
        context,
    )
    return run_id


async def finish_run(value: InternalRunCompletion) -> bool:
    result = await postgres.execute(
        """UPDATE copilot_runs
           SET status=$2, answer=NULLIF($3,''), tool_calls=$4,
               prompt_tokens=$5, output_tokens=$6, latency_ms=$7,
               stopped_because=$8, error=$9, completed_at=now()
           WHERE id=$1 AND status='running'""",
        str(value.run_id),
        value.status,
        value.answer,
        value.tool_calls,
        value.prompt_tokens,
        value.output_tokens,
        value.latency_ms,
        value.stopped_because,
        value.error,
    )
    return result.endswith("1")


async def fail_running_run(run_id: str, error: str, status: str = "failed") -> bool:
    result = await postgres.execute(
        """UPDATE copilot_runs
           SET status=$2, error=$3, completed_at=now()
           WHERE id=$1 AND status='running'""",
        run_id,
        status,
        error[:2000],
    )
    return result.endswith("1")


async def get_internal_run(run_id: str):
    return await postgres.fetchrow(
        """SELECT r.id, r.org_id, r.status, o.slug AS org_slug,
                  o.tenant_label, o.tenant_value
           FROM copilot_runs r
           JOIN orgs o ON o.id=r.org_id
           WHERE r.id=$1""",
        run_id,
    )


async def get_public_run(org_id: str, run_id: str):
    row = await postgres.fetchrow(
        f"SELECT {_PUBLIC_COLUMNS} FROM copilot_runs WHERE org_id=$1 AND id=$2",
        org_id,
        run_id,
    )
    return dict(row) if row is not None else None


async def list_public_runs(org_id: str, limit: int = 20):
    rows = await postgres.fetch(
        f"""SELECT {_PUBLIC_COLUMNS} FROM copilot_runs
            WHERE org_id=$1 ORDER BY created_at DESC LIMIT $2""",
        org_id,
        limit,
    )
    return [dict(row) for row in rows]
