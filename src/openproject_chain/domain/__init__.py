"""Deterministic domain logic and validators."""

from openproject_chain.domain.calendar_utils import (
    add_workdays,
    compute_deadline_date,
    days_to_hours,
    hours_to_days,
    hours_to_iso8601,
    is_workday,
    iso8601_to_hours,
    next_workday,
    workdays_between,
)
from openproject_chain.domain.feedback_validator import (
    DomainFeedbackValidator,
    validate_feedback_result,
)
from openproject_chain.domain.plan_validator import PlanValidator, validate_project_plan
from openproject_chain.domain.side_effect_guard import (
    AppliedMutationRecord,
    SideEffectBlockedError,
    SideEffectGuard,
    append_marker_to_description,
    assert_project_scope,
    assert_write_allowed,
    build_idempotency_key,
    build_idempotency_marker,
    compute_plan_hash,
    extract_marker,
    short_plan_hash,
)

__all__ = [
    "AppliedMutationRecord",
    "DomainFeedbackValidator",
    "PlanValidator",
    "SideEffectBlockedError",
    "SideEffectGuard",
    "add_workdays",
    "append_marker_to_description",
    "assert_project_scope",
    "assert_write_allowed",
    "build_idempotency_key",
    "build_idempotency_marker",
    "compute_deadline_date",
    "compute_plan_hash",
    "days_to_hours",
    "extract_marker",
    "hours_to_days",
    "hours_to_iso8601",
    "is_workday",
    "iso8601_to_hours",
    "next_workday",
    "short_plan_hash",
    "validate_feedback_result",
    "validate_project_plan",
    "workdays_between",
]
