"""Pydantic schemas for project planning and deterministic CPM validation."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

WorkPackageAction = Literal["keep", "update", "create", "cancel"]
WorkPackageType = Literal["Task", "Milestone"]
PlanPhase = Literal[
    "foundation",
    "literature",
    "methodology",
    "data_collection_analysis",
    "discussion",
    "writing_submission",
    "other",
]
REQUIRED_PHASES: frozenset[str] = frozenset(
    {
        "methodology",
        "data_collection_analysis",
        "discussion",
        "writing_submission",
    }
)
INTERVIEW_WP_REFS: tuple[str, ...] = ("WP-05", "WP-06", "WP-07")

PlanValidationRuleCode = Literal[
    "CLOSED_WP_MODIFIED",
    "INVALID_DEPENDENCY_REF",
    "INVALID_OPENPROJECT_ID",
    "KEEP_WP_MODIFIED",
    "CYCLIC_DEPENDENCY",
    "CRITICAL_PATH_EXCEEDED",
    "TOTAL_EFFORT_EXCEEDED",
    "MISSING_OR_LATE_MILESTONE",
    "MISSING_REQUIRED_PHASE",
    "ORPHANED_INTERVIEW_WP",
]


class PlannedWorkPackage(BaseModel):
    """Single work package entry within a generated or revised project plan."""

    ref_id: str = Field(min_length=1)
    openproject_id: int | None = None
    title: str = Field(min_length=1)
    description: str = ""
    work_package_type: WorkPackageType = "Task"
    action: WorkPackageAction
    effort_days: float = Field(ge=0.0)
    depends_on: list[str] = Field(default_factory=list)
    phase: PlanPhase = "other"

    @field_validator("ref_id")
    @classmethod
    def _strip_ref_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("ref_id must not be empty or whitespace.")
        return cleaned


class AlternativeMethodChoice(BaseModel):
    """Selected alternative research methodology replacing interviews."""

    method_name: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    data_source: str = Field(min_length=1)
    feasibility_notes: str = ""
    risks: list[str] = Field(default_factory=list)


class AdjustedResearchQuestion(BaseModel):
    research_question: str = Field(min_length=1)


class ProjectPlan(BaseModel):
    """Complete replanned thesis project plan produced in Task 2A/2B/2C."""

    selected_method: AlternativeMethodChoice
    adjusted_research_question: str = Field(min_length=1)
    rationale: str = ""
    work_packages: list[PlannedWorkPackage]


class ScheduledWorkPackage(BaseModel):
    """Calculated CPM forward-pass timing for an active work package."""

    ref_id: str
    earliest_start_day: float
    earliest_finish_day: float
    start_date: date
    due_date: date
    effort_days: float


class ValidationIssue(BaseModel):
    """Single deterministic validation error or warning for a ProjectPlan."""

    code: PlanValidationRuleCode
    severity: Literal["error", "warning"] = "error"
    message: str
    affected_refs: list[str] = Field(default_factory=list)


class PlanValidationReport(BaseModel):
    """Deterministic validation report including CPM metrics and schedule."""

    is_valid: bool
    issues: list[ValidationIssue] = Field(default_factory=list)
    critical_path_days: float
    total_effort_days: float
    buffer_days: float
    deadline_date: date
    calculated_schedule: dict[str, ScheduledWorkPackage] = Field(default_factory=dict)
