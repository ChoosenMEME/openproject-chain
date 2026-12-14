"""Local participant code is executed in a separate process with version tracking."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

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
