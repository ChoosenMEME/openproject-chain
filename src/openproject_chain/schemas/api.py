"""Pydantic API contract schemas between workshop server and participant clients."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

TaskId = Literal["1A", "1B", "2A", "2B", "2C"]


def validate_openproject_base_url(value: str) -> str:
    """Accept only a server-provided HTTP(S) origin or base path without secrets."""
    cleaned = value.strip().rstrip("/")
    parts = urlsplit(cleaned)
    try:
        valid_port = parts.port is None or 1 <= parts.port <= 65535
    except ValueError:
        valid_port = False
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or not valid_port
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or any(ch.isspace() for ch in cleaned)
    ):
        raise ValueError("OPENPROJECT_BASE_URL must be a valid HTTP(S) URL without credentials.")
    return cleaned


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


def _validate_display_name(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) < 2 or len(cleaned) > 40:
        raise ValueError("display_name must be between 2 and 40 characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("display_name must not contain control characters.")
    return cleaned


class ClientLoginRequest(BaseModel):
    """Create a local workshop identity on first launch."""

    model_config = ConfigDict(extra="forbid")

    display_name: str

    @field_validator("display_name")
    @classmethod
    def _clean_display_name(cls, value: str) -> str:
        return _validate_display_name(value)


class ClientRecoveryRequest(BaseModel):
    """One-time code issued by the instructor for restoring an existing profile."""

    recovery_code: str = Field(min_length=20, max_length=200)


class CourseProject(BaseModel):
    """Project approved by the course server for client discovery and selection."""

    project_id: int = Field(ge=1)
    project_identifier: str
    project_name: str
    available: bool = True


class WorkPackagePermissions(BaseModel):
    """Observed permissions, never a server-side authorization credential."""

    read: bool = False
    create: bool = False
    edit: bool = False
    delete: bool | None = None


class CourseProjectAccess(BaseModel):
    """Read-only discovery result from the participant's OpenProject client."""

    project_id: int = Field(ge=1)
    project_identifier: str
    project_name: str
    permissions: WorkPackagePermissions
    eligible: bool = False


class InstructorParticipantCreateRequest(BaseModel):
    """Payload for POST /api/v1/instructor/participants."""

    display_name: str
    project_id: int = Field(ge=1)
    project_identifier: str | None = None
    project_name: str | None = None

    @field_validator("display_name")
    @classmethod
    def _clean_display_name(cls, value: str) -> str:
        return _validate_display_name(value)


class OpenProjectIdentityUpdate(BaseModel):
    """Verified OpenProject identity reported by the authenticated client backend."""

    model_config = ConfigDict(extra="forbid")

    user_id: int | None = Field(default=None, ge=1)
    login: str | None = None
    projects: list[CourseProjectAccess] = Field(default_factory=list)
    selected_project_id: int | None = Field(default=None, ge=1)

    @field_validator("login")
    @classmethod
    def _clean_login(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class InstructorParticipantUpdateRequest(BaseModel):
    """Payload for PATCH /api/v1/instructor/participants/{participant_id}."""

    display_name: str | None = None
    project_id: int | None = Field(default=None, ge=1)
    project_identifier: str | None = None
    project_name: str | None = None

    @field_validator("display_name")
    @classmethod
    def _clean_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_display_name(value)


class OpenProjectBootstrapConfig(BaseModel):
    """OpenProject 18 connection and assigned project metadata (strictly no API key)."""

    base_url: str
    mcp_path: str = "/mcp"
    mcp_url: str
    mcp_transport: Literal["streamable_http", "sse"] = "streamable_http"
    project_id: int
    project_identifier: str
    project_name: str
    course_projects: list[CourseProject] = Field(default_factory=list)

    @field_validator("base_url")
    @classmethod
    def _valid_base_url(cls, value: str) -> str:
        return validate_openproject_base_url(value)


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
    """Response for client login including bearer session_token (no OpenProject API key)."""

    session_token: str


class ClientRunReportRequest(BaseModel):
    """Payload for POST /api/v1/client/runs."""

    task_id: TaskId
    run_id: str | None = Field(default=None, min_length=8, max_length=100)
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


class InstructorSeedRequest(BaseModel):
    """Payload for POST /api/v1/instructor/seed."""

    action: Literal["stage_1", "stage_2", "reset"]
    participant_ids: list[int] | None = None


ResetRequestStatus = Literal["requested", "resetting", "completed", "rejected", "failed"]


class ProjectResetRequestCreate(BaseModel):
    """Payload for POST /api/v1/client/project-reset."""

    reason: str = Field(default="", max_length=200)


class ProjectResetRequestRecord(BaseModel):
    """Persisted OpenProject project reset request."""

    id: int
    participant_id: int
    display_name: str = ""
    project_id: int
    project_name: str = ""
    reason: str = ""
    status: ResetRequestStatus
    error_message: str | None = None
    created_at: str
    updated_at: str
    resolved_at: str | None = None


class SSEEventPayload(BaseModel):
    """Structured SSE event pushed to connected clients."""

    event: Literal[
        "task_unlocked",
        "task_locked",
        "announcement",
        "poll_opened",
        "poll_closed",
        "poll_results_updated",
        "progress_updated",
        "project_reset_requested",
        "project_reset_updated",
        "project_reset_completed",
    ]
    task_id: TaskId | None = None
    message: str | None = None
    unlocked_tasks: list[TaskId] = Field(default_factory=list)
    poll_id: int | None = None
    answered_count: int | None = None
    participant_count: int | None = None
    participant_id: int | None = None
    project_id: int | None = None
    reset_request_id: int | None = None
    reset_status: ResetRequestStatus | None = None
    timestamp: datetime


class ParticipantMatrixEntry(BaseModel):
    """Single participant row in the instructor live progress matrix."""

    participant_id: int
    display_name: str
    openproject_login: str | None = None
    project_id: int
    project_identifier: str
    project_name: str = ""
    access_projects: list[CourseProjectAccess] = Field(default_factory=list)
    has_active_session: bool = False
    task_statuses: dict[TaskId, RunStatus]
    selected_method: str | None = None
    total_effort_days: float | None = None
    buffer_days: float | None = None


class InstructorDashboardResponse(BaseModel):
    """Aggregated payload for GET /api/v1/instructor/dashboard."""

    unlocked_tasks: list[TaskId]
    participants: list[ParticipantMatrixEntry]
