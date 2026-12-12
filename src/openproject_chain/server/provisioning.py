"""OpenProject 18 project provisioning and seeding adapter for the workshop server."""

from __future__ import annotations

import re
import secrets
from typing import Literal, Protocol

from pydantic import BaseModel

from openproject_chain.clients.openproject_mcp import AuthScheme
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.clients.seeding import (
    SeedResult,
    reset_project,
    seed_stage_1,
    seed_stage_2,
)
from openproject_chain.config import ServerSettings
from openproject_chain.server.database import ServerDatabase


class ProvisionedProject(BaseModel):
    """Assigned OpenProject project metadata for a participant."""

    project_id: int
    project_identifier: str
    project_name: str


class ProjectProvisioner(Protocol):
    """Protocol abstracting OpenProject project assignment and seeding."""

    def provision_project(self, display_name: str, db: ServerDatabase) -> ProvisionedProject:
        """Assign or create an OpenProject project for a registering participant."""

    def seed_project(
        self,
        project_id: int,
        action: Literal["stage_1", "stage_2", "reset"],
    ) -> SeedResult:
        """Execute Stage 1 seeding, Stage 2 seeding, or project reset."""


def slugify_identifier(display_name: str) -> str:
    """Create a valid, unique OpenProject project identifier slug."""
    ascii_part = re.sub(r"[^a-z0-9]+", "-", display_name.lower()).strip("-")
    base = ascii_part[:24] or "teilnehmer"
    suffix = secrets.token_hex(3)
    return f"ws-{base}-{suffix}"


class OpenProjectProvisioner:
    """Live OpenProject 18 project provisioner using REST API v3 and seeding service."""

    def __init__(
        self,
        settings: ServerSettings,
        *,
        auth_scheme: AuthScheme = "bearer",
    ) -> None:
        self.settings = settings
        self.auth_scheme = auth_scheme

    def _admin_client(self) -> OpenProjectRESTClient:
        api_key = (
            self.settings.openproject_admin_api_key or self.settings.openproject_client_api_key
        )
        if not api_key.strip():
            raise RuntimeError("No OpenProject API key configured on workshop server.")
        return OpenProjectRESTClient(
            base_url=self.settings.openproject_base_url,
            api_key=api_key,
            auth_scheme=self.auth_scheme,
        )

    def provision_project(self, display_name: str, db: ServerDatabase) -> ProvisionedProject:
        """Assign a pool project or create a new OpenProject project for display_name."""
        if self.settings.project_assignment_mode == "pool":
            pooled = db.claim_pool_project()
            if pooled is None:
                raise RuntimeError("No free OpenProject projects available in project_pool.")
            if self.settings.auto_seed_stage_1_on_register:
                self.seed_project(pooled.project_id, "stage_1")
            return ProvisionedProject(
                project_id=pooled.project_id,
                project_identifier=pooled.project_identifier,
                project_name=pooled.project_name,
            )

        identifier = slugify_identifier(display_name)
        project_name = f"OpenProject-Chain: {display_name}"
        with self._admin_client() as client:
            created = client.create_project(
                name=project_name,
                identifier=identifier,
                description=f"Workshop-Projekt für {display_name}",
            )
            project_id = int(created["id"])
            if self.settings.auto_seed_stage_1_on_register:
                seed_stage_1(
                    client,
                    project_id,
                    current_date=self.settings.scenario_current_date,
                    hours_per_workday=self.settings.hours_per_workday,
                    reset_first=False,
                )
        return ProvisionedProject(
            project_id=project_id,
            project_identifier=str(created.get("identifier") or identifier),
            project_name=str(created.get("name") or project_name),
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
