"""Pydantic schemas for OpenProject context and Task 1B feedback analysis."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator

ProposalAction = Literal["create", "update", "ignore"]
ProposalPriority = Literal["low", "normal", "high", "immediate"]
FeedbackIssueCode = Literal[
    "UNKNOWN_COMMENT_ID",
    "UNKNOWN_WORK_PACKAGE_ID",
    "UNCOVERED_COMMENT",
    "TARGET_ALREADY_CLOSED",
    "EFFORT_EXCEEDS_BUDGET",
]


class WorkPackageSummary(BaseModel):
    """Normalized representation of an OpenProject work package."""

    id: int
    ref_id: str | None = None
    title: str
    status: str
    is_closed: bool = False
    work_package_type: str = "Task"
    estimated_hours: float = Field(default=0.0, ge=0.0)
    start_date: date | None = None
    due_date: date | None = None
    depends_on_ids: list[int] = Field(default_factory=list)
    description: str = ""


class CommentSummary(BaseModel):
    """Normalized representation of a work package comment."""

    id: int
    work_package_id: int
    work_package_title: str = ""
    author: str = ""
    body: str
    created_at: str | None = None


class ProjectContext(BaseModel):
    """Complete read-only project snapshot loaded from OpenProject."""

    project_id: int | str
    project_name: str = ""
    work_packages: list[WorkPackageSummary] = Field(default_factory=list)
    comments: list[CommentSummary] = Field(default_factory=list)


class ChangeProposal(BaseModel):
    """Structured change proposal derived from a supervisor comment."""

    action: ProposalAction
    target_work_package_id: int | None = None
    target_work_package_title: str = Field(min_length=1)
    source_comment_id: int
    source_comment_excerpt: str = Field(min_length=1)
    change_description: str = Field(min_length=1)
    priority: ProposalPriority = "normal"
    estimated_effort_hours: float = Field(ge=0.0)

    @model_validator(mode="after")
    def _validate_action_consistency(self) -> ChangeProposal:
        if self.action == "update":
            if self.target_work_package_id is None:
                raise ValueError("action='update' requires a non-null target_work_package_id.")
            if self.estimated_effort_hours <= 0.0:
                raise ValueError("action='update' requires estimated_effort_hours > 0.0.")
        elif self.action == "create":
            if self.target_work_package_id is not None:
                raise ValueError("action='create' requires target_work_package_id to be None.")
            if self.estimated_effort_hours <= 0.0:
                raise ValueError("action='create' requires estimated_effort_hours > 0.0.")
        elif self.action == "ignore" and self.estimated_effort_hours != 0.0:
            raise ValueError("action='ignore' requires estimated_effort_hours == 0.0.")
        return self


class FeedbackAnalysisResult(BaseModel):
    """Structured LLM output for Task 1B feedback analysis."""

    summary: str = Field(min_length=1)
    proposals: list[ChangeProposal] = Field(default_factory=list)

    @property
    def total_proposed_effort_hours(self) -> float:
        """Sum of estimated effort hours for actionable proposals."""
        return round(
            sum(
                proposal.estimated_effort_hours
                for proposal in self.proposals
                if proposal.action in {"create", "update"}
            ),
            2,
        )


class FeedbackValidationIssue(BaseModel):
    """Single deterministic validation finding for a feedback analysis."""

    code: FeedbackIssueCode
    severity: Literal["error", "warning"]
    message: str
    proposal_index: int | None = None
    comment_id: int | None = None
    work_package_id: int | None = None


class FeedbackValidationReport(BaseModel):
    """Aggregated deterministic validation report for Task 1B."""

    is_valid: bool
    issues: list[FeedbackValidationIssue] = Field(default_factory=list)
    total_proposed_effort_hours: float = 0.0
    current_open_effort_hours: float = 0.0
    remaining_budget_hours: float = 240.0
