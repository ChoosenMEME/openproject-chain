"""CLI entrypoint for OpenProject-Chain."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import httpx
import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from openproject_chain import __version__
from openproject_chain.client_web.session_store import (
    ClientSessionStore,
    resolve_effective_api_key,
    verify_openproject_access,
)
from openproject_chain.clients.llm_factory import create_openai_client
from openproject_chain.clients.openproject_mcp import AuthScheme, OpenProjectMCPClient
from openproject_chain.config import get_client_settings, get_server_settings

app = typer.Typer(name="openproject-chain", help="OpenProject-Chain workshop CLI.")
console = Console()


@app.callback()
def main() -> None:
    """OpenProject-Chain workshop CLI."""


@app.command()
def version() -> None:
    """Print the installed OpenProject-Chain version."""
    typer.echo(__version__)


@app.command()
def ui(
    host: Annotated[str, typer.Option("--host", help="Bind host for local Client Web UI.")] = (
        "127.0.0.1"
    ),
    port: Annotated[int | None, typer.Option("--port", help="Override CLIENT_UI_PORT.")] = None,
) -> None:
    """Lokales Client-Webinterface starten (Standard: http://127.0.0.1:8080)."""
    settings = get_client_settings()
    target_port = port or settings.client_ui_port
    uvicorn.run(
        "openproject_chain.client_web.app:app",
        host=host,
        port=target_port,
        log_level=settings.log_level.lower(),
    )


@app.command()
def serve(
    host: Annotated[str | None, typer.Option("--host", help="Override SERVER_HOST.")] = None,
    port: Annotated[int | None, typer.Option("--port", help="Override SERVER_PORT.")] = None,
) -> None:
    """Zentralen Workshop-Server starten (Instructor & Client API)."""
    settings = get_server_settings()
    uvicorn.run(
        "openproject_chain.server.app:app",
        host=host or settings.server_host,
        port=port or settings.server_port,
        log_level=settings.log_level.lower(),
    )


@app.command()
def check(
    project_id: Annotated[
        str | None,
        typer.Option("--project-id", help="OpenProject project ID or slug."),
    ] = None,
    mcp_url: Annotated[
        str | None,
        typer.Option("--mcp-url", help="Override OpenProject 18 MCP URL."),
    ] = None,
    api_key: Annotated[
        str | None,
        typer.Option("--api-key", help="Override personal OpenProject API key."),
    ] = None,
    check_llm: Annotated[
        bool,
        typer.Option("--check-llm", help="Also verify LLM_BASE_URL / LLM_API_KEY."),
    ] = False,
    auth_scheme: Annotated[
        AuthScheme,
        typer.Option("--auth-scheme", help="OpenProject auth scheme: bearer or basic."),
    ] = "bearer",
) -> None:
    """Verbindung zu Workshop-Server, OpenProject 18 (REST & MCP) und optional LLM prüfen."""
    settings = get_client_settings()
    store = ClientSessionStore(settings)
    session = store.load_session()
    rows: list[tuple[str, bool, str]] = []

    try:
        health_resp = httpx.get(
            f"{settings.workshop_server_url.rstrip('/')}/health",
            timeout=5.0,
        )
        health_resp.raise_for_status()
        rows.append(("Workshop-Server", True, f"Erreichbar ({settings.workshop_server_url})"))
    except Exception as exc:
        rows.append(("Workshop-Server", False, str(exc)))

    effective_key = (api_key or "").strip()
    if not effective_key:
        effective_key, _source = resolve_effective_api_key(session, settings)

    resolved_project: int | str | None = (
        int(project_id)
        if (project_id and project_id.isdigit())
        else (project_id or (session.openproject.project_id if session else None))
    )
    resolved_base_url = session.openproject.base_url if session else ""
    resolved_mcp_url = (mcp_url or "").strip() or (session.openproject.mcp_url if session else "")

    if not effective_key or resolved_project is None or not resolved_base_url:
        rows.append(
            (
                "OpenProject REST v3",
                False,
                "Fehlende Session, Projekt-ID oder persönlicher API-Key (bitte zuerst anmelden).",
            )
        )
    else:
        access = verify_openproject_access(
            resolved_base_url,
            effective_key,
            resolved_project,
            auth_scheme=auth_scheme,
        )
        rows.append(("OpenProject REST v3", access.ok, access.message))

    if not effective_key or not resolved_mcp_url:
        rows.append(("OpenProject MCP", False, "MCP-URL oder persönlicher API-Key fehlt."))
    else:
        try:
            mcp_client = OpenProjectMCPClient(
                mcp_url=resolved_mcp_url,
                api_key=effective_key,
                assigned_project_id=resolved_project,
                auth_scheme=auth_scheme,
            )
            tools = asyncio.run(mcp_client.list_tools())
            rows.append(("OpenProject MCP", True, f"{len(tools)} MCP-Tools verfügbar"))
        except Exception as exc:
            rows.append(("OpenProject MCP", False, str(exc)))

    if check_llm:
        try:
            llm_client = create_openai_client(settings)
            models = list(llm_client.models.list())
            rows.append(("LLM Backend", True, f"{len(models)} Modelle erreichbar"))
        except Exception as exc:
            rows.append(("LLM Backend", False, str(exc)))

    table = Table(title="OpenProject-Chain Client-Check")
    table.add_column("Dienst", style="bold")
    table.add_column("Status")
    table.add_column("Detail")
    all_ok = True
    for service, ok, detail in rows:
        if not ok:
            all_ok = False
        table.add_row(service, "[green]OK[/green]" if ok else "[red]FEHLER[/red]", detail)
    console.print(table)
    if not all_ok:
        raise typer.Exit(code=1)


@app.command("provision-csv")
def provision_csv(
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
        typer.Option("--work-packages-csv", help="Path to work_packages.csv."),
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
    """OpenProject-Benutzer, Projekte, Mitgliedschaften und WPs idempotent aus CSV anlegen."""
    from openproject_chain.clients.csv_provisioning import provision_from_csv
    from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
    from openproject_chain.server.database import ServerDatabase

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
            console.print("[red]Fehler:[/red] OPENPROJECT_API_KEY ist nicht konfiguriert.")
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

    if report.validation_errors:
        console.print("[red]CSV-Validierungsfehler:[/red]")
        for err in report.validation_errors:
            console.print(f"- {err}")
        raise typer.Exit(code=1)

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
    if not report.ok:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
