"""OpenProject 18 seeding adapter for the central workshop server."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Protocol

from openproject_chain.clients.csv_provisioning import seed_project_from_csv
from openproject_chain.clients.openproject_mcp import AuthScheme
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.clients.seeding import (
    SeedResult,
    reset_project,
    seed_stage_1,
    seed_stage_2,
)
from openproject_chain.config import ServerSettings
from openproject_chain.schemas.api import CourseProject, ProjectResetRequestRecord, SSEEventPayload

if TYPE_CHECKING:
    from openproject_chain.server.database import ServerDatabase
    from openproject_chain.server.sse import SSEBroadcaster


class ProjectProvisioner(Protocol):
    """Protocol abstracting OpenProject project seeding and reset."""

    def list_projects(self) -> list[CourseProject]:
        """Return projects visible to the server's OpenProject credentials."""

    def seed_project(
        self,
        project_id: int,
        action: Literal["stage_1", "stage_2", "reset"],
    ) -> SeedResult:
        """Execute Stage 1 seeding, Stage 2 seeding, or project reset."""


class OpenProjectProvisioner:
    """Live OpenProject 18 seeding service using the server-side admin API key."""

    def __init__(
        self,
        settings: ServerSettings,
        *,
        auth_scheme: AuthScheme = "bearer",
    ) -> None:
        self.settings = settings
        self.auth_scheme = auth_scheme

    def _admin_client(self) -> OpenProjectRESTClient:
        api_key = self.settings.openproject_api_key.strip()
        if not api_key:
            raise RuntimeError("No OpenProject admin API key (OPENPROJECT_API_KEY) configured.")
        return OpenProjectRESTClient(
            base_url=self.settings.openproject_base_url,
            api_key=api_key,
            auth_scheme=self.auth_scheme,
        )

    def list_projects(self) -> list[CourseProject]:
        with self._admin_client() as client:
            return sorted(
                [
                    CourseProject(
                        project_id=int(project["id"]),
                        project_identifier=str(project["identifier"]),
                        project_name=str(project["name"]),
                    )
                    for project in client.list_projects()
                ],
                key=lambda project: (project.project_name.casefold(), project.project_id),
            )

    def seed_project(
        self,
        project_id: int,
        action: Literal["stage_1", "stage_2", "reset"],
    ) -> SeedResult:
        """Run Stage 1, Stage 2, or Reset on a given OpenProject project ID."""
        with self._admin_client() as client:
            if action == "reset":
                return reset_project(client, project_id)
            if action == "stage_1":
                if (
                    self.settings.csv_projects_path.is_file()
                    and self.settings.csv_work_packages_path.is_file()
                ):
                    project_data = client.get_project(project_id)
                    identifier = str(project_data.get("identifier") or "")
                    if identifier:
                        csv_result = seed_project_from_csv(
                            client,
                            project_id,
                            identifier,
                            projects_csv=self.settings.csv_projects_path,
                            work_packages_csv=self.settings.csv_work_packages_path,
                            hours_per_workday=self.settings.hours_per_workday,
                            current_date=self.settings.scenario_current_date,
                            reset_first=True,
                        )
                        if csv_result is not None:
                            return csv_result
                return seed_stage_1(
                    client,
                    project_id,
                    current_date=self.settings.scenario_current_date,
                    hours_per_workday=self.settings.hours_per_workday,
                    reset_first=True,
                )
            return seed_stage_2(client, project_id)


async def execute_reset_request(
    db: ServerDatabase,
    prov: ProjectProvisioner,
    sse_bus: SSEBroadcaster,
    request_id: int,
) -> ProjectResetRequestRecord | None:
    """Reset only the requesting participant's OpenProject project to Stage 1 and broadcast SSE."""
    req = db.get_reset_request(request_id)
    if req is None:
        return None
    if req.project_id <= 0:
        raise ValueError("Teilnehmer hat kein zugewiesenes OpenProject-Projekt.")
    resetting = db.update_reset_request_status(request_id, "resetting")
    assert resetting is not None
    await sse_bus.broadcast(
        SSEEventPayload(
            event="project_reset_updated",
            participant_id=resetting.participant_id,
            project_id=resetting.project_id,
            reset_request_id=resetting.id,
            reset_status="resetting",
            unlocked_tasks=db.get_unlocked_tasks(),
            message=f"Projekt #{resetting.project_id} wird zurückgesetzt …",
            timestamp=datetime.now(UTC),
        )
    )
    try:
        await asyncio.to_thread(prov.seed_project, resetting.project_id, "stage_1")
        if {"2A", "2B", "2C"} & set(db.get_unlocked_tasks()):
            await asyncio.to_thread(prov.seed_project, resetting.project_id, "stage_2")
    except Exception as exc:
        failed = db.update_reset_request_status(request_id, "failed", error_message=str(exc))
        assert failed is not None
        await sse_bus.broadcast(
            SSEEventPayload(
                event="project_reset_updated",
                participant_id=failed.participant_id,
                project_id=failed.project_id,
                reset_request_id=failed.id,
                reset_status="failed",
                unlocked_tasks=db.get_unlocked_tasks(),
                message=f"Projekt-Reset für #{failed.project_id} fehlgeschlagen.",
                timestamp=datetime.now(UTC),
            )
        )
        raise
    completed = db.update_reset_request_status(request_id, "completed")
    assert completed is not None
    await sse_bus.broadcast(
        SSEEventPayload(
            event="project_reset_completed",
            participant_id=completed.participant_id,
            project_id=completed.project_id,
            reset_request_id=completed.id,
            reset_status="completed",
            unlocked_tasks=db.get_unlocked_tasks(),
            message=(
                f"Projekt #{completed.project_id} wurde auf den Ausgangszustand zurückgesetzt."
            ),
            timestamp=datetime.now(UTC),
        )
    )
    return completed


async def reject_reset_request(
    db: ServerDatabase,
    sse_bus: SSEBroadcaster,
    request_id: int,
) -> ProjectResetRequestRecord | None:
    """Reject a participant's project reset request and broadcast SSE."""
    rejected = db.update_reset_request_status(request_id, "rejected")
    if rejected is None:
        return None
    await sse_bus.broadcast(
        SSEEventPayload(
            event="project_reset_updated",
            participant_id=rejected.participant_id,
            project_id=rejected.project_id,
            reset_request_id=rejected.id,
            reset_status="rejected",
            unlocked_tasks=db.get_unlocked_tasks(),
            message=f"Projekt-Reset für #{rejected.project_id} wurde abgelehnt.",
            timestamp=datetime.now(UTC),
        )
    )
    return rejected


def seed_stage_2_for_all_participants(
    db: ServerDatabase,
    prov: ProjectProvisioner,
) -> dict[str, int]:
    """Idempotently post the Stage 2 WP-06 escalation comment to all participant projects."""
    summary = {"created": 0, "skipped": 0, "failed": 0}
    seen_projects: set[int] = set()
    for participant in db.list_participants():
        if participant.project_id <= 0 or participant.project_id in seen_projects:
            continue
        seen_projects.add(participant.project_id)
        try:
            res = prov.seed_project(participant.project_id, "stage_2")
            summary["created"] += res.created_comments
            summary["skipped"] += res.skipped_comments
        except Exception:
            summary["failed"] += 1
    return summary
