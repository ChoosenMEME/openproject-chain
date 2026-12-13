"""CLI entrypoint for OpenProject-Chain."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Annotated

import httpx
import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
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
from openproject_chain.workflows.artifacts import (
    ResolvedOpenProjectTarget,
    load_latest_artifact,
    resolve_openproject_target,
)
from openproject_chain.workflows.task1a_mcp_agent import Task1AResult, run_task1a
from openproject_chain.workflows.task1b_feedback_chain import (
    Task1BResult,
    compare_task1a_task1b,
    run_task1b,
)
from openproject_chain.workflows.task2a_linear_planning import PlanValidationError, run_task2a
from openproject_chain.workflows.task2b_langgraph import (
    ExecutionMode,
    PlanningRunSnapshot,
    resume_planning_run,
    start_planning_run,
)
from openproject_chain.workflows.task2c_time_travel import (
    fork_with_alternative_method,
    list_checkpoints,
    replay_from_checkpoint,
)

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


def _resolve_target_or_exit(
    *,
    project_id: str | None,
    mcp_url: str | None,
    api_key: str | None,
    auth_scheme: AuthScheme,
    current_date: str | None = None,
) -> ResolvedOpenProjectTarget:
    settings = get_client_settings()
    parsed_date = date.fromisoformat(current_date) if current_date else None
    try:
        return resolve_openproject_target(
            settings,
            project_id=project_id,
            mcp_url=mcp_url,
            api_key=api_key,
            auth_scheme=auth_scheme,
            current_date=parsed_date,
        )
    except ValueError as exc:
        console.print(f"[red]Konfigurationsfehler:[/red] {exc}")
        raise typer.Exit(code=1) from exc


def _build_mcp_client(target: ResolvedOpenProjectTarget) -> OpenProjectMCPClient:
    return OpenProjectMCPClient(
        mcp_url=target.mcp_url,
        api_key=target.api_key,
        assigned_project_id=target.project_id,
        transport=target.transport,
        auth_scheme=target.auth_scheme,
    )


@app.command()
def task1a(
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
        typer.Option("--api-key", help="Override OpenProject API key."),
    ] = None,
    max_iterations: Annotated[
        int,
        typer.Option("--max-iterations", min=1, max=20, help="Maximum tool-call loop iterations."),
    ] = 10,
    auth_scheme: Annotated[
        AuthScheme,
        typer.Option("--auth-scheme", help="OpenProject auth scheme: bearer or basic."),
    ] = "bearer",
) -> None:
    """Aufgabe 1A: Autonomer OpenProject-18-MCP-Agent ohne LangChain."""
    settings = get_client_settings()
    target = _resolve_target_or_exit(
        project_id=project_id,
        mcp_url=mcp_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
    )
    mcp_client = _build_mcp_client(target)
    result = asyncio.run(
        run_task1a(
            mcp_client,
            target.project_id,
            settings,
            max_iterations=max_iterations,
        )
    )

    console.print(Panel(result.raw_text, title="Aufgabe 1A – Freitext-Ergebnis"))
    console.print(
        f"Tool-Calls: {len(result.tool_calls_log)} | Tokens: {result.token_usage.total_tokens} | "
        f"Dauer: {result.duration_sec}s | Artefakt: {result.artifact_path}"
    )


@app.command()
def task1b(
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
        typer.Option("--api-key", help="Override OpenProject API key."),
    ] = None,
    auth_scheme: Annotated[
        AuthScheme,
        typer.Option("--auth-scheme", help="OpenProject auth scheme: bearer or basic."),
    ] = "bearer",
) -> None:
    """Aufgabe 1B: Strukturierte Feedbackanalyse mit LCEL, Pydantic & Domain-Validierung."""
    settings = get_client_settings()
    target = _resolve_target_or_exit(
        project_id=project_id,
        mcp_url=mcp_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
    )
    mcp_client = _build_mcp_client(target)
    result = asyncio.run(
        run_task1b(
            mcp_client,
            target.project_id,
            settings,
            remaining_budget_hours=target.remaining_workdays * target.hours_per_workday,
        )
    )

    table = Table(title="Aufgabe 1B – ChangeProposals")
    table.add_column("Aktion")
    table.add_column("Ziel-WP")
    table.add_column("Kommentar")
    table.add_column("Priorität")
    table.add_column("Aufwand (h)", justify="right")
    for proposal in result.analysis.proposals:
        table.add_row(
            proposal.action,
            str(proposal.target_work_package_id or "neu"),
            str(proposal.source_comment_id),
            proposal.priority,
            f"{proposal.estimated_effort_hours:.1f}",
        )
    console.print(table)
    console.print(
        f"Valid: {result.validation_report.is_valid} | "
        f"Befunde: {len(result.validation_report.issues)} | "
        f"Artefakt: {result.artifact_path}"
    )


@app.command("compare-1a-1b")
def compare_1a_1b(
    run_1a: Annotated[
        Path | None,
        typer.Option("--run-1a", help="Path to Task 1A artifact JSON (defaults to latest)."),
    ] = None,
    run_1b: Annotated[
        Path | None,
        typer.Option("--run-1b", help="Path to Task 1B artifact JSON (defaults to latest)."),
    ] = None,
) -> None:
    """Side-by-Side-Vergleich der letzten Läufe von Aufgabe 1A und 1B."""
    settings = get_client_settings()
    path_1a = run_1a or load_latest_artifact(settings.runs_dir, "task1a")
    path_1b = run_1b or load_latest_artifact(settings.runs_dir, "task1b")
    if path_1a is None or not path_1a.is_file():
        console.print("[red]Fehler:[/red] Kein Aufgabe-1A-Artefakt gefunden.")
        raise typer.Exit(code=1)
    if path_1b is None or not path_1b.is_file():
        console.print("[red]Fehler:[/red] Kein Aufgabe-1B-Artefakt gefunden.")
        raise typer.Exit(code=1)

    res_1a = Task1AResult.model_validate_json(path_1a.read_text(encoding="utf-8"))
    res_1b = Task1BResult.model_validate_json(path_1b.read_text(encoding="utf-8"))
    comp = compare_task1a_task1b(res_1a, res_1b)

    table = Table(title="Vergleich Aufgabe 1A vs. 1B")
    table.add_column("Kriterium", style="bold")
    table.add_column("Aufgabe 1A (Freitext)")
    table.add_column("Aufgabe 1B (LCEL + Pydantic)")
    table.add_row("Dauer (s)", f"{comp.task1a_duration_sec:.2f}", f"{comp.task1b_duration_sec:.2f}")
    table.add_row("MCP-Tool-Calls", str(comp.task1a_tool_calls), "Deterministisch")
    table.add_row(
        "Tokens / Proposals", str(comp.task1a_total_tokens), str(comp.task1b_proposal_count)
    )
    table.add_row("Ausgabeformat", f"Freitext ({comp.task1a_raw_chars} Zeichen)", "Pydantic JSON")
    table.add_row(
        "Validierung",
        "Keine",
        f"valid={comp.task1b_is_valid} (E:{comp.task1b_error_count}/W:{comp.task1b_warning_count})",
    )
    console.print(table)


@app.command()
def task2a(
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
        typer.Option("--api-key", help="Override OpenProject API key."),
    ] = None,
    current_date: Annotated[
        str | None,
        typer.Option("--current-date", help="Override SCENARIO_CURRENT_DATE (YYYY-MM-DD)."),
    ] = None,
    auth_scheme: Annotated[
        AuthScheme,
        typer.Option("--auth-scheme", help="OpenProject auth scheme: bearer or basic."),
    ] = "bearer",
) -> None:
    """Aufgabe 2A: Lineare 7-stufige Projektplanung mit deterministischer Validierung."""
    settings = get_client_settings()
    target = _resolve_target_or_exit(
        project_id=project_id,
        mcp_url=mcp_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
        current_date=current_date,
    )
    mcp_client = _build_mcp_client(target)

    try:
        result = asyncio.run(
            run_task2a(
                mcp_client,
                target.project_id,
                settings,
                current_date=target.current_date,
                remaining_workdays=target.remaining_workdays,
            )
        )
    except PlanValidationError as exc:
        report = exc.validation_report
        console.print("[red]Aufgabe 2A abgebrochen: Plan ist nicht durchführbar.[/red]")
        console.print(
            f"Kritischer Pfad: {report.critical_path_days} AT | "
            f"Gesamtaufwand: {report.total_effort_days} AT | "
            f"Puffer: {report.buffer_days} AT"
        )
        for issue in report.issues:
            console.print(f"- [{issue.code}] {issue.message}")
        console.print(f"Artefakt gespeichert: {exc.result.artifact_path}")
        raise typer.Exit(code=2) from exc

    report = result.validation_report
    console.print("[green]Aufgabe 2A erfolgreich abgeschlossen.[/green]")
    console.print(
        f"Methode: {result.selected_method.method_name} | "
        f"Kritischer Pfad: {report.critical_path_days} AT | "
        f"Gesamtaufwand: {report.total_effort_days} AT | "
        f"Puffer: {report.buffer_days} AT | "
        f"Artefakt: {result.artifact_path}"
    )


def _render_snapshot(snap: PlanningRunSnapshot) -> None:
    console.print(
        f"Thread: [bold]{snap.thread_id}[/bold] | Status: [bold]{snap.status}[/bold] | "
        f"Checkpoint: {snap.checkpoint_id} | Next: {', '.join(snap.next_nodes) or '-'}"
    )
    if snap.interrupt_payload is not None:
        console.print(
            Panel(
                str(snap.interrupt_payload.get("type") or "interrupt"),
                title="HITL-Interrupt aktiv",
            )
        )


@app.command("task2b-start")
def task2b_start(
    thread_id: Annotated[str, typer.Option("--thread-id", help="LangGraph thread ID.")] = "run-2b",
    execution_mode: Annotated[
        ExecutionMode,
        typer.Option("--execution-mode", help="dry_run (default) or live_write."),
    ] = "dry_run",
    project_id: Annotated[
        str | None, typer.Option("--project-id", help="OpenProject project ID or slug.")
    ] = None,
    mcp_url: Annotated[
        str | None, typer.Option("--mcp-url", help="Override OpenProject 18 MCP URL.")
    ] = None,
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Override OpenProject API key.")
    ] = None,
    current_date: Annotated[
        str | None, typer.Option("--current-date", help="Override SCENARIO_CURRENT_DATE.")
    ] = None,
    auth_scheme: Annotated[
        AuthScheme, typer.Option("--auth-scheme", help="bearer or basic.")
    ] = "bearer",
) -> None:
    """Aufgabe 2B: Zustandsbasierte Planung mit LangGraph starten."""
    settings = get_client_settings()
    target = _resolve_target_or_exit(
        project_id=project_id,
        mcp_url=mcp_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
        current_date=current_date,
    )
    mcp_client = _build_mcp_client(target)
    snap = asyncio.run(
        start_planning_run(
            mcp_client,
            target.project_id,
            settings,
            thread_id=thread_id,
            execution_mode=execution_mode,
            current_date=target.current_date,
            remaining_workdays=target.remaining_workdays,
            hours_per_workday=target.hours_per_workday,
        )
    )
    _render_snapshot(snap)


@app.command("task2b-resume")
def task2b_resume(
    thread_id: Annotated[str, typer.Option("--thread-id", help="LangGraph thread ID.")],
    action: Annotated[
        str,
        typer.Option(
            "--action",
            help="approve|request_changes|reject|retry_with_guidance|change_method|abort",
        ),
    ],
    feedback: Annotated[str, typer.Option("--feedback", help="Optional HITL feedback.")] = "",
    forced_method: Annotated[
        str | None, typer.Option("--forced-method", help="Optional method for change_method.")
    ] = None,
    execution_mode: Annotated[
        ExecutionMode | None,
        typer.Option("--execution-mode", help="Optional execution_mode override."),
    ] = None,
    project_id: Annotated[
        str | None, typer.Option("--project-id", help="OpenProject project ID or slug.")
    ] = None,
    mcp_url: Annotated[
        str | None, typer.Option("--mcp-url", help="Override OpenProject 18 MCP URL.")
    ] = None,
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Override OpenProject API key.")
    ] = None,
    auth_scheme: Annotated[
        AuthScheme, typer.Option("--auth-scheme", help="bearer or basic.")
    ] = "bearer",
) -> None:
    """Aufgabe 2B/2C: Pausierten LangGraph-Thread per Command(resume=...) fortsetzen."""
    settings = get_client_settings()
    target = _resolve_target_or_exit(
        project_id=project_id,
        mcp_url=mcp_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
    )
    mcp_client = _build_mcp_client(target)
    decision: dict[str, str] = {"action": action, "feedback": feedback}
    if forced_method is not None:
        decision["forced_method"] = forced_method
    if execution_mode is not None:
        decision["execution_mode"] = execution_mode

    snap = asyncio.run(
        resume_planning_run(
            mcp_client,
            settings,
            thread_id=thread_id,
            decision=decision,
        )
    )
    _render_snapshot(snap)


@app.command("task2c-history")
def task2c_history(
    thread_id: Annotated[str, typer.Option("--thread-id", help="LangGraph thread ID.")],
) -> None:
    """Aufgabe 2C: Checkpoints aus checkpoints.sqlite tabellarisch anzeigen."""
    settings = get_client_settings()
    entries = asyncio.run(
        list_checkpoints(
            settings.checkpoints_db_path,
            thread_id,
            client_settings=settings,
        )
    )
    table = Table(title=f"Checkpoints für Thread '{thread_id}'")
    table.add_column("Checkpoint-ID")
    table.add_column("Letzter Node")
    table.add_column("Revision", justify="right")
    table.add_column("Methode")
    table.add_column("Valid")
    table.add_column("Puffer (AT)", justify="right")
    table.add_column("Modus")
    for entry in entries:
        table.add_row(
            entry.checkpoint_id,
            entry.last_node or "-",
            str(entry.revision_count),
            entry.selected_method_name or "-",
            str(entry.is_valid) if entry.is_valid is not None else "-",
            f"{entry.buffer_days:.1f}" if entry.buffer_days is not None else "-",
            entry.execution_mode,
        )
    console.print(table)


@app.command("task2c-replay")
def task2c_replay(
    thread_id: Annotated[str, typer.Option("--thread-id", help="LangGraph thread ID.")],
    checkpoint_id: Annotated[str, typer.Option("--checkpoint-id", help="Checkpoint ID.")],
    project_id: Annotated[
        str | None, typer.Option("--project-id", help="OpenProject project ID or slug.")
    ] = None,
    mcp_url: Annotated[
        str | None, typer.Option("--mcp-url", help="Override OpenProject 18 MCP URL.")
    ] = None,
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Override OpenProject API key.")
    ] = None,
    auth_scheme: Annotated[
        AuthScheme, typer.Option("--auth-scheme", help="bearer or basic.")
    ] = "bearer",
) -> None:
    """Aufgabe 2C: Dry-Run Replay ab einer historischen checkpoint_id."""
    settings = get_client_settings()
    target = _resolve_target_or_exit(
        project_id=project_id,
        mcp_url=mcp_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
    )
    mcp_client = _build_mcp_client(target)
    comp = asyncio.run(
        replay_from_checkpoint(
            settings.checkpoints_db_path,
            thread_id,
            checkpoint_id,
            settings,
            mcp_client=mcp_client,
        )
    )
    console.print(
        f"Replay abgeschlossen (dry_run) | Original-Hash: {comp.original_plan_hash[:12]} | "
        f"Replay-Hash: {comp.replayed_plan_hash[:12]} | Identisch: {comp.plans_match}"
    )


@app.command("task2c-fork")
def task2c_fork(
    thread_id: Annotated[str, typer.Option("--thread-id", help="LangGraph thread ID.")],
    method: Annotated[str, typer.Option("--method", help="Alternative research method.")],
    checkpoint_id: Annotated[
        str | None, typer.Option("--checkpoint-id", help="Optional source checkpoint ID.")
    ] = None,
    project_id: Annotated[
        str | None, typer.Option("--project-id", help="OpenProject project ID or slug.")
    ] = None,
    mcp_url: Annotated[
        str | None, typer.Option("--mcp-url", help="Override OpenProject 18 MCP URL.")
    ] = None,
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Override OpenProject API key.")
    ] = None,
    auth_scheme: Annotated[
        AuthScheme, typer.Option("--auth-scheme", help="bearer or basic.")
    ] = "bearer",
) -> None:
    """Aufgabe 2C: Fork vor select_method mit neuer Forschungsmethode (dry_run)."""
    settings = get_client_settings()
    target = _resolve_target_or_exit(
        project_id=project_id,
        mcp_url=mcp_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
    )
    mcp_client = _build_mcp_client(target)
    fork_res = asyncio.run(
        fork_with_alternative_method(
            settings.checkpoints_db_path,
            thread_id,
            method,
            settings,
            checkpoint_id=checkpoint_id,
            mcp_client=mcp_client,
        )
    )
    _render_snapshot(fork_res.snapshot)


if __name__ == "__main__":
    app()
