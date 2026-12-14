"""Solutions use the real installed LangChain and LangGraph syntax without network calls."""

from __future__ import annotations

import runpy
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

import workshop
from openproject_chain.client_web.workspace import ParticipantWorkspace

SOLUTIONS = runpy.run_path("server_resources/help.py")["SOLUTIONS"]


def _execute(source: str) -> dict[str, Any]:
    scope: dict[str, Any] = {"__name__": "__main__"}
    exec(compile(source, "solution.py", "exec"), scope)
    return scope


def test_starters_exist_and_solutions_use_real_library_apis(
    tmp_path: Path, monkeypatch: Any
) -> None:
    workspace = ParticipantWorkspace(tmp_path / "workspace")
    workspace.initialize()
    assert 15 <= len(workspace.starter("1B").splitlines()) <= 35
    assert 15 <= len(workspace.starter("2A").splitlines()) <= 35
    assert 15 <= len(workspace.starter("2B").splitlines()) <= 35

    captured: list[Any] = []
    monkeypatch.setattr(workshop.project, "get_comments", lambda: [SimpleNamespace(body="Test")])
    monkeypatch.setattr(workshop, "emit", lambda result, source: captured.append((result, source)))

    class FakeModel:
        def with_structured_output(self, schema: Any) -> Any:
            return SimpleNamespace(
                invoke=lambda _prompt: schema(recommendation="Prüfen", priority="hoch")
            )

    monkeypatch.setattr(workshop, "llm", FakeModel())
    _execute(SOLUTIONS["1B"])
    assert captured[0][0].recommendation == "Prüfen"

    monkeypatch.setattr(workshop.project, "get_context", lambda: {"project_id": 42})
    monkeypatch.setattr(workshop, "choose_method", RunnableLambda(lambda state: "Methode"))
    monkeypatch.setattr(workshop, "create_question", RunnableLambda(lambda state: "Frage"))
    monkeypatch.setattr(workshop, "create_plan", RunnableLambda(lambda state: "Plan"))
    monkeypatch.setattr(workshop, "validate_plan", RunnableLambda(lambda state: "Bericht"))
    chain_result = _execute(SOLUTIONS["2A"])["result"]
    assert [chain_result[key] for key in ("method", "question", "plan", "report")] == [
        "Methode",
        "Frage",
        "Plan",
        "Bericht",
    ]

    monkeypatch.setattr(workshop, "initial_state", lambda: {"revisions": 0})
    monkeypatch.setattr(
        workshop, "generate", lambda state: {"valid": False, "plan": {"title": "Plan"}}
    )
    monkeypatch.setattr(workshop, "validate", lambda state: {"valid": state["revisions"] >= 1})
    monkeypatch.setattr(workshop, "revise", lambda state: {"revisions": state["revisions"] + 1})
    graph_result = _execute(SOLUTIONS["2B"])["result"]
    assert graph_result["valid"] is True
    assert graph_result["revisions"] == 1

    checkpoint_path = tmp_path / "checkpoint.sqlite"
    saver = SqliteSaver(sqlite3.connect(checkpoint_path, check_same_thread=False))
    monkeypatch.setattr(workshop, "checkpointer", saver)
    graph = _execute(SOLUTIONS["2C"])["app"]
    config = {"configurable": {"thread_id": "test-42"}}
    paused = graph.invoke({"revisions": 0}, config=config)
    assert "__interrupt__" in paused
    assert graph.get_state(config).tasks[0].interrupts
    saver.conn.close()

    restarted_saver = SqliteSaver(sqlite3.connect(checkpoint_path, check_same_thread=False))
    monkeypatch.setattr(workshop, "checkpointer", restarted_saver)
    restarted_graph = _execute(SOLUTIONS["2C"])["app"]
    resumed = restarted_graph.invoke(Command(resume=True), config=config)
    assert resumed["approved"] is True
    restarted_saver.conn.close()
