"""OpenProject 18 seeding adapter for the central workshop server."""

from __future__ import annotations

from typing import Literal, Protocol

from openproject_chain.clients.openproject_mcp import AuthScheme
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.clients.seeding import (
    SeedResult,
    reset_project,
    seed_stage_1,
    seed_stage_2,
)
from openproject_chain.config import ServerSettings
from openproject_chain.schemas.api import CourseProject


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
                return seed_stage_1(
                    client,
                    project_id,
                    current_date=self.settings.scenario_current_date,
                    hours_per_workday=self.settings.hours_per_workday,
                    reset_first=True,
                )
            return seed_stage_2(client, project_id)
