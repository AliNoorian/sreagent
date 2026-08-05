from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/ -]{0,127}$")


class InvestigationContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    view: str = Field(default="command", min_length=1, max_length=64)
    service: str | None = Field(default=None, max_length=128)
    server_uid: str | None = Field(default=None, max_length=128)
    alert_fingerprint: str | None = Field(default=None, max_length=256)

    @field_validator("service", "server_uid")
    @classmethod
    def safe_identifier(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if not _IDENTIFIER.fullmatch(clean):
            raise ValueError("Context identifiers contain unsupported characters.")
        return clean


class InvestigationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=4000)
    context: InvestigationContext = Field(default_factory=InvestigationContext)

    @field_validator("question")
    @classmethod
    def useful_question(cls, value: str) -> str:
        clean = value.strip()
        if len(clean) < 3:
            raise ValueError("Enter a question with at least three characters.")
        return clean


class CopilotStatus(BaseModel):
    configured: bool
    provider: str | None = None
    model: str | None = None
    reason: str | None = None


class InternalToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    name: Literal[
        "get_fleet_status",
        "get_connection_health",
        "get_active_alerts",
        "get_runtime_health",
        "get_slo_status",
        "compare_window",
        "search_logs",
        "search_runbooks",
    ]
    arguments: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def bounded_arguments(self):
        if len(json.dumps(self.arguments, default=str)) > 16_384:
            raise ValueError("Tool arguments exceed 16 KiB.")
        return self


class InternalRunCompletion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    status: Literal["completed", "failed", "cancelled"]
    answer: str = Field(default="", max_length=100_000)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    prompt_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    stopped_because: str | None = Field(default=None, max_length=500)
    error: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def bounded_tool_calls(self):
        if len(json.dumps(self.tool_calls, default=str)) > 512_000:
            raise ValueError("Persisted tool-call metadata exceeds 512 KiB.")
        return self


class InvestigationPublic(BaseModel):
    id: UUID
    status: Literal["running", "completed", "failed", "cancelled"]
    question: str
    answer: str | None = None
    context: dict[str, Any]
    tool_calls: list[dict[str, Any]]
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
    stopped_because: str | None = None
    error: str | None = None
    model: str
    provider: str
    created_at: datetime
    completed_at: datetime | None = None
