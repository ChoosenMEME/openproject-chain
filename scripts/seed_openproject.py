"""CLI script for seeding Stage 1, Stage 2, or resetting an OpenProject 18 project."""

from __future__ import annotations

from datetime import date
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from openproject_chain.clients.openproject_mcp import AuthScheme
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.clients.seeding import (
    SeedResult,
    reset_project,
    seed_stage_1,
    seed_stage_2,
)
from openproject_chain.config import get_server_settings

app = typer.Typer(name="seed-openproject", help="Seed OpenProject 18 workshop scenario data.")
console = Console()


def _render_result(result: SeedResult) -> None:
    table = Table(title=f"OpenProject Seeding ({result.action})")
    table.add_column("Feld", style="bold")
    table.add_column("Wert")
    table.add_row("Projekt", str(result.project_id))
    table.add_row("Gelöschte WPs", str(result.deleted_work_packages))
    table.add_row("Erstellte WPs", str(result.created_work_packages))
    table.add_row("Erstellte Relationen", str(result.created_relations))
    table.add_row("Erstellte Kommentare", str(result.created_comments))
    table.add_row("Übersprungene Kommentare", str(result.skipped_comments))
    if result.deadline_date is not None:
        table.add_row("Abgabefrist", result.deadline_date.isoformat())
    console.print(table)


@app.command()
def main(
    project_id: str = typer.Option(..., "--project-id", help="OpenProject project ID or slug."),
    stage: int | None = typer.Option(None, "--stage", help="Seed stage 1 or stage 2."),
    reset: bool = typer.Option(False, "--reset", help="Delete all work packages in project."),
    no_reset: bool = typer.Option(
        False,
        "--no-reset",
        help="Skip deleting existing work packages before Stage 1 seeding.",
    ),
    current_date: str | None = typer.Option(
        None,
        "--current-date",
        help="Override SCENARIO_CURRENT_DATE (YYYY-MM-DD).",
    ),
    auth_scheme: Annotated[
        AuthScheme,
        typer.Option(
            "--auth-scheme",
            help="OpenProject auth scheme: bearer (default) or basic.",
        ),
    ] = "bearer",
) -> None:
    """Seed Stage 1, Stage 2, or reset an OpenProject 18 project."""
    settings = get_server_settings()
    api_key = settings.openproject_admin_api_key or settings.openproject_client_api_key
    if not api_key:
        console.print("[red]Fehler:[/red] Kein OpenProject API-Key konfiguriert.")
        raise typer.Exit(code=1)

    parsed_date = (
        date.fromisoformat(current_date) if current_date else settings.scenario_current_date
    )
    parsed_project_id: int | str = int(project_id) if project_id.isdigit() else project_id

    with OpenProjectRESTClient(
        base_url=settings.openproject_base_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
    ) as client:
        if reset and stage is None:
            result = reset_project(client, parsed_project_id)
        elif stage == 1:
            result = seed_stage_1(
                client,
                parsed_project_id,
                current_date=parsed_date,
                hours_per_workday=settings.hours_per_workday,
                reset_first=not no_reset,
            )
        elif stage == 2:
            result = seed_stage_2(client, parsed_project_id)
        else:
            console.print("[red]Fehler:[/red] Bitte --stage 1, --stage 2 oder --reset angeben.")
            raise typer.Exit(code=2)

    _render_result(result)


if __name__ == "__main__":
    app()
