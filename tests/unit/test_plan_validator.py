"""Unit tests for the deterministic 8-rule CPM PlanValidator."""

from __future__ import annotations

from datetime import date

import pytest

from openproject_chain.domain.plan_validator import PlanValidator, validate_project_plan
from openproject_chain.schemas.feedback import ProjectContext, WorkPackageSummary
from openproject_chain.schemas.planning import (
    AlternativeMethodChoice,
    PlannedWorkPackage,
    ProjectPlan,
)


def _scenario_context() -> ProjectContext:
    return ProjectContext(
        project_id=1,
        project_name="Bachelorarbeit KI in der Verwaltung",
        work_packages=[
            WorkPackageSummary(
                id=101,
                ref_id="WP-01",
                title="Themenfindung & Grobkonzept",
                status="Closed",
                is_closed=True,
                estimated_hours=40.0,
            ),
            WorkPackageSummary(
                id=102,
                ref_id="WP-02",
                title="Vorläufige Literaturrecherche",
                status="Closed",
                is_closed=True,
                estimated_hours=40.0,
            ),
            WorkPackageSummary(
                id=103,
                ref_id="WP-03",
                title="Exposé erstellen & einreichen",
                status="Closed",
                is_closed=True,
                estimated_hours=40.0,
            ),
            WorkPackageSummary(
                id=104,
                ref_id="WP-04",
                title="Vertiefte Literaturanalyse & Theorie",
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
                id=106,
                ref_id="WP-06",
                title="Durchführung Experteninterviews (5 Behörden)",
                status="New",
                is_closed=False,
                estimated_hours=48.0,
            ),
            WorkPackageSummary(
                id=107,
                ref_id="WP-07",
                title="Transkription & Qualitative Inhaltsanalyse",
                status="New",
                is_closed=False,
                estimated_hours=48.0,
            ),
            WorkPackageSummary(
                id=108,
                ref_id="WP-08",
                title="Diskussion, Handlungsempfehlungen & Grenzen",
                status="New",
                is_closed=False,
                estimated_hours=32.0,
            ),
            WorkPackageSummary(
                id=109,
                ref_id="WP-09",
                title="Endredaktion, Layout & Lektorat",
                status="New",
                is_closed=False,
                estimated_hours=24.0,
            ),
            WorkPackageSummary(
                id=110,
                ref_id="WP-10",
                title="Finale Abgabe Bachelorarbeit",
                status="New",
                is_closed=False,
                work_package_type="Milestone",
                estimated_hours=0.0,
            ),
        ],
    )


def _valid_plan() -> ProjectPlan:
    return ProjectPlan(
        selected_method=AlternativeMethodChoice(
            method_name="Systematische Dokumenten- und Prozessanalyse",
            rationale="Unabhaengig von Interviewterminen durchfuehrbar.",
            data_source="Oeffentliche Satzungen, Prozessbeschreibungen, EU AI Act",
        ),
        adjusted_research_question=(
            "Welche Potenziale und Grenzen bietet KI nach dem EU AI Act in kommunalen "
            "Verwaltungsverfahren?"
        ),
        work_packages=[
            PlannedWorkPackage(
                ref_id="WP-01",
                openproject_id=101,
                title="Themenfindung & Grobkonzept",
                action="keep",
                effort_days=5.0,
                phase="foundation",
            ),
            PlannedWorkPackage(
                ref_id="WP-02",
                openproject_id=102,
                title="Vorläufige Literaturrecherche",
                action="keep",
                effort_days=5.0,
                depends_on=["WP-01"],
                phase="foundation",
            ),
            PlannedWorkPackage(
                ref_id="WP-03",
                openproject_id=103,
                title="Exposé erstellen & einreichen",
                action="keep",
                effort_days=5.0,
                depends_on=["WP-02"],
                phase="foundation",
            ),
            PlannedWorkPackage(
                ref_id="WP-04",
                openproject_id=104,
                title="Vertiefte Literaturanalyse & EU AI Act",
                action="update",
                effort_days=6.0,
                depends_on=["WP-03"],
                phase="literature",
            ),
            PlannedWorkPackage(
                ref_id="WP-05",
                openproject_id=105,
                title="Kriterienraster für Dokumentenanalyse",
                description="Ersetzt den urspruenglichen Interviewleitfaden vollstaendig.",
                action="update",
                effort_days=4.0,
                depends_on=["WP-04"],
                phase="methodology",
            ),
            PlannedWorkPackage(
                ref_id="WP-06",
                openproject_id=106,
                title="Durchführung Experteninterviews (5 Behörden)",
                action="cancel",
                effort_days=0.0,
                phase="data_collection_analysis",
            ),
            PlannedWorkPackage(
                ref_id="WP-07",
                openproject_id=107,
                title="Korpusaufbau & Strukturierte Dokumentenanalyse",
                description="Ersetzt die abgesagte Transkription durch Dokumentenanalyse.",
                action="update",
                effort_days=10.0,
                depends_on=["WP-05"],
                phase="data_collection_analysis",
            ),
            PlannedWorkPackage(
                ref_id="WP-08",
                openproject_id=108,
                title="Diskussion, Handlungsempfehlungen & Grenzen",
                action="keep",
                effort_days=5.0,
                depends_on=["WP-07"],
                phase="discussion",
            ),
            PlannedWorkPackage(
                ref_id="WP-09",
                openproject_id=109,
                title="Endredaktion, Layout & Lektorat",
                action="keep",
                effort_days=3.0,
                depends_on=["WP-08"],
                phase="writing_submission",
            ),
            PlannedWorkPackage(
                ref_id="WP-10",
                openproject_id=110,
                title="Finale Abgabe Bachelorarbeit",
                work_package_type="Milestone",
                action="keep",
                effort_days=0.0,
                depends_on=["WP-09"],
                phase="writing_submission",
            ),
        ],
    )


def test_valid_plan_passes_and_computes_cpm_schedule() -> None:
    report = validate_project_plan(_valid_plan(), _scenario_context())
    assert report.is_valid is True
    assert report.issues == []
    assert report.critical_path_days == 28.0
    assert report.total_effort_days == 28.0
    assert report.buffer_days == 2.0
    assert report.deadline_date == date(2027, 2, 8)
    assert report.calculated_schedule["WP-04"].start_date == date(2026, 12, 15)
    assert report.calculated_schedule["WP-10"].due_date == date(2027, 2, 8)
    assert report.calculated_schedule["WP-10"].due_date <= report.deadline_date


def test_additional_control_milestone_is_allowed() -> None:
    plan = _valid_plan()
    plan.work_packages.append(
        PlannedWorkPackage(
            ref_id="WP-14",
            title="Methodik abgestimmt",
            work_package_type="Milestone",
            action="create",
            effort_days=0.0,
            depends_on=["WP-05"],
            phase="methodology",
        )
    )
    report = validate_project_plan(plan, _scenario_context())
    assert report.is_valid


def test_rule_1_closed_wp_modified() -> None:
    plan = _valid_plan()
    plan.work_packages[2].action = "update"
    report = validate_project_plan(plan, _scenario_context())
    assert report.is_valid is False
    assert any(i.code == "CLOSED_WP_MODIFIED" for i in report.issues)

    # Omitting a closed work package completely must also trigger CLOSED_WP_MODIFIED
    plan_missing_closed = _valid_plan()
    plan_missing_closed.work_packages = [
        wp for wp in plan_missing_closed.work_packages if wp.ref_id != "WP-01"
    ]
    report_missing = validate_project_plan(plan_missing_closed, _scenario_context())
    assert report_missing.is_valid is False
    assert any(i.code == "CLOSED_WP_MODIFIED" for i in report_missing.issues)


def test_rule_2_invalid_dependency_ref_on_canceled_or_unknown() -> None:
    plan = _valid_plan()
    # WP-06 is canceled, referencing it must fail
    plan.work_packages[6].depends_on = ["WP-06", "WP-999"]
    report = validate_project_plan(plan, _scenario_context())
    assert report.is_valid is False
    assert any(i.code == "INVALID_DEPENDENCY_REF" for i in report.issues)


def test_rule_3_cyclic_dependency() -> None:
    plan = _valid_plan()
    plan.work_packages[4].depends_on = ["WP-07"]  # WP-05 -> WP-07 -> WP-05
    report = validate_project_plan(plan, _scenario_context())
    assert report.is_valid is False
    assert any(i.code == "CYCLIC_DEPENDENCY" for i in report.issues)


def test_rule_4_and_5_negative_unclamped_buffer_on_exceeded_effort() -> None:
    plan = _valid_plan()
    plan.work_packages[6].effort_days = 15.0  # total 33 AT, critical path 33 AT
    report = validate_project_plan(plan, _scenario_context())
    assert report.is_valid is False
    codes = {i.code for i in report.issues}
    assert "CRITICAL_PATH_EXCEEDED" in codes
    assert "TOTAL_EFFORT_EXCEEDED" in codes
    assert report.buffer_days == -3.0  # must remain negative, never clamped to 0


def test_parallel_branches_can_exceed_total_effort_only_with_negative_buffer() -> None:
    plan = _valid_plan()
    # Make WP-05 and WP-07 parallel so critical path <= 30, but total effort > 30
    plan.work_packages[6].depends_on = ["WP-04"]
    plan.work_packages[6].effort_days = 15.0
    plan.work_packages[7].depends_on = ["WP-05", "WP-07"]
    report = validate_project_plan(plan, _scenario_context())
    assert report.is_valid is False
    assert report.critical_path_days == 29.0
    assert report.total_effort_days == 33.0
    assert report.buffer_days == -3.0
    codes = {i.code for i in report.issues}
    assert "TOTAL_EFFORT_EXCEEDED" in codes
    assert "CRITICAL_PATH_EXCEEDED" not in codes


def test_rule_6_missing_or_nonzero_milestone() -> None:
    plan = _valid_plan()
    plan.work_packages = [wp for wp in plan.work_packages if wp.ref_id != "WP-10"]
    report = validate_project_plan(plan, _scenario_context())
    assert report.is_valid is False
    assert any(i.code == "MISSING_OR_LATE_MILESTONE" for i in report.issues)

    plan2 = _valid_plan()
    plan2.work_packages[-1].effort_days = 1.0
    report2 = validate_project_plan(plan2, _scenario_context())
    assert report2.is_valid is False
    assert any(i.code == "MISSING_OR_LATE_MILESTONE" for i in report2.issues)


def test_rule_7_missing_required_phase() -> None:
    plan = _valid_plan()
    plan.work_packages[7].phase = "other"  # removes discussion
    report = validate_project_plan(plan, _scenario_context())
    assert report.is_valid is False
    assert any(i.code == "MISSING_REQUIRED_PHASE" for i in report.issues)


def test_rule_8_orphaned_interview_wp_title_only_and_explicit_presence() -> None:
    # 1. Silently omitting WP-06 fails
    plan_omitted = _valid_plan()
    plan_omitted.work_packages = [wp for wp in plan_omitted.work_packages if wp.ref_id != "WP-06"]
    report_omitted = validate_project_plan(plan_omitted, _scenario_context())
    assert report_omitted.is_valid is False
    assert any(i.code == "ORPHANED_INTERVIEW_WP" for i in report_omitted.issues)

    # 2. Keeping WP-05 fails
    plan_kept = _valid_plan()
    plan_kept.work_packages[4].action = "keep"
    report_kept = validate_project_plan(plan_kept, _scenario_context())
    assert report_kept.is_valid is False
    assert any(i.code == "ORPHANED_INTERVIEW_WP" for i in report_kept.issues)

    # 3. Interview keyword in title fails
    plan_bad_title = _valid_plan()
    plan_bad_title.work_packages[4].title = "Neuer Interviewleitfaden fuer Behörden"
    report_bad_title = validate_project_plan(plan_bad_title, _scenario_context())
    assert report_bad_title.is_valid is False
    assert any(i.code == "ORPHANED_INTERVIEW_WP" for i in report_bad_title.issues)

    # 4. Interview keyword in description ONLY (with clean title) is explicitly ALLOWED
    plan_desc_mention = _valid_plan()
    plan_desc_mention.work_packages[4].title = "Analyse-Framework entwickeln"
    plan_desc_mention.work_packages[
        4
    ].description = "Ersetzt die abgesagten Interviews und den Leitfaden vollstaendig."
    report_desc_mention = validate_project_plan(plan_desc_mention, _scenario_context())
    assert report_desc_mention.is_valid is True


def test_plan_validator_invalid_workdays_raises() -> None:
    with pytest.raises(ValueError):
        PlanValidator(remaining_workdays=0)


def test_validator_rejects_wrong_or_duplicate_openproject_ids() -> None:
    # All WPs given openproject_id=24 (project ID instead of each WP's ID)
    plan_dup = _valid_plan()
    for wp in plan_dup.work_packages:
        wp.openproject_id = 24
    report_dup = validate_project_plan(plan_dup, _scenario_context())
    assert report_dup.is_valid is False
    assert any(i.code == "INVALID_OPENPROJECT_ID" for i in report_dup.issues)

    # action="update" missing openproject_id
    plan_missing_id = _valid_plan()
    plan_missing_id.work_packages[3].openproject_id = None
    report_missing = validate_project_plan(plan_missing_id, _scenario_context())
    assert report_missing.is_valid is False
    assert any(i.code == "INVALID_OPENPROJECT_ID" for i in report_missing.issues)

    # action="create" with non-null openproject_id
    plan_create_id = _valid_plan()
    plan_create_id.work_packages.append(
        PlannedWorkPackage(
            ref_id="WP-99",
            openproject_id=999,
            title="Neues AP",
            action="create",
            effort_days=1.0,
            depends_on=["WP-04"],
            phase="methodology",
        )
    )
    report_create = validate_project_plan(plan_create_id, _scenario_context())
    assert report_create.is_valid is False
    assert any(i.code == "INVALID_OPENPROJECT_ID" for i in report_create.issues)


def test_validator_rejects_flipped_wp10_dependency_and_modified_keep_dependencies() -> None:
    # Flipped dependency: WP-09 depends on WP-10 instead of WP-10 depending on WP-09
    plan_flipped = _valid_plan()
    plan_flipped.work_packages[8].depends_on = ["WP-10"]
    plan_flipped.work_packages[9].depends_on = ["WP-08"]
    report_flipped = validate_project_plan(plan_flipped, _scenario_context())
    assert report_flipped.is_valid is False
    assert any(i.code == "MISSING_OR_LATE_MILESTONE" for i in report_flipped.issues)

    # Context with explicit relations: action="keep" must not alter depends_on
    ctx = _scenario_context()
    ctx.work_packages[7].depends_on_ids = [107]  # WP-08 depends on WP-07
    plan_keep_changed = _valid_plan()
    plan_keep_changed.work_packages[7].depends_on = ["WP-05"]  # changed while action="keep"
    report_keep = validate_project_plan(plan_keep_changed, ctx)
    assert report_keep.is_valid is False
    assert any(i.code == "KEEP_WP_MODIFIED" for i in report_keep.issues)
