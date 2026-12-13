"""Unit tests for Pydantic schemas in feedback, planning, and api."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from openproject_chain.schemas import (
    AlternativeMethodChoice,
    ChangeProposal,
    ClientLoginRequest,
    ClientRunReportRequest,
    FeedbackAnalysisResult,
    InstructorDashboardResponse,
    InstructorParticipantCreateRequest,
    InstructorParticipantUpdateRequest,
    OpenProjectBootstrapConfig,
    ParticipantMatrixEntry,
    PlannedWorkPackage,
    ProjectPlan,
    ScenarioBootstrapConfig,
    SSEEventPayload,
)
from openproject_chain.schemas.api import validate_openproject_base_url


def test_openproject_url_rejects_non_http_or_credentials() -> None:
    assert (
        validate_openproject_base_url("https://op.example.com/path/")
        == "https://op.example.com/path"
    )
    for invalid in (
        "javascript:alert(1)",
        "ftp://op.example.com",
        "https://user:secret@op.example.com",
        "https://op.example.com/?key=secret",
        "https://op.example.com:invalid",
        "https://op.example.com:70000",
    ):
        with pytest.raises(ValueError):
            validate_openproject_base_url(invalid)


def test_change_proposal_valid_actions() -> None:
    update_p = ChangeProposal(
        action="update",
        target_work_package_id=104,
        target_work_package_title="WP-04 Vertiefte Literaturanalyse",
        source_comment_id=2,
        source_comment_excerpt="EU AI Act ergaenzen",
        change_description="EU AI Act als Rechtsrahmen aufnehmen.",
        priority="high",
        estimated_effort_hours=8.0,
    )
    create_p = ChangeProposal(
        action="create",
        target_work_package_id=None,
        target_work_package_title="Datenschutz- und Einwilligungskonzept (DSGVO)",
        source_comment_id=3,
        source_comment_excerpt="Datenschutzkonzept anlegen",
        change_description="Neues Arbeitspaket anlegen.",
        priority="high",
        estimated_effort_hours=4.0,
    )
    ignore_p = ChangeProposal(
        action="ignore",
        target_work_package_id=109,
        target_work_package_title="WP-09 Endredaktion",
        source_comment_id=4,
        source_comment_excerpt="Alles gut",
        change_description="Keine Aenderung erforderlich.",
        priority="low",
        estimated_effort_hours=0.0,
    )

    result = FeedbackAnalysisResult(
        summary="3 Kommentare ausgewertet.",
        proposals=[update_p, create_p, ignore_p],
    )
    assert result.total_proposed_effort_hours == 12.0


@pytest.mark.parametrize(
    "kwargs",
    [
        {
            "action": "update",
            "target_work_package_id": None,
            "estimated_effort_hours": 4.0,
        },
        {
            "action": "update",
            "target_work_package_id": 104,
            "estimated_effort_hours": 0.0,
        },
        {
            "action": "create",
            "target_work_package_id": 105,
            "estimated_effort_hours": 4.0,
        },
        {
            "action": "create",
            "target_work_package_id": None,
            "estimated_effort_hours": 0.0,
        },
        {
            "action": "ignore",
            "target_work_package_id": 109,
            "estimated_effort_hours": 2.0,
        },
    ],
)
def test_change_proposal_consistency_errors(kwargs: dict[str, object]) -> None:
    base = {
        "target_work_package_title": "Test WP",
        "source_comment_id": 1,
        "source_comment_excerpt": "Excerpt",
        "change_description": "Change",
    }
    base.update(kwargs)
    with pytest.raises(ValidationError):
        ChangeProposal(**base)  # type: ignore[arg-type]


def test_planned_work_package_ref_id_trimmed_and_non_empty() -> None:
    wp = PlannedWorkPackage(
        ref_id="  WP-04  ",
        title="Literaturanalyse",
        action="keep",
        effort_days=5.0,
    )
    assert wp.ref_id == "WP-04"

    with pytest.raises(ValidationError):
        PlannedWorkPackage(
            ref_id="   ",
            title="Invalid",
            action="keep",
            effort_days=1.0,
        )


def test_project_plan_model() -> None:
    plan = ProjectPlan(
        selected_method=AlternativeMethodChoice(
            method_name="Systematische Dokumenten- und Rechtsanalyse",
            rationale="Keine externen Interviewpartner erforderlich.",
            data_source="Kommunale KI-Satzungen und EU AI Act",
        ),
        adjusted_research_question="Wie reguliert der EU AI Act kommunale KI-Verfahren?",
        work_packages=[
            PlannedWorkPackage(
                ref_id="WP-10",
                title="Abgabe",
                work_package_type="Milestone",
                action="keep",
                effort_days=0.0,
                phase="writing_submission",
            )
        ],
    )
    assert plan.work_packages[0].work_package_type == "Milestone"


def test_api_login_and_participant_validation() -> None:
    login = ClientLoginRequest(display_name="  Ada Lovelace  ")
    assert login.display_name == "Ada Lovelace"

    for bad_name in ["A", "x" * 41, "Ada\nLovelace", "Ada\x00"]:
        with pytest.raises(ValidationError):
            ClientLoginRequest(display_name=bad_name)

    create_req = InstructorParticipantCreateRequest(display_name="  Grace  ", project_id=42)
    assert create_req.display_name == "Grace"
    assert create_req.project_id == 42

    update_req = InstructorParticipantUpdateRequest(project_id=43)
    assert update_req.project_id == 43


def test_api_dashboard_and_sse_models() -> None:
    op_cfg = OpenProjectBootstrapConfig(
        base_url="https://op.example.com",
        mcp_url="https://op.example.com/mcp",
        project_id=42,
        project_identifier="ws-ada",
        project_name="Workshop Ada",
    )
    assert "api_key" not in OpenProjectBootstrapConfig.model_fields
    sc_cfg = ScenarioBootstrapConfig(
        current_date=date(2026, 11, 2),
        remaining_workdays=30,
        hours_per_workday=8.0,
        max_revisions=4,
        deadline_date=date(2026, 12, 11),
    )
    assert op_cfg.project_id == 42
    assert sc_cfg.deadline_date == date(2026, 12, 11)

    run_req = ClientRunReportRequest(
        task_id="2B",
        status="completed",
        is_valid=True,
        selected_method="Dokumentenanalyse",
        total_effort_days=28.0,
        buffer_days=2.0,
        duration_sec=4.2,
        revision_count=1,
    )
    assert run_req.task_id == "2B"

    sse = SSEEventPayload(
        event="task_unlocked",
        task_id="2B",
        unlocked_tasks=["1A", "1B", "2A", "2B"],
        timestamp=datetime.now(UTC),
    )
    assert sse.event == "task_unlocked"

    dash = InstructorDashboardResponse(
        unlocked_tasks=["1A"],
        participants=[
            ParticipantMatrixEntry(
                participant_id=1,
                display_name="Ada",
                project_id=42,
                project_identifier="ws-ada",
                has_active_session=False,
                task_statuses={
                    "1A": "ready",
                    "1B": "locked",
                    "2A": "locked",
                    "2B": "locked",
                    "2C": "locked",
                },
            )
        ],
    )
    assert len(dash.participants) == 1
