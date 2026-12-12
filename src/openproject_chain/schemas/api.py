"""Pydantic API contract schemas between workshop server and participant clients."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

TaskId = Literal["1A", "1B", "2A", "2B", "2C"]
TASK_IDS: tuple[TaskId, ...] = ("1A", "1B", "2A", "2B", "2C")
RunStatus = Literal[
    "locked",
    "ready",
    "running",
    "validation_error",
    "waiting_hitl",
    "completed",
    "aborted",
]

_RECONNECT_CODE_RE = re.compile(r"^\d{6}$")


def _validate_display_name(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) < 2 or len(cleaned) > 40:
        raise ValueError("display_name must be between 2 and 40 characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("display_name must not contain control characters.")
    return cleaned


class ClientRegisterRequest(BaseModel):
    """Self-registration request payload."""

    display_name: str

    @field_validator("display_name")
    @classmethod
    def _clean_display_name(cls, value: str) -> str:
        return _validate_display_name(value)


class ClientReconnectRequest(BaseModel):
    """Reconnect request using display_name and a 6-digit one-time code."""

    display_name: str
    reconnect_code: str

    @field_validator("display_name")
    @classmethod
    def _clean_display_name(cls, value: str) -> str:
        return _validate_display_name(value)

    @field_validator("reconnect_code")
    @classmethod
    def _validate_code(cls, value: str) -> str:
        cleaned = value.strip()
        if not _RECONNECT_CODE_RE.match(cleaned):
            raise ValueError("reconnect_code must be a 6-digit numeric code.")
        return cleaned


class OpenProjectBootstrapConfig(BaseModel):
    """OpenProject 18 connection and assigned project parameters."""

    base_url: str
    mcp_path: str = "/mcp"
    mcp_url: str
    mcp_transport: Literal["streamable_http", "sse"] = "streamable_http"
    api_key: str
    project_id: int
    project_identifier: str
    project_name: str


class ScenarioBootstrapConfig(BaseModel):
    """Workshop scenario timing parameters distributed to clients."""

    current_date: date
    remaining_workdays: int = Field(ge=1)
    hours_per_workday: float = Field(gt=0.0)
    max_revisions: int = Field(ge=1)
    deadline_date: date


class ClientBootstrapResponse(BaseModel):
    """Response for GET /api/v1/client/bootstrap."""

    participant_id: int
    display_name: str
    openproject: OpenProjectBootstrapConfig
    scenario: ScenarioBootstrapConfig
    unlocked_tasks: list[TaskId] = Field(default_factory=list)


class ClientSessionResponse(ClientBootstrapResponse):
    """Response for register/reconnect including bearer session_token."""

    session_token: str


class ClientRunReportRequest(BaseModel):
    """Payload for POST /api/v1/client/runs."""

    task_id: TaskId
    status: RunStatus
    is_valid: bool | None = None
    selected_method: str | None = None
    total_effort_days: float | None = Field(default=None, ge=0.0)
    buffer_days: float | None = None
    duration_sec: float | None = Field(default=None, ge=0.0)
    revision_count: int | None = Field(default=None, ge=0)
    summary: str | None = None


class InstructorTaskToggleRequest(BaseModel):
    """Payload for PATCH /api/v1/instructor/tasks/{task_id}."""

    unlocked: bool


class InstructorSettingsPatchRequest(BaseModel):
    """Payload for PATCH /api/v1/instructor/settings."""

    registration_open: bool | None = None


class InstructorReconnectCodeResponse(BaseModel):
    """Response when generating a 6-digit reconnect code."""

    participant_id: int
    display_name: str
    reconnect_code: str
    expires_at: datetime


class InstructorSeedRequest(BaseModel):
    """Payload for POST /api/v1/instructor/seed."""

    action: Literal["stage_1", "stage_2", "reset"]
    participant_ids: list[int] | None = None


class SSEEventPayload(BaseModel):
    """Structured SSE event pushed to connected clients."""

    event: Literal["task_unlocked", "task_locked", "announcement"]
    task_id: TaskId | None = None
    message: str | None = None
    unlocked_tasks: list[TaskId] = Field(default_factory=list)
    timestamp: datetime


class ParticipantMatrixEntry(BaseModel):
    """Single participant row in the instructor live progress matrix."""

    participant_id: int
    display_name: str
    project_id: int
    project_identifier: str
    task_statuses: dict[TaskId, RunStatus]
    selected_method: str | None = None
    total_effort_days: float | None = None
    buffer_days: float | None = None


class InstructorDashboardResponse(BaseModel):
    """Aggregated payload for GET /api/v1/instructor/dashboard."""

    registration_open: bool
    unlocked_tasks: list[TaskId]
    participants: list[ParticipantMatrixEntry]
