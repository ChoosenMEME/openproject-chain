"""Reusable, CLI-free scenario seeding and reset service for OpenProject 18."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.config import DEFAULT_HOURS_PER_WORKDAY, DEFAULT_SCENARIO_CURRENT_DATE
from openproject_chain.domain.calendar_utils import (
    add_workdays,
    compute_application_date,
    compute_deadline_date,
    hours_to_iso8601,
    next_workday,
)
from openproject_chain.domain.work_package_refs import add_ref_marker, extract_ref


class WorkPackageSeedSpec(BaseModel):
    """Canonical definition of a seeded thesis work package."""

    ref_id: str
    title: str
    work_package_type: Literal["Task", "Milestone"]
    status_name: Literal["Closed", "In progress", "New"]
    effort_days: float
    depends_on: tuple[str, ...] = ()
    start_offset_from_current: int
    duration_workdays: int


class CommentSeedSpec(BaseModel):
    """Canonical definition of a seeded supervisor comment."""

    ref_id: str
    body: str


class SeedResult(BaseModel):
    """Structured result returned by seeding and reset operations."""

    project_id: int | str
    action: Literal["stage_1", "stage_2", "reset"]
    deadline_date: date | None = None
    deleted_work_packages: int = 0
    created_work_packages: int = 0
    created_relations: int = 0
    created_comments: int = 0
    skipped_comments: int = 0
    work_package_ids: dict[str, int] = Field(default_factory=dict)


STAGE_1_WORK_PACKAGES: tuple[WorkPackageSeedSpec, ...] = (
    WorkPackageSeedSpec(
        ref_id="WP-01",
        title="Themenfindung & Grobkonzept",
        work_package_type="Task",
        status_name="Closed",
        effort_days=5.0,
        depends_on=(),
        start_offset_from_current=-15,
        duration_workdays=5,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-02",
        title="Vorläufige Literaturrecherche",
        work_package_type="Task",
        status_name="Closed",
        effort_days=5.0,
        depends_on=("WP-01",),
        start_offset_from_current=-10,
        duration_workdays=5,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-03",
        title="Exposé und Forschungsfrage finalisieren",
        work_package_type="Task",
        status_name="Closed",
        effort_days=5.0,
        depends_on=("WP-02",),
        start_offset_from_current=-5,
        duration_workdays=5,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-04",
        title="Vertiefte Literaturanalyse & Theorie",
        work_package_type="Task",
        status_name="In progress",
        effort_days=5.0,
        depends_on=("WP-03", "WP-12"),
        start_offset_from_current=0,
        duration_workdays=5,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-05",
        title="Entwicklung Interviewleitfaden",
        work_package_type="Task",
        status_name="New",
        effort_days=4.0,
        depends_on=("WP-13",),
        start_offset_from_current=7,
        duration_workdays=4,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-06",
        title="Durchführung Experteninterviews (5 Behörden)",
        work_package_type="Task",
        status_name="New",
        effort_days=6.0,
        depends_on=("WP-14",),
        start_offset_from_current=12,
        duration_workdays=6,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-07",
        title="Transkription & Qualitative Inhaltsanalyse",
        work_package_type="Task",
        status_name="New",
        effort_days=6.0,
        depends_on=("WP-06",),
        start_offset_from_current=18,
        duration_workdays=6,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-08",
        title="Diskussion, Handlungsempfehlungen & Grenzen",
        work_package_type="Task",
        status_name="New",
        effort_days=4.0,
        depends_on=("WP-15",),
        start_offset_from_current=25,
        duration_workdays=4,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-09",
        title="Endredaktion, Layout & Lektorat",
        work_package_type="Task",
        status_name="New",
        effort_days=3.0,
        depends_on=("WP-08",),
        start_offset_from_current=29,
        duration_workdays=3,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-10",
        title="Finale Abgabe Bachelorarbeit",
        work_package_type="Milestone",
        status_name="New",
        effort_days=0.0,
        depends_on=("WP-16",),
        start_offset_from_current=29,
        duration_workdays=0,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-11",
        title="Antrag eingereicht",
        work_package_type="Milestone",
        status_name="Closed",
        effort_days=0.0,
        depends_on=(),
        start_offset_from_current=-6,
        duration_workdays=0,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-12",
        title="Genehmigung des Antrags abwarten",
        work_package_type="Task",
        status_name="Closed",
        effort_days=0.0,
        depends_on=("WP-11",),
        start_offset_from_current=-5,
        duration_workdays=5,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-13",
        title="Datenzugang und Quellenlage prüfen",
        work_package_type="Task",
        status_name="New",
        effort_days=2.0,
        depends_on=("WP-04",),
        start_offset_from_current=5,
        duration_workdays=2,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-14",
        title="Methodik und Erhebungsplan abgestimmt",
        work_package_type="Milestone",
        status_name="New",
        effort_days=0.0,
        depends_on=("WP-05",),
        start_offset_from_current=11,
        duration_workdays=0,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-15",
        title="Datenerhebung und Auswertung abgeschlossen",
        work_package_type="Milestone",
        status_name="New",
        effort_days=0.0,
        depends_on=("WP-07",),
        start_offset_from_current=24,
        duration_workdays=0,
    ),
    WorkPackageSeedSpec(
        ref_id="WP-16",
        title="Abgabefassung geprüft",
        work_package_type="Milestone",
        status_name="New",
        effort_days=0.0,
        depends_on=("WP-09",),
        start_offset_from_current=32,
        duration_workdays=0,
    ),
)

STAGE_1_COMMENTS: tuple[CommentSeedSpec, ...] = (
    CommentSeedSpec(
        ref_id="WP-03",
        body=(
            "Die Forschungsfrage ist im Exposé noch zu breit formuliert. Bitte grenzen Sie die "
            "Frage auf kommunale Verwaltungsverfahren ein und dokumentieren Sie die finale "
            "Fassung vor Beginn der Empirie."
        ),
    ),
    CommentSeedSpec(
        ref_id="WP-04",
        body=(
            "Bitte ergänzen Sie den aktuellen EU AI Act (Hochrisiko-KI in der öffentlichen "
            "Verwaltung) als verbindlichen Rechtsrahmen in der Theorie. Planen Sie dafür "
            "etwa 1 zusätzlichen Arbeitstag ein."
        ),
    ),
    CommentSeedSpec(
        ref_id="WP-05",
        body=(
            "Für Interviews mit Verwaltungsmitarbeitern benötigen Sie zwingend ein kurzes "
            "Datenschutz- und Einwilligungskonzept (DSGVO). Legen Sie das als eigenes "
            "Arbeitspaket mit hoher Priorität an, bevor Sie die Leitfäden versenden."
        ),
    ),
    CommentSeedSpec(
        ref_id="WP-09",
        body=(
            "Schönes Layout-Template haben Sie im Exposé verwendet, behalten Sie die "
            "Zitierweise nach APA 7 einfach so bei. Ansonsten alles gut für die Endredaktion."
        ),
    ),
)

STAGE_2_ESCALATION_COMMENT = CommentSeedSpec(
    ref_id="WP-06",
    body=(
        "Wichtige Rückmeldung: Alle fünf zugesagten Interviewpartner aus den kommunalen "
        "Behörden haben aufgrund einer internen Haushaltssperre und Personalengpässen abgesagt. "
        "Bis zur Abgabefrist stehen keine neuen Interviewpartner mehr zur Verfügung. "
        "Die qualitative Interviewstudie ist damit nicht "
        "durchführbar. Die Abgabefrist bleibt unverändert. Bitte stellen Sie die Arbeit auf eine "
        "tragfähige alternative Forschungsmethode um und passen Sie Forschungsfrage sowie den "
        "gesamten verbleibenden Projektplan an."
    ),
)


def build_work_package_schedule(
    current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
) -> dict[str, tuple[date, date]]:
    """Compute (start_date, due_date) pairs for all canonical work packages."""
    origin = next_workday(current_date)
    schedule: dict[str, tuple[date, date]] = {}
    for spec in STAGE_1_WORK_PACKAGES:
        start_date = add_workdays(origin, spec.start_offset_from_current)
        if spec.ref_id == "WP-10":
            start_date = compute_deadline_date(current_date)
            due_date = start_date
        elif spec.ref_id == "WP-11":
            start_date = compute_application_date(current_date)
            due_date = start_date
        elif spec.duration_workdays <= 0:
            due_date = start_date
        else:
            due_date = add_workdays(start_date, spec.duration_workdays - 1)
        schedule[spec.ref_id] = (start_date, due_date)
    return schedule


def _resolve_lookup_id(
    items: list[dict[str, Any]],
    target_name: str,
    *,
    kind: str,
) -> int:
    normalized_target = target_name.strip().lower()
    for item in items:
        name = str(item.get("name") or "").strip().lower()
        if name == normalized_target and isinstance(item.get("id"), int):
            return int(item["id"])
    for item in items:
        name = str(item.get("name") or "").strip().lower()
        if normalized_target in name and isinstance(item.get("id"), int):
            return int(item["id"])
    raise LookupError(f"Could not resolve OpenProject {kind} for {target_name!r}.")


def reset_project(
    rest_client: OpenProjectRESTClient,
    project_id: int | str,
) -> SeedResult:
    """Delete all work packages in the given OpenProject project."""
    existing = rest_client.list_work_packages(project_id)
    deleted = 0
    for wp in existing:
        wp_id = wp.get("id")
        if isinstance(wp_id, int):
            rest_client.delete_work_package(wp_id, project_id=project_id)
            deleted += 1
    return SeedResult(
        project_id=project_id,
        action="reset",
        deleted_work_packages=deleted,
    )


def seed_stage_1(
    rest_client: OpenProjectRESTClient,
    project_id: int | str,
    *,
    current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
    hours_per_workday: float = DEFAULT_HOURS_PER_WORKDAY,
    reset_first: bool = True,
) -> SeedResult:
    """Seed the canonical plan and four Stage 1 supervisor comments."""
    deleted_count = 0
    if reset_first:
        reset_res = reset_project(rest_client, project_id)
        deleted_count = reset_res.deleted_work_packages

    statuses = rest_client.list_statuses()
    types = rest_client.list_types(project_id)

    status_ids = {
        status_name: _resolve_lookup_id(statuses, status_name, kind="status")
        for status_name in ("Closed", "In progress", "New")
    }
    type_ids = {
        type_name: _resolve_lookup_id(types, type_name, kind="type")
        for type_name in ("Task", "Milestone")
    }

    schedule = build_work_package_schedule(current_date)
    deadline_date = compute_deadline_date(current_date, remaining_workdays=30)

    wp_ids: dict[str, int] = {}
    for spec in STAGE_1_WORK_PACKAGES:
        start_date, due_date = schedule[spec.ref_id]
        payload: dict[str, Any] = {
            "subject": spec.title,
            "description": {"format": "markdown", "raw": add_ref_marker("", spec.ref_id)},
            "estimatedTime": hours_to_iso8601(spec.effort_days * hours_per_workday),
            "_links": {
                "type": {"href": f"/api/v3/types/{type_ids[spec.work_package_type]}"},
                "status": {"href": f"/api/v3/statuses/{status_ids[spec.status_name]}"},
            },
        }
        if spec.work_package_type == "Milestone":
            payload["date"] = due_date.isoformat()
            payload["scheduleManually"] = True
        else:
            payload["startDate"] = start_date.isoformat()
            payload["dueDate"] = due_date.isoformat()

        created = rest_client.create_work_package(project_id, payload)
        wp_ids[spec.ref_id] = int(created["id"])

    created_relations = 0
    for spec in STAGE_1_WORK_PACKAGES:
        for predecessor_ref in spec.depends_on:
            from_id = wp_ids[spec.ref_id]
            to_id = wp_ids[predecessor_ref]
            rest_client.create_relation(
                from_id=from_id,
                to_id=to_id,
                relation_type="follows",
                project_id=project_id,
            )
            created_relations += 1

    created_comments = 0
    for comment_spec in STAGE_1_COMMENTS:
        rest_client.create_comment(
            wp_ids[comment_spec.ref_id],
            comment_spec.body,
            project_id=project_id,
        )
        created_comments += 1

    return SeedResult(
        project_id=project_id,
        action="stage_1",
        deadline_date=deadline_date,
        deleted_work_packages=deleted_count,
        created_work_packages=len(wp_ids),
        created_relations=created_relations,
        created_comments=created_comments,
        work_package_ids=wp_ids,
    )


def seed_stage_2(
    rest_client: OpenProjectRESTClient,
    project_id: int | str,
) -> SeedResult:
    """Idempotently post the Stage 2 escalation comment onto WP-06."""
    work_packages = rest_client.list_work_packages(project_id)
    wp_ids: dict[str, int] = {}
    for wp in work_packages:
        wp_id = wp.get("id")
        subject = str(wp.get("subject") or "")
        description_field = wp.get("description")
        description = (
            str(description_field.get("raw") or "")
            if isinstance(description_field, dict)
            else str(description_field or "")
        )
        ref_id = extract_ref(subject, description)
        if ref_id is not None and isinstance(wp_id, int):
            wp_ids[ref_id] = wp_id

    target_wp_id = wp_ids.get(STAGE_2_ESCALATION_COMMENT.ref_id)
    if target_wp_id is None:
        raise LookupError(
            f"Work package {STAGE_2_ESCALATION_COMMENT.ref_id} not found in project {project_id!r}."
        )

    existing_comments = rest_client.list_comments(target_wp_id)
    already_present = any(
        str((item.get("comment") or {}).get("raw") or "").strip() == STAGE_2_ESCALATION_COMMENT.body
        for item in existing_comments
    )
    if already_present:
        return SeedResult(
            project_id=project_id,
            action="stage_2",
            created_comments=0,
            skipped_comments=1,
            work_package_ids=wp_ids,
        )

    rest_client.create_comment(
        target_wp_id,
        STAGE_2_ESCALATION_COMMENT.body,
        project_id=project_id,
    )
    return SeedResult(
        project_id=project_id,
        action="stage_2",
        created_comments=1,
        skipped_comments=0,
        work_package_ids=wp_ids,
    )
