"""Idempotent CSV provisioning CLI for OpenProject 18 users, projects, and work packages."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from openproject_chain.clients.csv_provisioning import ProvisioningReport, provision_from_csv
from openproject_chain.clients.openproject_mcp import AuthScheme
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.config import get_server_settings
from openproject_chain.server.database import ServerDatabase

app = typer.Typer(
    name="provision-from-csv",
    help="Provision OpenProject 18 users, projects, memberships, and work packages from CSV.",
)
console = Console()


def render_provisioning_report(report: ProvisioningReport) -> None:
    """Render a Rich summary table for a CSV provisioning run."""
    if report.validation_errors:
        console.print("[red]CSV-Validierungsfehler:[/red]")
        for err in report.validation_errors:
            console.print(f"- {err}")
        return

    table = Table(
        title="CSV-Provisionierung (Dry-Run)" if report.dry_run else "CSV-Provisionierung (Live)"
    )
    table.add_column("Typ", style="bold")
    table.add_column("Objekt")
    table.add_column("Status")
    table.add_column("Detail")
    for act in report.actions:
        table.add_row(act.entity_type, act.identifier, act.status, act.detail)
    console.print(table)
    console.print(
        f"Angelegt: {report.created_count} | Übersprungen: {report.skipped_count} | "
        f"Aktualisiert: {report.updated_count} | Fehlgeschlagen: {report.failed_count} | "
        f"Server-DB-Sync: {report.synced_participants}"
    )


def execute_csv_provisioning(
    *,
    users_csv: Path | None,
    projects_csv: Path | None,
    work_packages_csv: Path | None = None,
    dry_run: bool = False,
    sync_server_db: bool = False,
    auth_scheme: AuthScheme = "bearer",
) -> ProvisioningReport:
    """Run CSV provisioning using ServerSettings and print the Rich report."""
    if users_csv is None and projects_csv is None:
        console.print("[red]Fehler:[/red] Bitte --users-csv und/oder --projects-csv angeben.")
        raise typer.Exit(code=2)

    settings = get_server_settings()
    server_db = ServerDatabase(settings.server_db_path) if sync_server_db else None

    if dry_run:
        report = provision_from_csv(
            users_csv=users_csv,
            projects_csv=projects_csv,
            work_packages_csv=work_packages_csv,
            dry_run=True,
            sync_server_db=sync_server_db,
            server_db=server_db,
            hours_per_workday=settings.hours_per_workday,
            scenario_current_date=settings.scenario_current_date,
            remaining_workdays=settings.remaining_workdays,
        )
    else:
        api_key = settings.openproject_api_key.strip()
        if not api_key:
            console.print(
                "[red]Fehler:[/red] OPENPROJECT_API_KEY (Server-Admin-Key) ist nicht konfiguriert."
            )
            raise typer.Exit(code=1)
        with OpenProjectRESTClient(
            base_url=settings.openproject_base_url,
            api_key=api_key,
            auth_scheme=auth_scheme,
        ) as client:
            report = provision_from_csv(
                users_csv=users_csv,
                projects_csv=projects_csv,
                work_packages_csv=work_packages_csv,
                rest_client=client,
                dry_run=False,
                sync_server_db=sync_server_db,
                server_db=server_db,
                hours_per_workday=settings.hours_per_workday,
                scenario_current_date=settings.scenario_current_date,
                remaining_workdays=settings.remaining_workdays,
            )

    render_provisioning_report(report)
    if not report.ok:
        raise typer.Exit(code=1)
    return report


@app.command()
def main(
    users_csv: Annotated[
        Path | None,
        typer.Option("--users-csv", help="Path to users.csv."),
    ] = None,
    projects_csv: Annotated[
        Path | None,
        typer.Option("--projects-csv", help="Path to projects.csv."),
    ] = None,
    work_packages_csv: Annotated[
        Path | None,
        typer.Option(
            "--work-packages-csv",
            help="Path to work_packages.csv (defaults beside projects.csv).",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Validate CSVs and show planned actions without writing."),
    ] = False,
    sync_server_db: Annotated[
        bool,
        typer.Option(
            "--sync-server-db",
            help="Sync display_name + project mapping into local server.sqlite.",
        ),
    ] = False,
    auth_scheme: Annotated[
        AuthScheme,
        typer.Option("--auth-scheme", help="OpenProject auth scheme: bearer or basic."),
    ] = "bearer",
) -> None:
    """Provision OpenProject 18 users, projects, memberships, and work packages from CSV."""
    execute_csv_provisioning(
        users_csv=users_csv,
        projects_csv=projects_csv,
        work_packages_csv=work_packages_csv,
        dry_run=dry_run,
        sync_server_db=sync_server_db,
        auth_scheme=auth_scheme,
    )


if __name__ == "__main__":
    app()
