from __future__ import annotations

from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

from ..security.outbound import validate_uid

HealthStatus = Literal[
    "unknown", "healthy", "degraded", "unhealthy", "offline", "disabled"
]
ReportedHealth = Literal["healthy", "degraded", "unhealthy"]


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    clean = value.strip()
    return clean or None


class AgentSpecInput(BaseModel):
    uid: str
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(min_length=1, max_length=80)
    version: str | None = Field(default=None, max_length=120)
    endpoint: str | None = Field(default=None, max_length=512)
    capabilities: list[str] = Field(default_factory=list, max_length=32)
    metadata: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True

    @field_validator("uid")
    @classmethod
    def uid_is_safe(cls, value: str) -> str:
        return validate_uid(value)

    @field_validator("name", "kind")
    @classmethod
    def required_text_is_clean(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Agent name and kind must not be blank.")
        return clean

    @field_validator("version", "endpoint")
    @classmethod
    def optional_text_is_clean(cls, value: str | None) -> str | None:
        return _clean_text(value)

    @field_validator("endpoint")
    @classmethod
    def endpoint_is_http(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise ValueError(
                "Agent endpoints must be credential-free http or https URLs "
                "without fragments."
            )
        return value

    @field_validator("capabilities")
    @classmethod
    def capabilities_are_bounded(cls, value: list[str]) -> list[str]:
        clean = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        if any(len(item) > 80 for item in clean):
            raise ValueError("Agent capabilities must be 80 characters or fewer.")
        return clean

    @field_validator("metadata")
    @classmethod
    def metadata_is_bounded(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 50:
            raise ValueError("Agent metadata accepts at most 50 entries.")
        clean = {str(key).strip(): str(item).strip() for key, item in value.items()}
        if any(not key or len(key) > 80 or len(item) > 500 for key, item in clean.items()):
            raise ValueError("Agent metadata keys or values exceed the allowed length.")
        return clean


class ServerInput(BaseModel):
    uid: str
    name: str = Field(min_length=1, max_length=120)
    hostname: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=255)
    environment: str = Field(default="production", min_length=1, max_length=80)
    site: str = Field(default="default", min_length=1, max_length=80)
    description: str = Field(default="", max_length=1000)
    os_name: str | None = Field(default=None, max_length=120)
    os_version: str | None = Field(default=None, max_length=120)
    architecture: str | None = Field(default=None, max_length=80)
    cpu_cores: int | None = Field(default=None, ge=1, le=4096)
    memory_bytes: int | None = Field(default=None, ge=1, le=2**63 - 1)
    labels: dict[str, str] = Field(default_factory=dict)
    agents: list[AgentSpecInput] = Field(default_factory=list, max_length=64)

    @field_validator("uid")
    @classmethod
    def uid_is_safe(cls, value: str) -> str:
        return validate_uid(value)

    @field_validator("name", "environment", "site")
    @classmethod
    def required_text_is_clean(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Server name, environment, and site must not be blank.")
        return clean

    @field_validator(
        "hostname", "address", "os_name", "os_version", "architecture"
    )
    @classmethod
    def optional_text_is_clean(cls, value: str | None) -> str | None:
        return _clean_text(value)

    @field_validator("description")
    @classmethod
    def description_is_clean(cls, value: str) -> str:
        return value.strip()

    @field_validator("labels")
    @classmethod
    def labels_are_bounded(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 50:
            raise ValueError("Server labels accept at most 50 entries.")
        clean = {str(key).strip(): str(item).strip() for key, item in value.items()}
        if any(not key or len(key) > 80 or len(item) > 500 for key, item in clean.items()):
            raise ValueError("Server label keys or values exceed the allowed length.")
        return clean

    @model_validator(mode="after")
    def agent_uids_are_unique(self):
        uids = [agent.uid for agent in self.agents]
        if len(uids) != len(set(uids)):
            raise ValueError("Agent UIDs must be unique within a server.")
        return self


class AgentHeartbeat(BaseModel):
    uid: str
    name: str | None = Field(default=None, max_length=120)
    kind: str | None = Field(default=None, max_length=80)
    version: str | None = Field(default=None, max_length=120)
    endpoint: str | None = Field(default=None, max_length=512)
    capabilities: list[str] = Field(default_factory=list, max_length=32)
    metadata: dict[str, str] = Field(default_factory=dict)
    status: ReportedHealth
    message: str | None = Field(default=None, max_length=1000)

    @field_validator("uid")
    @classmethod
    def uid_is_safe(cls, value: str) -> str:
        return validate_uid(value)

    @field_validator("name", "kind", "version", "endpoint", "message")
    @classmethod
    def optional_text_is_clean(cls, value: str | None) -> str | None:
        return _clean_text(value)

    @field_validator("endpoint")
    @classmethod
    def endpoint_is_http(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise ValueError(
                "Agent endpoints must be credential-free http or https URLs "
                "without fragments."
            )
        return value

    @field_validator("capabilities")
    @classmethod
    def capabilities_are_bounded(cls, value: list[str]) -> list[str]:
        clean = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        if any(len(item) > 80 for item in clean):
            raise ValueError("Agent capabilities must be 80 characters or fewer.")
        return clean

    @field_validator("metadata")
    @classmethod
    def metadata_is_bounded(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 50:
            raise ValueError("Agent metadata accepts at most 50 entries.")
        clean = {str(key).strip(): str(item).strip() for key, item in value.items()}
        if any(not key or len(key) > 80 or len(item) > 500 for key, item in clean.items()):
            raise ValueError("Agent metadata keys or values exceed the allowed length.")
        return clean


class FleetHeartbeat(BaseModel):
    status: ReportedHealth = "healthy"
    message: str | None = Field(default=None, max_length=1000)
    hostname: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=255)
    os_name: str | None = Field(default=None, max_length=120)
    os_version: str | None = Field(default=None, max_length=120)
    architecture: str | None = Field(default=None, max_length=80)
    cpu_cores: int | None = Field(default=None, ge=1, le=4096)
    memory_bytes: int | None = Field(default=None, ge=1, le=2**63 - 1)
    agents: list[AgentHeartbeat] = Field(default_factory=list, max_length=64)

    @field_validator(
        "message", "hostname", "address", "os_name", "os_version", "architecture"
    )
    @classmethod
    def optional_text_is_clean(cls, value: str | None) -> str | None:
        return _clean_text(value)

    @model_validator(mode="after")
    def agent_uids_are_unique(self):
        uids = [agent.uid for agent in self.agents]
        if len(uids) != len(set(uids)):
            raise ValueError("A heartbeat may report each agent only once.")
        return self


class AgentPublic(BaseModel):
    id: str
    uid: str
    name: str
    kind: str
    version: str | None = None
    endpoint: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    enabled: bool
    status: HealthStatus
    message: str | None = None
    last_seen_at: datetime | None = None


class ServerPublic(BaseModel):
    id: str
    uid: str
    name: str
    hostname: str | None = None
    address: str | None = None
    environment: str
    site: str
    description: str
    os_name: str | None = None
    os_version: str | None = None
    architecture: str | None = None
    cpu_cores: int | None = None
    memory_bytes: int | None = None
    labels: dict = Field(default_factory=dict)
    enabled: bool
    status: HealthStatus
    message: str | None = None
    last_heartbeat_at: datetime | None = None
    agents: list[AgentPublic] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ServerEnrollment(BaseModel):
    server: ServerPublic
    enrollment_token: str
    tenant_id: str = "main"


class FleetSummary(BaseModel):
    servers: int
    healthy_servers: int
    attention_servers: int
    offline_servers: int
    agents: int
    healthy_agents: int
    attention_agents: int
    health_percent: int


class FleetSnapshot(BaseModel):
    generated_at: datetime
    stale_after_seconds: int
    summary: FleetSummary
    servers: list[ServerPublic]


class FleetHistoryPoint(BaseModel):
    at: datetime
    status: HealthStatus
    message: str | None = None


class FleetHistorySeries(BaseModel):
    entity_type: Literal["server", "agent"]
    entity_id: str
    uid: str
    name: str
    server_id: str
    server_uid: str
    points: list[FleetHistoryPoint] = Field(default_factory=list)


class FleetHistory(BaseModel):
    generated_at: datetime
    from_time: datetime
    to_time: datetime
    resolution_seconds: int
    retention_days: int
    series: list[FleetHistorySeries] = Field(default_factory=list)
