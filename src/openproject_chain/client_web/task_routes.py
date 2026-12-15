"""Unified local-code task pages and execution endpoints."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import httpx
from fastapi import FastAPI, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sse_starlette.sse import EventSourceResponse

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
    "1A": (
        "LangChain Agent & @tool",
        "Definiere ein eigenes @tool und verbinde es mit OpenProject-MCP-Tools.",
    ),
    "1B": (
        "Prompt-Pipeline & Pydantic",
        "Nutze ChatPromptTemplate und with_structured_output() für Kommentare.",
    ),
    "2A": (
        "LangGraph State & Node",
        "Verwende einen State mit Reducer und baue einen linearen StateGraph.",
    ),
    "2B": (
        "LangGraph Zyklus & Limit",
        "Steuere eine Korrekturschleife mit decide() und recursion_limit.",
    ),
    "2C": (
        "Interrupt & Checkpointer",
        "Pausiere den Graphen per interrupt() und setze ihn nach Freigabe fort.",
    ),
}

TASK_DETAILS: dict[TaskId, dict[str, Any]] = {
    "1A": {
        "summary": (
            "Du baust deinen ersten LangChain-Agenten mit create_agent(). Die Datumsberechnung "
            "in days_until(deadline_iso), die MCP-Tools (get_mcp_tools) und der PROMPT sind in "
            "workspace/task_1a.py bereits fertig vorbereitet."
        ),
        "steps": [
            (
                "Ergänze @tool und einen klaren Docstring (inkl. Datumsformat YYYY-MM-DD) "
                "über days_until."
            ),
            (
                "Erstelle den Agenten mit create_agent(model=get_llm(), "
                "tools=[*mcp_tools, days_until], system_prompt=...)."
            ),
            'Starte den Agenten mit agent.invoke({"messages": [("user", PROMPT)]}).',
        ],
        "checks": [
            "days_until ist als LangChain-BaseTool mit nicht-leerer description registriert.",
            "create_agent wurde verwendet und liefert eine finale AIMessage.",
            (
                "Mindestens ein OpenProject-MCP-Aufruf (search_work_packages) war ohne "
                "Tool-Fehler erfolgreich."
            ),
        ],
        "mode_note": "Strikt lesend – in OpenProject werden keine Daten verändert.",
    },
    "1B": {
        "summary": (
            "Du wertest Betreuerkommentare strukturiert mit ChatPromptTemplate und einem "
            "Pydantic-Schema aus. Die Kommentarschleife über project.get_comments() sowie "
            "recommendation und priority sind bereits vorgegeben."
        ),
        "steps": [
            (
                "Ergänze im Modell Recommendation das Feld needs_scope_change: bool "
                "mit Field(description=...)."
            ),
            (
                "Erstelle prompt = ChatPromptTemplate.from_messages([...]) (inkl. Hinweis auf "
                "scherzhafte Kommentare ohne Handlungsbedarf)."
            ),
            (
                "Verbinde prompt | get_llm().with_structured_output(Recommendation) und rufe "
                "chain.invoke(...) in der Schleife auf."
            ),
        ],
        "checks": [
            (
                "Recommendation enthält recommendation (str), priority (hoch/mittel/niedrig) "
                "und needs_scope_change (bool)."
            ),
            "ChatPromptTemplate wurde verwendet.",
            (
                "Jeder vorhandene Kommentar wird genau einmal mit gültiger Quelle "
                "(source=comment) ausgewertet."
            ),
        ],
        "mode_note": "Strikt lesend – in OpenProject werden keine Daten verändert.",
    },
    "2A": {
        "summary": (
            "Einstieg in LangGraph ohne Schleife: Nach einer Planänderungs-Eskalation "
            "(Interviews fallen weg) erzeugt generate_plan einen Entwurf, den deine eigene "
            "Node validate_node deterministisch prüft. PlanState (inkl. operator.add-Reducer) "
            "und check_plan_rules() sind vorgegeben."
        ),
        "steps": [
            (
                'Gib in validate_node(state) das State-Delta mit "issues", "valid" und '
                '"history" (als Liste) zurück.'
            ),
            (
                'Erstelle StateGraph(PlanState) und registriere die Nodes "generate" '
                '(generate_plan) und "validate" (validate_node).'
            ),
            (
                'Verbinde START -> "generate" -> "validate" -> END und kompiliere zu '
                "app = graph.compile()."
            ),
        ],
        "checks": [
            (
                "PlanState.history nutzt Annotated[..., operator.add] und enthält mindestens "
                "2 Verlaufseinträge."
            ),
            "Der Graph ist linear (ohne Zyklus) und führt generate -> validate aus.",
            "Im Endzustand sind plan (nicht leer) und valid (bool) vorhanden.",
        ],
        "mode_note": "Strikt lesend – in OpenProject werden keine Daten verändert.",
    },
    "2B": {
        "summary": (
            "Erweitere den linearen Graphen um eine bedingte Korrekturschleife: Bei "
            "Validierungsfehlern überarbeitet revise_plan den Entwurf so lange, bis er gültig "
            "ist oder 4 Revisionen erreicht sind."
        ),
        "steps": [
            (
                'Implementiere decide(state): gib END zurück, wenn state["valid"] True oder '
                'state["revisions"] >= 4; sonst "revise".'
            ),
            (
                'Registriere die Node "revise" (revise_plan) und die Rückkante '
                '"revise" -> "validate".'
            ),
            (
                'Ergänze add_conditional_edges("validate", decide, ["revise", END]) und starte '
                'mit config={"recursion_limit": 12}.'
            ),
        ],
        "checks": [
            ("Unit-Check auf decide(state) für valid=True, revisions=4 und revisions=1 besteht."),
            (
                "Der Graph enthält den Zyklus revise -> validate und die Conditional Edge "
                "ab validate."
            ),
            "Keine GraphRecursionError und revisions <= 4 im Endzustand.",
        ],
        "mode_note": "Strikt lesend – in OpenProject werden keine Daten verändert.",
    },
    "2C": {
        "summary": (
            "Human-in-the-Loop mit LangGraph: Bevor ein gültiger Plan in OpenProject geschrieben "
            "wird, pausiert der Graph an approval_node per interrupt(). Nach deiner Freigabe in "
            "der Oberfläche setzt der Runner den gespeicherten Checkpoint fort."
        ),
        "steps": [
            (
                'Pausiere in approval_node(state) mit decision = interrupt({"question": ..., '
                '"plan": state["plan"]}).'
            ),
            'Gib {"approved": bool(decision), "history": [...]} zurück.',
            "Kompiliere den Graphen zwingend mit checkpointer=get_checkpointer() zu app.",
        ],
        "checks": [
            (
                "Phase 1 pausiert sauber am Checkpoint (__interrupt__) und zeigt die geplanten "
                "Änderungen zur Prüfung."
            ),
            (
                "Phase 2 setzt nach ausdrücklicher Freigabe in der Oberfläche mit "
                "Command(resume=True) fort."
            ),
            (
                "apply_plan_to_openproject prüft Projektstand und Berechtigungen erneut und "
                "übernimmt die Änderungen."
            ),
        ],
        "mode_note": (
            "Schreibt erst nach deiner ausdrücklichen Freigabe in der Oberfläche nach OpenProject."
        ),
    },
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
        t1a: Any = next(
            (event.get("data") for event in events if event.get("kind") == "task1a_check"),
            {},
        )
        trace: Any = next(
            (event.get("data") for event in events if event.get("kind") == "agent_trace"),
            {},
        )
        mcp_calls = [
            event.get("data", {}) for event in events if event.get("kind") == "mcp_tool_call"
        ]
        trace_calls = trace.get("tool_calls_log", []) if isinstance(trace, dict) else []
        calls = mcp_calls or trace_calls
        has_packages = any(
            call.get("tool_name") == "search_work_packages"
            and not call.get("error")
            and isinstance(call.get("result_data"), list)
            and bool(call["result_data"])
            for call in calls
        )
        no_errors = not any(call.get("error") for call in calls)
        has_final_ai = isinstance(trace, dict) and bool(
            str(trace.get("final_answer") or "").strip()
        )
        tools_ok = (
            isinstance(t1a, dict)
            and bool(t1a.get("days_until_is_tool"))
            and bool(t1a.get("days_until_has_description"))
            and bool(t1a.get("used_create_agent"))
        )
        return (
            "Erfolgreich abgeschlossen"
            if tools_ok and has_packages and no_errors and has_final_ai
            else "Teilweise korrekt"
        )
    if task_id == "1B":
        t1b: Any = next(
            (event.get("data") for event in events if event.get("kind") == "task1b_check"),
            {},
        )
        if not any(event.get("kind") == "project_context" for event in events):
            return "Teilweise korrekt"
        context: Any = next(
            (event.get("data") for event in events if event.get("kind") == "project_context"),
            {},
        )
        comments = context.get("comments", []) if isinstance(context, dict) else []
        if not isinstance(comments, list):
            return "Teilweise korrekt"
        outputs = [
            event.get("data", {}) for event in events if event.get("kind") == "structured_result"
        ]
        if not comments:
            return "Leerzustand: keine Kommentare" if not outputs else "Teilweise korrekt"
        expected_ids: list[int] = []
        for comment in comments:
            if not isinstance(comment, dict):
                return "Teilweise korrekt"
            comment_id = comment.get("id")
            if not isinstance(comment_id, int) or isinstance(comment_id, bool):
                return "Teilweise korrekt"
            expected_ids.append(comment_id)
        expected_id_set = set(expected_ids)
        if len(expected_id_set) != len(expected_ids):
            return "Teilweise korrekt"
        if not (
            isinstance(t1b, dict)
            and bool(t1b.get("fields_valid"))
            and bool(t1b.get("used_chat_prompt_template"))
        ):
            return "Teilweise korrekt"
        seen_ids: list[int] = []
        for item in outputs:
            if not isinstance(item, dict):
                return "Teilweise korrekt"
            source = item.get("source")
            if not isinstance(source, dict):
                return "Teilweise korrekt"
            source_id = source.get("id")
            if not isinstance(source_id, int) or isinstance(source_id, bool):
                return "Teilweise korrekt"
            res = item.get("result")
            if not (
                isinstance(res, dict)
                and isinstance(res.get("recommendation"), str)
                and res.get("priority") in {"hoch", "mittel", "niedrig"}
                and isinstance(res.get("needs_scope_change"), bool)
            ):
                return "Teilweise korrekt"
            seen_ids.append(source_id)
        if len(seen_ids) != len(set(seen_ids)) or set(seen_ids) != expected_id_set:
            return "Teilweise korrekt"
        return "Erfolgreich abgeschlossen"
    if task_id == "2A":
        t2a: Any = next(
            (event.get("data") for event in events if event.get("kind") == "task2a_check"),
            {},
        )
        return (
            "Erfolgreich abgeschlossen"
            if isinstance(t2a, dict)
            and bool(t2a.get("has_add_reducer"))
            and bool(t2a.get("is_linear"))
            and isinstance(final, dict)
            and len(final.get("history", [])) >= 2
            and bool(final.get("plan"))
            and isinstance(final.get("valid"), bool)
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
        has_conditional = any(
            edge.get("from") == "validate" and bool(edge.get("conditional")) for edge in edges
        )
        return (
            "Erfolgreich abgeschlossen"
            if isinstance(final, dict)
            and "valid" in final
            and int(final.get("revisions", 0)) <= 4
            and routing.get("passed") is True
            and expected_edges <= actual_edges
            and has_conditional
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

    def _extract_error_detail(result: Any) -> str:
        events = getattr(result, "events", None) or []
        for event in reversed(events):
            if isinstance(event, dict) and event.get("kind") == "error":
                data = event.get("data")
                if isinstance(data, dict) and str(data.get("message") or "").strip():
                    return str(data["message"]).strip()
        stderr = str(getattr(result, "stderr", "") or "").strip()
        if not stderr:
            return ""
        lines = [line.strip() for line in stderr.splitlines() if line.strip()]
        for line in reversed(lines):
            if line.startswith("ERROR_SUMMARY:"):
                return line.removeprefix("ERROR_SUMMARY:").strip()
        for line in reversed(lines):
            if not set(line) <= set("+-| "):
                return line
        return lines[-1]

    def _build_2c_approval_preview(pending: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(pending, dict):
            return None
        values = pending.get("values")
        if not isinstance(values, dict):
            return None
        plan = values.get("plan") if isinstance(values.get("plan"), dict) else None
        if plan is None:
            return None

        payloads = pending.get("interrupt_payloads") or []
        question = "Planänderungen prüfen und Freigabe erteilen?"
        if isinstance(payloads, list) and payloads:
            first = payloads[0]
            if isinstance(first, dict) and first.get("question"):
                question = str(first["question"])
            elif isinstance(first, str) and first.strip():
                question = first.strip()

        raw_context = values.get("context")
        context_dict: dict[str, Any] = raw_context if isinstance(raw_context, dict) else {}
        orig_wps = context_dict.get("work_packages") or []
        by_op_id: dict[int, dict[str, Any]] = {}
        by_ref_id: dict[str, dict[str, Any]] = {}
        op_id_to_ref: dict[int, str] = {}
        for wp in orig_wps:
            if not isinstance(wp, dict):
                continue
            op_id = wp.get("id")
            ref_id = wp.get("ref_id")
            if isinstance(op_id, int):
                by_op_id[op_id] = wp
                if isinstance(ref_id, str) and ref_id:
                    op_id_to_ref[op_id] = ref_id
            if isinstance(ref_id, str) and ref_id:
                by_ref_id[ref_id] = wp

        raw_report = values.get("report")
        report: dict[str, Any] = raw_report if isinstance(raw_report, dict) else {}
        raw_schedule_map = report.get("calculated_schedule")
        schedule_map: dict[str, Any] = (
            raw_schedule_map if isinstance(raw_schedule_map, dict) else {}
        )
        action_labels = {
            "create": "Neu erstellen",
            "update": "Anpassen",
            "cancel": "Abbrechen",
            "keep": "Beibehalten",
        }
        counts = {"create": 0, "update": 0, "cancel": 0, "keep": 0}
        changes: list[dict[str, Any]] = []
        unchanged: list[dict[str, Any]] = []

        for item in plan.get("work_packages") or []:
            if not isinstance(item, dict):
                continue
            action = str(item.get("action") or "keep")
            if action in counts:
                counts[action] += 1
            ref_id = str(item.get("ref_id") or "")
            op_id = item.get("openproject_id")
            orig = (
                by_op_id.get(op_id)
                if isinstance(op_id, int) and op_id in by_op_id
                else by_ref_id.get(ref_id)
            )
            raw_schedule = schedule_map.get(ref_id)
            schedule: dict[str, Any] = raw_schedule if isinstance(raw_schedule, dict) else {}
            if action == "keep":
                unchanged_status = (
                    orig.get("status") if isinstance(orig, dict) else None
                ) or "Unverändert"
                unchanged.append(
                    {
                        "ref_id": ref_id,
                        "openproject_id": op_id,
                        "title": item.get("title"),
                        "effort_days": item.get("effort_days"),
                        "status": unchanged_status,
                    }
                )
                continue

            old_effort = None
            if isinstance(orig, dict) and orig.get("estimated_hours") is not None:
                old_effort = round(float(orig["estimated_hours"]) / 8.0, 2)
            old_deps = []
            if isinstance(orig, dict) and isinstance(orig.get("depends_on_ids"), list):
                old_deps = [
                    op_id_to_ref.get(dep_id, f"#{dep_id}")
                    for dep_id in orig["depends_on_ids"]
                    if isinstance(dep_id, int)
                ]
            old_status = orig.get("status") if isinstance(orig, dict) else None
            if action == "cancel":
                new_status: str | None = "Abgebrochen"
            elif action == "create":
                new_status = "Neu"
            else:
                new_status = old_status
            changes.append(
                {
                    "ref_id": ref_id,
                    "openproject_id": op_id,
                    "title": item.get("title"),
                    "action": action,
                    "action_label": action_labels.get(action, action),
                    "work_package_type": item.get("work_package_type") or "Task",
                    "description": item.get("description") or "",
                    "old_title": orig.get("title") if isinstance(orig, dict) else None,
                    "old_effort_days": old_effort,
                    "new_effort_days": item.get("effort_days"),
                    "old_status": old_status,
                    "new_status": new_status,
                    "old_depends_on": old_deps,
                    "new_depends_on": item.get("depends_on") or [],
                    "old_start_date": orig.get("start_date") if isinstance(orig, dict) else None,
                    "old_due_date": orig.get("due_date") if isinstance(orig, dict) else None,
                    "new_start_date": schedule.get("start_date"),
                    "new_due_date": schedule.get("due_date"),
                }
            )

        raw_method = plan.get("selected_method")
        if isinstance(raw_method, dict):
            method_name = raw_method.get("method_name")
            method_rationale = raw_method.get("rationale")
            data_source = raw_method.get("data_source")
        elif isinstance(raw_method, str):
            method_name = raw_method
            method_rationale = None
            data_source = None
        else:
            method_name = None
            method_rationale = None
            data_source = None

        return {
            "question": question,
            "method_name": method_name,
            "method_rationale": method_rationale,
            "data_source": data_source,
            "adjusted_research_question": plan.get("adjusted_research_question"),
            "plan_rationale": plan.get("rationale"),
            "valid": bool(values.get("valid")),
            "revisions": values.get("revisions", 0),
            "history": values.get("history") or [],
            "metrics": {
                "total_effort_days": report.get("total_effort_days"),
                "critical_path_days": report.get("critical_path_days"),
                "buffer_days": report.get("buffer_days"),
                "deadline_date": report.get("deadline_date"),
            },
            "counts": counts,
            "changes": changes,
            "unchanged": unchanged,
        }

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
            elif pending.get("stale_due_to_reset"):
                pending = None
                if error is None:
                    error = (
                        "Das OpenProject-Projekt wurde zurückgesetzt. Der gespeicherte "
                        "Checkpoint ist veraltet – bitte Planung neu starten."
                    )
            elif not offline:
                with suppress(WorkshopServerError, httpx.HTTPError):
                    latest_reset = await server.get_project_reset_status(session.session_token)
                    if (
                        latest_reset is not None
                        and latest_reset.status == "completed"
                        and latest_reset.resolved_at
                        and latest_reset.resolved_at > str(pending.get("created_at") or "")
                    ):
                        pending["stale_due_to_reset"] = True
                        pending_path(session.participant_id).write_text(
                            json.dumps(pending, ensure_ascii=False), encoding="utf-8"
                        )
                        pending = None
                        if error is None:
                            error = (
                                "Das OpenProject-Projekt wurde zurückgesetzt. Der gespeicherte "
                                "Checkpoint ist veraltet – bitte Planung neu starten."
                            )
        help_data: dict[str, Any] = {
            "hints": [],
            "solution": None,
            "total_hints": 4,
            "unlocked_count": 0,
        }
        if task_id in bootstrap.unlocked_tasks and not offline:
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
                "task_details": TASK_DETAILS[task_id],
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
                "approval_preview": _build_2c_approval_preview(pending)
                if task_id == "2C"
                else None,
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
        access = await asyncio.to_thread(
            checker,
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
            return await page(request, task_id, str(exc), status_code=status.HTTP_409_CONFLICT)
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
                            "interrupt_payloads": checkpoint.get("interrupt_payloads") or [],
                            "approved": False,
                            "run_id": run_id,
                            "created_at": datetime.now(UTC).isoformat(),
                        },
                        ensure_ascii=False,
                        default=str,
                    ),
                    encoding="utf-8",
                )
            else:
                pending_path(session.participant_id).unlink(missing_ok=True)
        run_status: RunStatus = (
            "completed" if check == "Erfolgreich abgeschlossen" else "validation_error"
        )
        if result.status in {"error", "timeout", "aborted"}:
            run_status = "aborted"
        if task_id == "2C" and check == "Wartet auf Freigabe":
            run_status = "waiting_hitl"
        final_ev = next(
            (
                event.get("data")
                for event in reversed(result.events)
                if event.get("kind") == "final_state"
            ),
            None,
        )
        val_ev = next(
            (
                event.get("data")
                for event in reversed(result.events)
                if event.get("kind") == "validation"
            ),
            None,
        )
        selected_method = None
        if isinstance(final_ev, dict):
            method_obj = final_ev.get("method")
            if isinstance(method_obj, dict) and isinstance(method_obj.get("method_name"), str):
                selected_method = method_obj["method_name"]
            elif isinstance(final_ev.get("plan"), dict):
                plan_method = final_ev["plan"].get("selected_method")
                if isinstance(plan_method, dict) and isinstance(
                    plan_method.get("method_name"), str
                ):
                    selected_method = plan_method["method_name"]
        with suppress(WorkshopServerError, httpx.HTTPError):
            await server.report_run(
                session.session_token,
                ClientRunReportRequest(
                    task_id=task_id,
                    run_id=run_id,
                    status=run_status,
                    is_valid=final_ev.get("valid") if isinstance(final_ev, dict) else None,
                    selected_method=selected_method,
                    total_effort_days=(
                        val_ev.get("total_effort_days") if isinstance(val_ev, dict) else None
                    ),
                    buffer_days=val_ev.get("buffer_days") if isinstance(val_ev, dict) else None,
                    duration_sec=result.duration_sec,
                    revision_count=(
                        final_ev.get("revisions") if isinstance(final_ev, dict) else None
                    ),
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
        if pending.get("stale_due_to_reset"):
            return await page(
                request,
                "2C",
                "Das OpenProject-Projekt wurde zurückgesetzt. Der gespeicherte "
                "Checkpoint ist veraltet – bitte Planung neu starten.",
                409,
            )
        with suppress(WorkshopServerError, httpx.HTTPError):
            latest_reset = await server.get_project_reset_status(session.session_token)
            if (
                latest_reset is not None
                and latest_reset.status == "completed"
                and latest_reset.resolved_at
                and latest_reset.resolved_at > str(pending.get("created_at") or "")
            ):
                pending["stale_due_to_reset"] = True
                path.write_text(json.dumps(pending, ensure_ascii=False), encoding="utf-8")
                return await page(
                    request,
                    "2C",
                    "Das OpenProject-Projekt wurde zurückgesetzt. Der gespeicherte "
                    "Checkpoint ist veraltet – bitte Planung neu starten.",
                    409,
                )
        if pending["code_hash"] != workspace.read("2C")[1]:
            return await page(request, "2C", "Code wurde geändert. Bitte Planung neu starten.")
        if decision not in {"approve", "reject"}:
            return Response(status_code=400)
        key, _ = resolve_effective_api_key(session, settings)
        required = ("read", "create", "edit") if decision == "approve" else ("read",)
        access = await asyncio.to_thread(
            checker,
            bootstrap.openproject.base_url,
            key,
            bootstrap.openproject.project_id,
            course_projects=bootstrap.openproject.course_projects,
            required_permissions=required,
        )
        if not access.ok:
            return await page(request, "2C", access.message)
        if not pending.get("approved"):
            values = pending.get("values")
            if decision == "approve" and (
                not isinstance(values, dict) or values.get("valid") is not True
            ):
                return await page(
                    request, "2C", "Nur gültige Projektpläne können übernommen werden."
                )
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
                detail = _extract_error_detail(result)
                msg = (
                    f"Fortsetzung des Workflows fehlgeschlagen: {detail}"
                    if detail
                    else "Fortsetzung des Workflows fehlgeschlagen."
                )
                return await page(request, "2C", msg)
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
            applied = next(
                (
                    event.get("data")
                    for event in result.events
                    if event.get("kind") == "applied_changes"
                ),
                None,
            )
            if not isinstance(applied, dict):
                return await page(
                    request,
                    "2C",
                    "Die Node 'apply' (apply_plan_to_openproject) wurde nicht ausgeführt. "
                    "Bitte Graph-Verdrahtung prüfen.",
                )
        path.unlink(missing_ok=True)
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
        if task_id not in bootstrap.unlocked_tasks or offline:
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
        if task_id not in bootstrap.unlocked_tasks or offline:
            return Response(status_code=403)
        if number not in (1, 2, 3, 4):
            return await page(request, task_id, "Unbekannter Tipp.", 404)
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
        if task_id not in bootstrap.unlocked_tasks or offline:
            return Response(status_code=403)
        if confirm != "show":
            return await page(request, task_id, "Musterlösung wurde nicht bestätigt.")
        try:
            await server.unlock_task_help(session.session_token, task_id)
        except (WorkshopServerError, httpx.HTTPError) as exc:
            return await page(request, task_id, str(exc))
        return RedirectResponse(url=f"/tasks/{task_id.lower()}", status_code=303)
