"""Focused tests for the four-task workshop."""

from __future__ import annotations

import runpy
from typing import Any

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

import workshop
from openproject_chain.schemas.api import TASK_IDS
from openproject_chain.schemas.feedback import CommentSummary
from workshop import simple


def test_active_tasks_and_help() -> None:
    assert TASK_IDS == ("1A", "1B", "2B", "2C")
    help_data = runpy.run_path("server_resources/help.py")
    assert set(help_data["HINTS"]) == set(TASK_IDS)
    assert set(help_data["SOLUTIONS"]) == set(TASK_IDS)
    for code in help_data["SOLUTIONS"].values():
        compile(code, "<solution>", "exec")


def test_proposal_validation() -> None:
    assert simple.check({"title": "", "description": ""})
    assert not simple.check(
        {"title": "Quellenübersicht", "description": "Fünf Quellen zusammenfassen."}
    )


def test_correction_and_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        simple.project,
        "get_comments",
        lambda: [
            CommentSummary(
                id=1,
                work_package_id=2,
                body="Eigenes Arbeitspaket: Erstelle eine Quellenübersicht.",
            )
        ],
    )
    monkeypatch.setattr(
        simple,
        "_structured",
        lambda schema, prompt: {
            "title": "Quellenübersicht",
            "description": "Fünf Quellen zusammenfassen.",
        },
    )
    solutions = runpy.run_path("server_resources/help.py")["SOLUTIONS"]
    scope: dict[str, Any] = {}
    exec(compile(solutions["2B"], "<solution>", "exec"), scope)
    assert scope["result"]["valid"] is True
    assert scope["result"]["revisions"] == 1

    monkeypatch.setattr(workshop, "get_checkpointer", MemorySaver)
    applied: list[bool] = []

    def fake_apply(state: simple.State) -> simple.State:
        applied.append(state["approved"])
        return {"created_id": 42}

    monkeypatch.setattr(simple, "apply", fake_apply)
    scope = {}
    exec(compile(solutions["2C"], "<solution>", "exec"), scope)
    graph = scope["app"]
    for approved in (False, True):
        config = {"configurable": {"thread_id": str(approved)}}
        paused = graph.invoke(simple.initial_state(), config=config)
        assert "__interrupt__" in paused
        assert applied == []
        result = graph.invoke(Command(resume=approved), config=config)
        assert result["approved"] is approved
    assert applied == [True]


def test_apply_without_approval_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WORKSHOP_ALLOW_APPLY", raising=False)
    with pytest.raises(PermissionError):
        simple.apply({"approved": True})
