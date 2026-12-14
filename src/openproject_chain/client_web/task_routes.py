"""Unified local-code task pages and execution endpoints."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import httpx
from fastapi import FastAPI, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sse_starlette.sse import EventSourceResponse

from openproject_chain.client_web.apply_plan import apply_approved_plan
from openproject_chain.client_web.execution import TaskExecution, TaskExecutor
from openproject_chain.client_web.session_store import (
    ClientSessionStore,
    OpenProjectAccessStatus,
    WorkshopServerClient,
    WorkshopServerError,
    resolve_client_state,
    resolve_effective_api_key,
)
from openproject_chain.client_web.workspace import ParticipantWorkspace
from openproject_chain.config import ClientSettings
from openproject_chain.schemas.api import ClientRunReportRequest, RunStatus, TaskId
from openproject_chain.ui.templating import get_templates

AccessChecker = Callable[..., OpenProjectAccessStatus]

TASK_INFO = {
    "1A": ("MCP-Agent untersuchen", "Beobachte echte MCP-Aufrufe auf dein Projekt."),
    "1B": ("Strukturierte Ausgaben", "Nutze LangChain für Empfehlungen aus Kommentaren."),
    "2A": ("LCEL-Chain", "Verbinde Planungsrunnables mit | und assign()."),
    "2B": ("LangGraph-Routing", "Verbinde Nodes und implementiere eine Korrekturschleife."),
    "2C": ("Freigabe und Checkpoints", "Unterbrich den Graphen für eine Entscheidung."),
}


def _task_id(value: str) -> TaskId:
    normalized = value.upper()
    if normalized not in TASK_INFO:
        raise HTTPException(status_code=404, detail="Unbekannte Aufgabe.")
    return cast(TaskId, normalized)


def _check_result(task_id: TaskId, result: TaskExecution) -> str:
    if result.status != "completed":
        return {
            "running": "Ausführung läuft",
            "error": "Programmierfehler",
            "timeout": "Zeitüberschreitung",
            "aborted": "Abgebrochen",
        }.get(result.status, "In Bearbeitung")
    events = result.events
    final = next(
        (event.get("data") for event in reversed(events) if event.get("kind") == "final_state"),
        None,
    )
    if task_id == "1A":
        agent: Any = next(
            (event.get("data") for event in events if event.get("kind") == "agent_result"),
            {},
        )
        calls = agent.get("tool_calls_log", [])
        has_packages = any(
            call.get("tool_name") == "search_work_packages"
            and isinstance(call.get("result_data"), list)
            and bool(call["result_data"])
            for call in calls
        )
        return (
            "Erfolgreich abgeschlossen"
            if has_packages and not any(call.get("error") for call in calls)
            else "Teilweise korrekt"
        )
    if task_id == "1B":
        if not any(event.get("kind") == "project_context" for event in events):
            return "Teilweise korrekt"
        context: Any = next(
            (event.get("data") for event in events if event.get("kind") == "project_context"),
            {},
        )
        comments = context.get("comments", []) if isinstance(context, dict) else []
        outputs = [
            event.get("data", {}).get("result", {})
            for event in events
            if event.get("kind") == "structured_result"
        ]
        structured_model = any(
            event.get("kind") == "structured_model"
            and {"recommendation", "priority"} <= set(event.get("data", {}).get("fields", []))
            for event in events
        )
        if not comments:
            return "Leerzustand: keine Kommentare"
        if (
            structured_model
            and len(outputs) >= len(comments)
            and all(
                isinstance(item, dict)
                and isinstance(item.get("recommendation"), str)
                and isinstance(item.get("priority"), str)
                for item in outputs
            )
        ):
            return "Erfolgreich abgeschlossen"
        return "Teilweise korrekt"
    if task_id == "2A":
        chain: Any = next(
            (event.get("data") for event in events if event.get("kind") == "chain_structure"),
            {},
        )
        return (
            "Erfolgreich abgeschlossen"
            if isinstance(final, dict)
            and {"method", "question", "plan", "report"} <= final.keys()
            and chain.get("is_lcel_sequence") is True
            and chain.get("step_count", 0) >= 2
            and any(event.get("kind") == "validation" for event in events)
            else "Teilweise korrekt"
        )
    if task_id == "2B":
        routing: Any = next(
            (event.get("data") for event in events if event.get("kind") == "routing_check"), {}
        )
        edges: Any = next(
            (event.get("data") for event in events if event.get("kind") == "graph_edges"), []
        )
        actual_edges = {(edge.get("from"), edge.get("to")) for edge in edges}
        expected_edges = {
            ("__start__", "generate"),
            ("generate", "validate"),
            ("revise", "validate"),
            ("validate", "revise"),
            ("validate", "__end__"),
        }
        return (
            "Erfolgreich abgeschlossen"
            if "validate" in [event.get("data") for event in events if event.get("kind") == "node"]
            and isinstance(final, dict)
            and "valid" in final
            and routing.get("passed") is True
            and expected_edges <= actual_edges
            else "Teilweise korrekt"
        )
    if task_id == "2C":
        if (
            isinstance(final, dict)
            and final.get("approved") is True
            and any(event.get("kind") == "applied_changes" for event in events)
        ):
            return "Erfolgreich abgeschlossen"
        checkpoint: Any = next(
            (event.get("data") for event in events if event.get("kind") == "checkpoint"), {}
        )
        return "Wartet auf Freigabe" if checkpoint.get("interrupts") else "Teilweise korrekt"
    return "Teilweise korrekt"


def register_task_routes(
    app: FastAPI,
    settings: ClientSettings,
    store: ClientSessionStore,
    server: WorkshopServerClient,
    checker: AccessChecker,
    base_context: Callable[..., dict[str, Any]],
) -> None:
    templates = get_templates()
    workspace = ParticipantWorkspace(settings.workspace_dir)
    workspace.initialize()
    executor = TaskExecutor(settings, workspace)
    app.state.workspace = workspace
    app.state.task_executor = executor

    def pending_path(participant_id: int) -> Path:
        return settings.data_dir / f"task_2c_pending_{participant_id}.json"

    async def page(
        request: Request,
        task_id: TaskId,
        error: str | None = None,
        status_code: int = 200,
    ) -> Response:
        session, bootstrap, offline = await resolve_client_state(store, server)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        code, code_hash, modified = workspace.read(task_id)
        result = executor.latest(task_id)
        if executor.is_running(task_id):
            check_status = "Ausführung läuft"
        elif result is not None and result.stale:
            check_status = "In Bearbeitung"
        elif result is not None:
            check_status = _check_result(task_id, result)
        elif code != workspace.starter(task_id):
            check_status = "In Bearbeitung"
        else:
            check_status = "Nicht begonnen"
        pending: dict[str, Any] | None = None
        if task_id == "2C" and pending_path(session.participant_id).exists():
            pending = json.loads(pending_path(session.participant_id).read_text(encoding="utf-8"))
            if pending.get("code_hash") != code_hash:
                pending = None
        help_data: dict[str, Any] = {"hints": [], "solution": None}
        if task_id != "1A" and task_id in bootstrap.unlocked_tasks and not offline:
            with suppress(WorkshopServerError, httpx.HTTPError):
                help_data = await server.get_task_help(session.session_token, task_id)
        return templates.TemplateResponse(
            request,
            "client/task.html",
            {
                **base_context(bootstrap, offline, task_id, session),
                "task_id": task_id,
                "title": TASK_INFO[task_id][0],
                "goal": TASK_INFO[task_id][1],
                "is_unlocked": task_id in bootstrap.unlocked_tasks,
                "relative_path": f"workspace/task_{task_id.lower()}.py",
                "code": code,
                "code_hash": code_hash,
                "modified": datetime.fromtimestamp(modified)
                .astimezone()
                .strftime("%d.%m.%Y %H:%M:%S"),
                "result": result,
                "help_data": help_data,
                "pending": pending,
                "check_status": check_status,
                "error": error,
            },
            status_code=status_code,
        )

    @app.get("/tasks/{task}/code/stream")
    async def code_stream(request: Request, task: str) -> EventSourceResponse:
        task_id = _task_id(task)
        session, bootstrap, _ = await resolve_client_state(store, server)
        if session is None or bootstrap is None or task_id not in bootstrap.unlocked_tasks:
            return EventSourceResponse(iter([]))

        async def watch() -> Any:
            previous = ""
            while not await request.is_disconnected():
                code, code_hash, modified = workspace.read(task_id)
                if code_hash != previous:
                    previous = code_hash
                    yield {
                        "event": "code",
                        "data": json.dumps(
                            {"code": code, "hash": code_hash, "modified": modified},
                            ensure_ascii=False,
                        ),
                    }
                await asyncio.sleep(1)

        return EventSourceResponse(watch(), ping=15)

    @app.get("/tasks/{task}", response_class=HTMLResponse)
    async def task_page(request: Request, task: str) -> Response:
        return await page(request, _task_id(task))

    @app.post("/tasks/{task}/run", response_class=HTMLResponse)
    async def run_task(request: Request, task: str) -> Response:
        task_id = _task_id(task)
        session, bootstrap, offline = await resolve_client_state(store, server)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if task_id not in bootstrap.unlocked_tasks or offline:
            return Response("Aufgabe gesperrt oder Workshop-Server offline.", status_code=403)
        key, _ = resolve_effective_api_key(session, settings)
        if not key:
            return await page(
                request, task_id, "Kein persönlicher OpenProject-API-Key hinterlegt.", 400
            )
        access = checker(
            bootstrap.openproject.base_url,
            key,
            bootstrap.openproject.project_id,
            course_projects=bootstrap.openproject.course_projects,
            required_permissions=("read",),
        )
        if not access.ok:
            return await page(request, task_id, access.message, 400)
        run_id = str(uuid4())
        with suppress(WorkshopServerError, httpx.HTTPError):
            await server.report_run(
                session.session_token,
                ClientRunReportRequest(task_id=task_id, run_id=run_id, status="running"),
            )
        thread_id = f"task2c-{session.participant_id}-{uuid4()}" if task_id == "2C" else None
        try:
            result = await executor.run(
                task_id,
                bootstrap,
                key,
                thread_id=thread_id,
            )
        except RuntimeError as exc:
            return await page(request, task_id, str(exc))
        check = _check_result(task_id, result)
        if task_id == "2C":
            checkpoint = next(
                (event.get("data") for event in result.events if event.get("kind") == "checkpoint"),
                None,
            )
            if isinstance(checkpoint, dict) and checkpoint.get("interrupts"):
                pending_path(session.participant_id).write_text(
                    json.dumps(
                        {
                            "thread_id": thread_id,
                            "code_hash": result.code_hash,
                            "checkpoint_id": checkpoint.get("checkpoint_id"),
                            "values": checkpoint.get("values"),
                            "approved": False,
                            "run_id": run_id,
                        },
                        ensure_ascii=False,
                        default=str,
                    ),
                    encoding="utf-8",
                )
        run_status: RunStatus = (
            "completed" if check == "Erfolgreich abgeschlossen" else "validation_error"
        )
        if result.status in {"error", "timeout", "aborted"}:
            run_status = "aborted"
        if task_id == "2C" and check == "Wartet auf Freigabe":
            run_status = "waiting_hitl"
        with suppress(WorkshopServerError, httpx.HTTPError):
            await server.report_run(
                session.session_token,
                ClientRunReportRequest(
                    task_id=task_id,
                    run_id=run_id,
                    status=run_status,
                    duration_sec=result.duration_sec,
                    summary=check,
                ),
            )
        return RedirectResponse(url=f"/tasks/{task_id.lower()}", status_code=303)

    @app.post("/tasks/2c/decision", response_class=HTMLResponse)
    async def decide_2c(request: Request, decision: str = Form(...)) -> Response:
        session, bootstrap, offline = await resolve_client_state(store, server)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=303)
        if "2C" not in bootstrap.unlocked_tasks or offline:
            return Response(status_code=403)
        path = pending_path(session.participant_id)
        if not path.exists():
            return await page(request, "2C", "Kein pausierter Workflow vorhanden.")
        pending = json.loads(path.read_text(encoding="utf-8"))
        if pending["code_hash"] != workspace.read("2C")[1]:
            return await page(request, "2C", "Code wurde geändert. Bitte Planung neu starten.")
        if decision not in {"approve", "reject"}:
            return Response(status_code=400)
        key, _ = resolve_effective_api_key(session, settings)
        required = ("read", "create", "edit") if decision == "approve" else ("read",)
        access = checker(
            bootstrap.openproject.base_url,
            key,
            bootstrap.openproject.project_id,
            course_projects=bootstrap.openproject.course_projects,
            required_permissions=required,
        )
        if not access.ok:
            return await page(request, "2C", access.message)
        if not pending.get("approved"):
            result = await executor.run(
                "2C",
                bootstrap,
                key,
                thread_id=pending["thread_id"],
                resume_decision=decision == "approve",
            )
            final = next(
                (
                    event.get("data")
                    for event in result.events
                    if event.get("kind") == "final_state"
                ),
                None,
            )
            if result.status != "completed" or not isinstance(final, dict):
                return await page(request, "2C", "Fortsetzung des Workflows fehlgeschlagen.")
            if decision == "reject":
                path.unlink()
                with suppress(WorkshopServerError, httpx.HTTPError):
                    await server.report_run(
                        session.session_token,
                        ClientRunReportRequest(
                            task_id="2C",
                            run_id=pending.get("run_id"),
                            status="aborted",
                            summary="Freigabe abgelehnt",
                        ),
                    )
                return RedirectResponse(url="/tasks/2c", status_code=303)
            if final.get("approved") is not True:
                return await page(request, "2C", "Der Workflow hat keine Freigabe bestätigt.")
            pending["approved"] = True
            path.write_text(json.dumps(pending, ensure_ascii=False), encoding="utf-8")
        values = pending["values"]
        if not isinstance(values, dict) or values.get("valid") is not True:
            return await page(request, "2C", "Nur gültige Projektpläne können übernommen werden.")
        try:
            counts = await apply_approved_plan(
                base_url=bootstrap.openproject.base_url,
                mcp_url=bootstrap.openproject.mcp_url,
                mcp_transport=bootstrap.openproject.mcp_transport,
                api_key=key,
                project_id=bootstrap.openproject.project_id,
                original_context=values["context"],
                plan_data=values["plan"],
                current_date=bootstrap.scenario.current_date,
                remaining_workdays=bootstrap.scenario.remaining_workdays,
                hours_per_workday=bootstrap.scenario.hours_per_workday,
                thread_id=pending["thread_id"],
                audit_path=settings.side_effects_db_path,
            )
        except Exception as exc:
            return await page(request, "2C", str(exc))
        path.unlink()
        latest = executor.latest("2C")
        if latest is not None:
            latest.events.append({"kind": "applied_changes", "data": counts})
            executor.save(latest)
        with suppress(WorkshopServerError, httpx.HTTPError):
            await server.report_run(
                session.session_token,
                ClientRunReportRequest(
                    task_id="2C",
                    run_id=pending.get("run_id"),
                    status="completed",
                    summary="Änderungen bestätigt und angewendet",
                ),
            )
        return RedirectResponse(url="/tasks/2c", status_code=303)

    @app.post("/tasks/{task}/stop")
    async def stop_task(task: str) -> dict[str, bool]:
        session, _bootstrap, _offline = await resolve_client_state(store, server)
        if session is None:
            raise HTTPException(status_code=401, detail="Anmeldung erforderlich.")
        return {"stopped": await executor.stop(_task_id(task))}

    @app.post("/tasks/{task}/reset", response_class=HTMLResponse)
    async def reset_task(request: Request, task: str, confirm: str = Form("")) -> Response:
        task_id = _task_id(task)
        session, bootstrap, offline = await resolve_client_state(store, server)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if task_id == "1A" or task_id not in bootstrap.unlocked_tasks or offline:
            return Response(status_code=403)
        if confirm != "reset":
            return await page(request, task_id, "Zurücksetzen wurde nicht bestätigt.")
        workspace.reset(task_id)
        if task_id == "2C":
            pending_path(session.participant_id).unlink(missing_ok=True)
        return RedirectResponse(url=f"/tasks/{task_id.lower()}", status_code=303)

    @app.post("/tasks/{task}/hint/{number}", response_class=HTMLResponse)
    async def unlock_hint(request: Request, task: str, number: int) -> Response:
        task_id = _task_id(task)
        session, bootstrap, offline = await resolve_client_state(store, server)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=303)
        if task_id == "1A" or task_id not in bootstrap.unlocked_tasks or offline:
            return Response(status_code=403)
        try:
            await server.unlock_task_help(session.session_token, task_id, hint_number=number)
        except (WorkshopServerError, httpx.HTTPError) as exc:
            return await page(request, task_id, str(exc))
        return RedirectResponse(url=f"/tasks/{task_id.lower()}", status_code=303)

    @app.post("/tasks/{task}/solution", response_class=HTMLResponse)
    async def unlock_solution(request: Request, task: str, confirm: str = Form("")) -> Response:
        task_id = _task_id(task)
        session, bootstrap, offline = await resolve_client_state(store, server)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=303)
        if task_id == "1A" or task_id not in bootstrap.unlocked_tasks or offline:
            return Response(status_code=403)
        if confirm != "show":
            return await page(request, task_id, "Musterlösung wurde nicht bestätigt.")
        try:
            await server.unlock_task_help(session.session_token, task_id)
        except (WorkshopServerError, httpx.HTTPError) as exc:
            return await page(request, task_id, str(exc))
        return RedirectResponse(url=f"/tasks/{task_id.lower()}", status_code=303)
