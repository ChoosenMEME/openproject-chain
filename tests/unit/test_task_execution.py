"""Local participant code is executed in a separate process with version tracking."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from openproject_chain.client_web.execution import TaskExecution, TaskExecutor
from openproject_chain.client_web.task_routes import _check_result
from openproject_chain.client_web.workspace import ParticipantWorkspace
from openproject_chain.config import ClientSettings
from openproject_chain.schemas.api import (
    ClientBootstrapResponse,
    OpenProjectBootstrapConfig,
    ScenarioBootstrapConfig,
)


def _bootstrap() -> ClientBootstrapResponse:
    return ClientBootstrapResponse(
        participant_id=1,
        display_name="Test",
        openproject=OpenProjectBootstrapConfig(
            base_url="https://op.example.com",
            mcp_url="https://op.example.com/mcp",
            project_id=42,
            project_identifier="course-42",
            project_name="Course 42",
        ),
        scenario=ScenarioBootstrapConfig(
            current_date=date(2026, 12, 14),
            remaining_workdays=30,
            hours_per_workday=8,
            max_revisions=4,
            deadline_date=date(2027, 1, 25),
        ),
        unlocked_tasks=["1B"],
    )


def test_task1a_requires_tool_create_agent_packages_and_final_ai() -> None:
    result = TaskExecution(task_id="1A", code_hash="test", status="completed")
    result.events = [
        {
            "kind": "task1a_check",
            "data": {
                "days_until_is_tool": True,
                "days_until_has_description": True,
                "used_create_agent": True,
            },
        },
        {
            "kind": "agent_trace",
            "data": {
                "final_answer": "Zusammenfassung",
                "tool_calls_log": [
                    {"tool_name": "search_work_packages", "result_data": [], "error": None},
                ],
            },
        },
    ]
    assert _check_result("1A", result) == "Teilweise korrekt"

    result.events[1]["data"]["tool_calls_log"][0]["result_data"] = [{"id": 104}]
    assert _check_result("1A", result) == "Erfolgreich abgeschlossen"

    result.events[1]["data"]["tool_calls_log"].append(
        {"tool_name": "list_work_package_comments", "error": "Nicht gefunden"}
    )
    assert _check_result("1A", result) == "Teilweise korrekt"


def test_task1b_2a_2b_validation_rules() -> None:
    # 1B: needs_scope_change, ChatPromptTemplate, source=comment
    r1b = TaskExecution(
        task_id="1B",
        code_hash="h",
        status="completed",
        events=[
            {
                "kind": "task1b_check",
                "data": {"fields_valid": True, "used_chat_prompt_template": True},
            },
            {"kind": "project_context", "data": {"comments": [{"id": 1, "body": "Test"}]}},
            {
                "kind": "structured_result",
                "data": {
                    "source": {"id": 1, "body": "Test"},
                    "result": {
                        "recommendation": "Prüfen",
                        "priority": "hoch",
                        "needs_scope_change": True,
                    },
                },
            },
        ],
    )
    assert _check_result("1B", r1b) == "Erfolgreich abgeschlossen"

    # 2A: Annotated[..., operator.add], linear graph, >=2 history entries
    r2a = TaskExecution(
        task_id="2A",
        code_hash="h",
        status="completed",
        events=[
            {"kind": "task2a_check", "data": {"has_add_reducer": True, "is_linear": True}},
            {
                "kind": "final_state",
                "data": {"plan": {"work_packages": []}, "valid": True, "history": ["g", "v"]},
            },
        ],
    )
    assert _check_result("2A", r2a) == "Erfolgreich abgeschlossen"

    # 2B: cycle + conditional edge + routing check + revisions <= 4
    r2b = TaskExecution(
        task_id="2B",
        code_hash="h",
        status="completed",
        events=[
            {"kind": "routing_check", "data": {"passed": True}},
            {
                "kind": "graph_edges",
                "data": [
                    {"from": "__start__", "to": "generate", "conditional": False},
                    {"from": "generate", "to": "validate", "conditional": False},
                    {"from": "revise", "to": "validate", "conditional": False},
                    {"from": "validate", "to": "revise", "conditional": True},
                    {"from": "validate", "to": "__end__", "conditional": True},
                ],
            },
            {"kind": "final_state", "data": {"valid": True, "revisions": 1}},
        ],
    )
    assert _check_result("2B", r2b) == "Erfolgreich abgeschlossen"


@pytest.mark.asyncio
async def test_real_subprocess_output_error_timeout_and_stale_result(tmp_path: Path) -> None:
    settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        workspace_dir=tmp_path / "workspace",
    )
    workspace = ParticipantWorkspace(settings.workspace_dir)
    workspace.initialize()
    executor = TaskExecutor(settings, workspace)
    source = workspace.file("1B")
    source.write_text("print('real output')\n", encoding="utf-8")
    result = await executor.run("1B", _bootstrap(), "personal-key")
    assert result.status == "completed"
    assert "real output" in result.stdout
    assert "personal-key" not in result.stdout + result.stderr
    assert executor.latest("1B").duration_sec > 0  # type: ignore[union-attr]

    source.write_text("print(\n", encoding="utf-8")
    assert executor.latest("1B").stale  # type: ignore[union-attr]
    syntax = await executor.run("1B", _bootstrap(), "personal-key")
    assert syntax.status == "error"
    assert "SyntaxError" in syntax.stderr

    source.write_text("import time\ntime.sleep(3)\n", encoding="utf-8")
    timeout = await executor.run("1B", _bootstrap(), "personal-key", timeout_sec=0.1)
    assert timeout.status == "timeout"


@pytest.mark.asyncio
async def test_parallel_start_is_rejected_and_run_can_be_stopped(tmp_path: Path) -> None:
    settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        workspace_dir=tmp_path / "workspace",
    )
    workspace = ParticipantWorkspace(settings.workspace_dir)
    workspace.initialize()
    workspace.file("2A").write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
    executor = TaskExecutor(settings, workspace)
    first = asyncio.create_task(executor.run("2A", _bootstrap(), "personal-key"))
    for _ in range(100):
        if "2A" in executor._running:
            break
        await asyncio.sleep(0.01)
    with pytest.raises(RuntimeError, match="bereits ausgeführt"):
        await executor.run("2A", _bootstrap(), "personal-key")
    assert await executor.stop("2A")
    assert (await first).status == "aborted"


@pytest.mark.asyncio
async def test_checkpoint_survives_worker_restart(tmp_path: Path) -> None:
    settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        workspace_dir=tmp_path / "workspace",
    )
    workspace = ParticipantWorkspace(settings.workspace_dir)
    workspace.initialize()
    workspace.file("2C").write_text(
        """from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from langgraph.types import interrupt
import workshop

class State(TypedDict, total=False):
    value: int
    approved: bool

def approve(state):
    return {"approved": interrupt("Freigeben?")}

graph = StateGraph(State)
graph.add_node("approve", approve)
graph.add_edge(START, "approve")
graph.add_edge("approve", END)
app = graph.compile(checkpointer=workshop.get_checkpointer())
workshop.initial_state = lambda: {"value": 42}
""",
        encoding="utf-8",
    )
    first = await TaskExecutor(settings, workspace).run(
        "2C", _bootstrap(), "personal-key", thread_id="restart-test"
    )
    assert first.status == "completed"
    checkpoint = next(event["data"] for event in first.events if event["kind"] == "checkpoint")
    assert checkpoint["interrupts"]
    assert checkpoint["values"]["value"] == 42

    resumed = await TaskExecutor(settings, workspace).run(
        "2C", _bootstrap(), "personal-key", thread_id="restart-test", resume_decision=True
    )
    assert resumed.status == "completed"
    final = next(event["data"] for event in resumed.events if event["kind"] == "final_state")
    assert final["approved"] is True


def _make_1b_result(comments: list[dict[str, Any]], outputs: list[dict[str, Any]]) -> TaskExecution:
    return TaskExecution(
        task_id="1B",
        code_hash="h",
        status="completed",
        events=[
            {
                "kind": "task1b_check",
                "data": {"fields_valid": True, "used_chat_prompt_template": True},
            },
            {"kind": "project_context", "data": {"comments": comments}},
            *[{"kind": "structured_result", "data": item} for item in outputs],
        ],
    )


def _rec_payload(comment_id: Any, *, source_override: Any = ...) -> dict[str, Any]:
    source = (
        {"id": comment_id, "body": f"Kommentar {comment_id}"}
        if source_override is ...
        else source_override
    )
    return {
        "source": source,
        "result": {
            "recommendation": "Prüfen",
            "priority": "hoch",
            "needs_scope_change": True,
        },
    }


def test_task1b_validation_rejects_missing_duplicate_unknown_and_invalid_sources() -> None:
    comments = [{"id": 10, "body": "A"}, {"id": 20, "body": "B"}]

    # Valid: each comment evaluated exactly once
    valid = _make_1b_result(comments, [_rec_payload(10), _rec_payload(20)])
    assert _check_result("1B", valid) == "Erfolgreich abgeschlossen"

    # Empty project comments -> empty state
    empty = _make_1b_result([], [])
    assert _check_result("1B", empty) == "Leerzustand: keine Kommentare"

    # Empty project comments with unexpected output -> rejected
    empty_with_output = _make_1b_result([], [_rec_payload(10)])
    assert _check_result("1B", empty_with_output) == "Teilweise korrekt"

    # Missing comment ID
    missing = _make_1b_result(comments, [_rec_payload(10)])
    assert _check_result("1B", missing) == "Teilweise korrekt"

    # Duplicate comment ID (same total count as comments, missing 20)
    duplicate_same_len = _make_1b_result(comments, [_rec_payload(10), _rec_payload(10)])
    assert _check_result("1B", duplicate_same_len) == "Teilweise korrekt"

    # Duplicate comment ID (all IDs present plus an extra duplicate)
    duplicate_extra = _make_1b_result(
        comments, [_rec_payload(10), _rec_payload(20), _rec_payload(10)]
    )
    assert _check_result("1B", duplicate_extra) == "Teilweise korrekt"

    # Unknown comment ID
    unknown = _make_1b_result(comments, [_rec_payload(10), _rec_payload(999)])
    assert _check_result("1B", unknown) == "Teilweise korrekt"

    # Missing or invalid source objects
    for bad_source in (None, "raw-string", {"body": "no-id"}, {"id": True, "body": "bool-id"}):
        invalid_src = _make_1b_result(
            comments, [_rec_payload(10), _rec_payload(20, source_override=bad_source)]
        )
        assert _check_result("1B", invalid_src) == "Teilweise korrekt"


def test_generate_plan_uses_single_llm_call_and_respects_timeout_default(
    monkeypatch: Any,
) -> None:
    import json

    import workshop

    settings = ClientSettings(_env_file=None)  # type: ignore[call-arg]
    assert settings.task_timeout_sec == 300.0

    calls = 0

    def _fake_structured(schema: Any, prompt: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        assert "WP-05, WP-06 und WP-07" in prompt
        return {
            "selected_method": {
                "method_name": "Dokumentenanalyse",
                "rationale": "Ohne Interviews machbar",
                "data_source": "Verwaltungsdokumente",
            },
            "adjusted_research_question": "Wie lassen sich Dokumente analysieren?",
            "rationale": "Kompakt",
            "work_packages": [
                {
                    "ref_id": "WP-10",
                    "title": "Abgabe",
                    "work_package_type": "Milestone",
                    "action": "keep",
                    "effort_days": 0.0,
                    "depends_on": [],
                    "phase": "writing_submission",
                }
            ],
        }

    monkeypatch.setattr(workshop, "_structured", _fake_structured)
    out = workshop.generate_plan(
        {
            "context": json.dumps(
                {
                    "project_id": 42,
                    "project_name": "Test",
                    "work_packages": [
                        {
                            "id": 1,
                            "ref_id": "WP-01",
                            "title": "Thema",
                            "status": "Closed",
                            "is_closed": True,
                            "work_package_type": "Task",
                            "estimated_hours": 40.0,
                        }
                    ],
                    "comments": [],
                }
            )
        }
    )
    assert calls == 1
    assert out["method"]["method_name"] == "Dokumentenanalyse"
    assert out["question"] == "Wie lassen sich Dokumente analysieren?"

    from openproject_chain.schemas.feedback import ProjectContext

    summary = workshop._compact_context_summary(
        ProjectContext.model_validate(
            {
                "project_id": 42,
                "project_name": "Test",
                "work_packages": [
                    {
                        "id": 1,
                        "ref_id": "WP-01",
                        "title": "Thema",
                        "status": "Closed",
                        "is_closed": True,
                        "work_package_type": "Task",
                        "estimated_hours": 40.0,
                    }
                ],
                "comments": [],
            }
        )
    )
    assert "effort_days=5.0 AT" in summary
    assert "openproject_id=1" in summary
    assert "depends_on=[]" in summary
    assert "40.0h" not in summary


def test_mark_stale_due_to_reset_persists_across_latest_calls(tmp_path: Path) -> None:
    settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        workspace_dir=tmp_path / "workspace",
    )
    workspace = ParticipantWorkspace(settings.workspace_dir)
    workspace.initialize()
    executor = TaskExecutor(settings, workspace)
    code_hash = workspace.read("2C")[1]
    executor.save(TaskExecution(task_id="2C", code_hash=code_hash, status="completed"))
    assert executor.latest("2C") is not None
    assert executor.latest("2C").stale is False  # type: ignore[union-attr]

    executor.mark_stale_due_to_reset("2C")
    assert executor.latest("2C").stale is True  # type: ignore[union-attr]

    fresh_executor = TaskExecutor(settings, workspace)
    assert fresh_executor.latest("2C").stale is True  # type: ignore[union-attr]


def test_worker_formats_exception_group_summary() -> None:
    from openproject_chain.client_web.worker import _format_exception_summary

    nested = ExceptionGroup(
        "unhandled errors in a TaskGroup",
        [ExceptionGroup("sub", [RuntimeError("MCP-Verbindung fehlgeschlagen")])],
    )
    summary = _format_exception_summary(nested)
    assert "RuntimeError: MCP-Verbindung fehlgeschlagen" in summary
    assert "+---" not in summary


@pytest.mark.asyncio
async def test_2c_resume_error_reports_root_cause_not_box_border(tmp_path: Path) -> None:
    settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        workspace_dir=tmp_path / "workspace",
        workshop_server_url="http://127.0.0.1:9",
    )
    workspace = ParticipantWorkspace(settings.workspace_dir)
    workspace.initialize()
    workspace.file("2C").write_text(
        """from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from langgraph.types import interrupt
import workshop

class State(TypedDict, total=False):
    approved: bool

def approve(state):
    return {"approved": interrupt("Freigeben?")}

def apply_step(state):
    raise ExceptionGroup("TaskGroup", [RuntimeError("Echte Ursache sichtbar")])

graph = StateGraph(State)
graph.add_node("approve", approve)
graph.add_node("apply", apply_step)
graph.add_edge(START, "approve")
graph.add_edge("approve", "apply")
graph.add_edge("apply", END)
app = graph.compile(checkpointer=workshop.get_checkpointer())
workshop.initial_state = lambda: {}
""",
        encoding="utf-8",
    )
    executor = TaskExecutor(settings, workspace)
    first = await executor.run("2C", _bootstrap(), "personal-key", thread_id="err-test")
    assert first.status == "completed"

    resumed = await executor.run(
        "2C", _bootstrap(), "personal-key", thread_id="err-test", resume_decision=True
    )
    assert resumed.status == "error"
    err_events = [e for e in resumed.events if e["kind"] == "error"]
    assert err_events
    assert "RuntimeError: Echte Ursache sichtbar" in err_events[-1]["data"]["message"]
    assert "ERROR_SUMMARY: RuntimeError: Echte Ursache sichtbar" in resumed.stderr


def test_2c_approval_preview_renders_in_client_task_page(tmp_path: Path) -> None:
    import json

    from fastapi.testclient import TestClient

    from openproject_chain.client_web.app import create_client_app
    from openproject_chain.client_web.session_store import ClientSessionStore, LocalClientSession
    from openproject_chain.domain.plan_validator import validate_project_plan
    from tests.unit.test_plan_validator import _scenario_context, _valid_plan

    settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        workspace_dir=tmp_path / "workspace",
        workshop_server_url="http://127.0.0.1:9",
    )
    boot = _bootstrap().model_copy(update={"unlocked_tasks": ["1A", "1B", "2A", "2B", "2C"]})
    store = ClientSessionStore(settings)
    store.save_session(
        LocalClientSession(
            participant_id=1,
            display_name="Test",
            session_token="tok",
            openproject=boot.openproject,
            scenario=boot.scenario,
            openproject_api_key="personal-key",
        )
    )
    store.save_state_cache(boot)
    context = _scenario_context()
    plan = _valid_plan()
    report = validate_project_plan(plan, context, date(2026, 12, 14), 30)
    workspace = ParticipantWorkspace(settings.workspace_dir)
    workspace.initialize()
    pending_file = settings.data_dir / "task_2c_pending_1.json"
    pending_file.write_text(
        json.dumps(
            {
                "thread_id": "t-2c",
                "code_hash": workspace.read("2C")[1],
                "checkpoint_id": "cp-1",
                "interrupt_payloads": [{"question": "Planänderungen jetzt freigeben?"}],
                "values": {
                    "context": context.model_dump(mode="json"),
                    "plan": plan.model_dump(mode="json"),
                    "report": report.model_dump(mode="json"),
                    "valid": True,
                    "revisions": 1,
                    "history": ["generate", "validate"],
                },
                "approved": False,
                "created_at": "2026-12-14T12:00:00+00:00",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_client_app(settings)
    with TestClient(app) as client:
        resp = client.get("/tasks/2C")
    assert resp.status_code == 200
    assert "Planänderungen jetzt freigeben?" in resp.text
    assert "Systematische Dokumenten- und Prozessanalyse" in resp.text
    assert "Aufwand (Vorher &rarr; Nachher)" in resp.text
