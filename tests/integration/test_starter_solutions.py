"""Solutions use the real installed LangChain and LangGraph APIs without network calls."""

from __future__ import annotations

import json
import runpy
import sqlite3
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

import workshop
from openproject_chain.client_web.workspace import ParticipantWorkspace
from openproject_chain.schemas.api import TASK_IDS

SOLUTIONS = runpy.run_path("server_resources/help.py")["SOLUTIONS"]


def _execute(source: str) -> dict[str, Any]:
    mod = ModuleType("_test_solution_mod")
    sys.modules[mod.__name__] = mod
    try:
        exec(compile(source, "solution.py", "exec"), mod.__dict__)
        return dict(mod.__dict__)
    finally:
        sys.modules.pop(mod.__name__, None)


def test_starters_exist_and_solutions_use_real_library_apis(
    tmp_path: Path, monkeypatch: Any
) -> None:
    workspace = ParticipantWorkspace(tmp_path / "workspace")
    workspace.initialize()
    for tid in TASK_IDS:
        lines = workspace.starter(tid).splitlines()
        assert 15 <= len(lines) <= 50, f"Starter {tid} has unexpected line count {len(lines)}"

    # 1A: create_agent + @tool + get_mcp_tools + emit_trace
    @tool("search_work_packages")
    def fake_search_work_packages() -> list[dict[str, Any]]:
        """Liest Arbeitspakete."""
        return [{"id": 1, "subject": "Exposé"}]

    class ToolFakeChatModel(GenericFakeChatModel):
        def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
            return self

    fake_agent_llm = ToolFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "search_work_packages", "args": {}, "id": "call_1"},
                    ],
                ),
                AIMessage(content="Arbeitspaket 1 ist offen."),
            ]
        )
    )
    traced: list[Any] = []
    monkeypatch.setattr(workshop, "get_llm", lambda: fake_agent_llm)
    monkeypatch.setattr(workshop, "get_mcp_tools", lambda *names: [fake_search_work_packages])
    monkeypatch.setattr(workshop, "emit_trace", lambda msgs: traced.append(msgs))
    scope_1a = _execute(SOLUTIONS["1A"])
    assert isinstance(scope_1a["days_until"], BaseTool)
    assert bool(scope_1a["days_until"].description)
    assert len(traced) == 1
    assert any("Arbeitspaket 1 ist offen." in str(getattr(m, "content", "")) for m in traced[0])

    # 1B: ChatPromptTemplate + with_structured_output(Recommendation) + needs_scope_change
    captured: list[Any] = []
    monkeypatch.setattr(
        workshop.project,
        "get_comments",
        lambda: [SimpleNamespace(work_package_title="WP-04", body="Bitte kürzen")],
    )
    monkeypatch.setattr(workshop, "emit", lambda result, source: captured.append((result, source)))

    class FakeModel:
        def with_structured_output(self, schema: Any) -> Any:
            return RunnableLambda(
                lambda _prompt: schema(
                    recommendation="Prüfen",
                    priority="hoch",
                    needs_scope_change=True,
                )
            )

    monkeypatch.setattr(workshop, "get_llm", lambda: FakeModel())
    _execute(SOLUTIONS["1B"])
    assert captured[0][0].recommendation == "Prüfen"
    assert captured[0][0].priority == "hoch"
    assert captured[0][0].needs_scope_change is True

    # 2A: PlanState with operator.add reducer + validate_node + linear StateGraph
    monkeypatch.setattr(
        workshop.project,
        "get_context",
        lambda: json.dumps({"project_id": 42, "work_packages": [], "comments": []}),
    )
    monkeypatch.setattr(
        workshop,
        "generate_plan",
        lambda state: {"plan": {"work_packages": []}, "history": ["generate: ok"]},
    )
    monkeypatch.setattr(workshop, "check_plan_rules", lambda plan: [])
    graphed: list[Any] = []
    monkeypatch.setattr(workshop, "emit_graph", lambda app, res: graphed.append((app, res)))
    res_2a = _execute(SOLUTIONS["2A"])["result"]
    assert res_2a["valid"] is True
    assert len(res_2a["history"]) >= 2

    # 2B: Cycle + decide + recursion_limit
    monkeypatch.setattr(
        workshop,
        "initial_state",
        lambda: {
            "context": "{}",
            "plan": None,
            "issues": [],
            "valid": False,
            "revisions": 0,
            "history": [],
        },
    )
    monkeypatch.setattr(
        workshop,
        "generate_plan",
        lambda state: {"plan": {"title": "Plan"}, "history": ["generate"]},
    )
    monkeypatch.setattr(
        workshop,
        "validate_node",
        lambda state: {
            "valid": state["revisions"] >= 1,
            "issues": [] if state["revisions"] >= 1 else ["err"],
            "history": ["validate"],
        },
    )
    monkeypatch.setattr(
        workshop,
        "revise_plan",
        lambda state: {"revisions": state["revisions"] + 1, "history": ["revise"]},
    )
    res_2b = _execute(SOLUTIONS["2B"])["result"]
    assert res_2b["valid"] is True
    assert res_2b["revisions"] == 1

    # 2C: interrupt() + SqliteSaver checkpointer + apply_plan_to_openproject
    checkpoint_path = tmp_path / "checkpoint.sqlite"
    saver = SqliteSaver(sqlite3.connect(checkpoint_path, check_same_thread=False))
    monkeypatch.setattr(workshop, "get_checkpointer", lambda: saver)
    monkeypatch.setattr(
        workshop,
        "apply_plan_to_openproject",
        lambda state: {
            "applied_changes": {"created": 1, "updated": 0, "canceled": 0, "skipped": 0},
            "history": ["apply: ok"],
        },
    )
    graph = _execute(SOLUTIONS["2C"])["app"]
    config = {"configurable": {"thread_id": "test-42"}, "recursion_limit": 16}
    paused = graph.invoke(
        {
            "context": "{}",
            "plan": {"title": "P"},
            "issues": [],
            "valid": True,
            "revisions": 0,
            "history": [],
        },
        config=config,
    )
    assert "__interrupt__" in paused
    assert graph.get_state(config).tasks[0].interrupts
    saver.conn.close()

    restarted_saver = SqliteSaver(sqlite3.connect(checkpoint_path, check_same_thread=False))
    monkeypatch.setattr(workshop, "get_checkpointer", lambda: restarted_saver)
    restarted_graph = _execute(SOLUTIONS["2C"])["app"]
    resumed = restarted_graph.invoke(Command(resume=True), config=config)
    assert resumed["approved"] is True
    assert resumed["applied_changes"]["created"] == 1
    restarted_saver.conn.close()
