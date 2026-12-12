"""Unit tests for Task 1B deterministic feedback validator."""

from __future__ import annotations

import pytest

from openproject_chain.domain.feedback_validator import (
    DomainFeedbackValidator,
    validate_feedback_result,
)
from openproject_chain.schemas.feedback import (
    ChangeProposal,
    CommentSummary,
    FeedbackAnalysisResult,
    ProjectContext,
    WorkPackageSummary,
)


def _sample_context() -> ProjectContext:
    return ProjectContext(
        project_id=10,
        project_name="Bachelorarbeit KI",
        work_packages=[
            WorkPackageSummary(
                id=103,
                ref_id="WP-03",
                title="Exposé erstellen",
                status="Closed",
                is_closed=True,
                estimated_hours=40.0,
            ),
            WorkPackageSummary(
                id=104,
                ref_id="WP-04",
                title="Vertiefte Literaturanalyse",
                status="In progress",
                is_closed=False,
                estimated_hours=40.0,
            ),
            WorkPackageSummary(
                id=105,
                ref_id="WP-05",
                title="Entwicklung Interviewleitfaden",
                status="New",
                is_closed=False,
                estimated_hours=32.0,
            ),
            WorkPackageSummary(
                id=109,
                ref_id="WP-09",
                title="Endredaktion",
                status="New",
                is_closed=False,
                estimated_hours=24.0,
            ),
        ],
        comments=[
            CommentSummary(id=1, work_package_id=103, body="Forschungsfrage eingrenzen"),
            CommentSummary(id=2, work_package_id=104, body="EU AI Act (+1 AT)"),
            CommentSummary(id=3, work_package_id=105, body="DSGVO-Konzept anlegen"),
            CommentSummary(id=4, work_package_id=109, body="Layout-Template beibehalten"),
        ],
    )


def test_valid_feedback_analysis_no_issues() -> None:
    ctx = _sample_context()
    result = FeedbackAnalysisResult(
        summary="Alle 4 Betreuerkommentare beruecksichtigt.",
        proposals=[
            ChangeProposal(
                action="ignore",
                target_work_package_id=103,
                target_work_package_title="WP-03 Exposé",
                source_comment_id=1,
                source_comment_excerpt="Forschungsfrage eingrenzen",
                change_description="WP-03 ist bereits Closed; inhaltlich in WP-04 beachten.",
                estimated_effort_hours=0.0,
            ),
            ChangeProposal(
                action="update",
                target_work_package_id=104,
                target_work_package_title="WP-04 Literaturanalyse",
                source_comment_id=2,
                source_comment_excerpt="EU AI Act",
                change_description="EU AI Act ergaenzen.",
                estimated_effort_hours=8.0,
            ),
            ChangeProposal(
                action="create",
                target_work_package_id=None,
                target_work_package_title="DSGVO-Einwilligungskonzept",
                source_comment_id=3,
                source_comment_excerpt="DSGVO-Konzept",
                change_description="Eigenes Arbeitspaket anlegen.",
                priority="high",
                estimated_effort_hours=8.0,
            ),
            ChangeProposal(
                action="ignore",
                target_work_package_id=109,
                target_work_package_title="WP-09 Endredaktion",
                source_comment_id=4,
                source_comment_excerpt="Alles gut",
                change_description="Keine Aenderung noetig.",
                estimated_effort_hours=0.0,
            ),
        ],
    )

    report = validate_feedback_result(result, ctx, remaining_budget_hours=240.0)
    assert report.is_valid is True
    assert report.issues == []
    assert report.current_open_effort_hours == 96.0
    assert report.total_proposed_effort_hours == 16.0


def test_feedback_validator_errors_and_warnings() -> None:
    ctx = _sample_context()
    result = FeedbackAnalysisResult(
        summary="Teilweise fehlerhaft.",
        proposals=[
            ChangeProposal(
                action="update",
                target_work_package_id=103,  # closed! -> TARGET_ALREADY_CLOSED warning
                target_work_package_title="WP-03 Exposé",
                source_comment_id=1,
                source_comment_excerpt="Forschungsfrage",
                change_description="Exposé nachtraeglich aendern",
                estimated_effort_hours=4.0,
            ),
            ChangeProposal(
                action="update",
                target_work_package_id=9999,  # unknown -> UNKNOWN_WORK_PACKAGE_ID error
                target_work_package_title="Unbekanntes WP",
                source_comment_id=8888,  # unknown -> UNKNOWN_COMMENT_ID error
                source_comment_excerpt="Unbekannt",
                change_description="Ungueltige IDs",
                estimated_effort_hours=150.0,  # exceeds budget warning
            ),
        ],
    )

    report = validate_feedback_result(result, ctx, remaining_budget_hours=240.0)
    assert report.is_valid is False
    codes = [issue.code for issue in report.issues]
    assert "UNKNOWN_COMMENT_ID" in codes
    assert "UNKNOWN_WORK_PACKAGE_ID" in codes
    assert "TARGET_ALREADY_CLOSED" in codes
    assert "UNCOVERED_COMMENT" in codes
    assert "EFFORT_EXCEEDS_BUDGET" in codes


def test_feedback_validator_invalid_budget_raises() -> None:
    with pytest.raises(ValueError):
        DomainFeedbackValidator(remaining_budget_hours=0.0)
