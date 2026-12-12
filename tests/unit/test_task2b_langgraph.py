"""Unit tests for Task 2B LangGraph StateGraph, HITL, escalation, and side-effect guard."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import Runnable, RunnableLambda

from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.domain.side_effect_guard import SideEffectGuard, extract_marker
from openproject_chain.schemas.feedback import ProjectContext, WorkPackageSummary
from openproject_chain.schemas.planning import (
    AlternativeMethodChoice,
    PlannedWorkPackage,
    ProjectPlan,
)
from openproject_chain.workflows.task2a_linear_planning import (
    AdjustedResearchQuestion,
    ConstraintsAnalysis,
)
from openproject_chain.workflows.task2b_langgraph import resume_planning_run, start_planning_run


@dataclass
class _FakeTextContent:
    text: str


@dataclass
class _FakeCallToolResult:
    content: list[_FakeTextContent]
    isError: bool = False
    structuredContent: Any = None


class _RecordingMCPSession:
    def __init__(self) -> None:
        self.write_calls: list[tuple[str, dict[str, Any]]] = []
        self._next_id = 500

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> _FakeCallToolResult:
        if name == "list_statuses":
            payload: dict[str, Any] = {
                "_embedded": {
                    "elements": [
                        {"id": 1, "name": "New", "isClosed": False},
                        {"id": 3, "name": "Closed", "isClosed": True},
                    ]
                }
            }
        elif name == "search_work_packages":
            payload = {
                "total": 2,
                "_embedded": {
                    "elements": [
                        {
                            "id": 103,
                            "subject": "[WP-03] Exposé erstellen & einreichen",
                            "estimatedTime": "PT40H",
                            "_embedded": {"status": {"name": "Closed", "isClosed": True}},
                        },
                        {
                            "id": 104,
                            "subject": "[WP-04] Vertiefte Literaturanalyse & Theorie",
                            "estimatedTime": "PT40H",
                            "_embedded": {"status": {"name": "In progress", "isClosed": False}},
                        },
                    ]
                },
            }
        elif name in {"list_work_package_relations", "list_work_package_comments"}:
            payload = {"_embedded": {"elements": []}}
        else:
            self.write_calls.append((name, arguments))
            self._next_id += 1
            payload = {"id": self._next_id, **arguments}
        return _FakeCallToolResult(content=[_FakeTextContent(text=json.dumps(payload))])


def _make_context() -> ProjectContext:
    return ProjectContext(
        project_id=42,
        project_name="Bachelorarbeit",
        work_packages=[
            WorkPackageSummary(
                id=103,
                ref_id="WP-03",
                title="[WP-03] Exposé erstellen & einreichen",
                status="Closed",
                is_closed=True,
                estimated_hours=40.0,
            ),
            WorkPackageSummary(
                id=104,
                ref_id="WP-04",
                title="[WP-04] Vertiefte Literaturanalyse & Theorie",
                status="In progress",
                is_closed=False,
                estimated_hours=40.0,
            ),
            WorkPackageSummary(
                id=105,
                ref_id="WP-05",
                title="Entwicklung Interviewleitfaden",
                status="New",
                is_closed=False,
                estimated_hours=32.0,
            ),
            WorkPackageSummary(
                id=106,
                ref_id="WP-06",
                title="Durchführung Experteninterviews",
                status="New",
                is_closed=False,
                estimated_hours=48.0,
            ),
            WorkPackageSummary(
                id=107,
                ref_id="WP-07",
                title="Transkription & Inhaltsanalyse",
                status="New",
                is_closed=False,
                estimated_hours=48.0,
            ),
        ],
    )


def _make_plan(*, effort_wp07: float, method_name: str = "Dokumentenanalyse") -> ProjectPlan:
    return ProjectPlan(
        selected_method=AlternativeMethodChoice(
            method_name=method_name,
            rationale="Unabhaengig von Interviewterminen",
            data_source="Kommunale Satzungen und EU AI Act",
            risks=["Dokumentenverfuegbarkeit"],
        ),
        adjusted_research_question="Wie reguliert der EU AI Act kommunale KI-Verfahren?",
        work_packages=[
            PlannedWorkPackage(
                ref_id="WP-03",
                openproject_id=103,
                title="[WP-03] Exposé erstellen & einreichen",
                action="keep",
                effort_days=5.0,
                phase="foundation",
            ),
            PlannedWorkPackage(
                ref_id="WP-04",
                openproject_id=104,
                title="Vertiefte Literaturanalyse & EU AI Act",
                action="update",
                effort_days=6.0,
                depends_on=["WP-03"],
                phase="literature",
            ),
            PlannedWorkPackage(
                ref_id="WP-05",
                openproject_id=105,
                title="Kriterienraster Dokumentenanalyse",
                action="update",
                effort_days=4.0,
                depends_on=["WP-04"],
                phase="methodology",
            ),
            PlannedWorkPackage(
                ref_id="WP-06",
                openproject_id=106,
                title="Durchführung Experteninterviews",
                action="cancel",
                effort_days=0.0,
                phase="data_collection_analysis",
            ),
            PlannedWorkPackage(
                ref_id="WP-07",
                openproject_id=107,
                title="Korpusanalyse kommunaler KI-Dokumente",
                action="update",
                effort_days=effort_wp07,
                depends_on=["WP-05"],
                phase="data_collection_analysis",
            ),
            PlannedWorkPackage(
                ref_id="WP-11",
                title="DSGVO- und Ethik-Checkliste",
                description="Pruefung von Datenschutzanforderungen.",
                action="create",
                effort_days=2.0,
                depends_on=["WP-05"],
                phase="methodology",
            ),
            PlannedWorkPackage(
                ref_id="WP-08",
                title="Diskussion & Grenzen",
                action="keep",
                effort_days=5.0,
                depends_on=["WP-07", "WP-11"],
                phase="discussion",
            ),
            PlannedWorkPackage(
                ref_id="WP-09",
                title="Endredaktion",
                action="keep",
                effort_days=3.0,
                depends_on=["WP-08"],
                phase="writing_submission",
            ),
            PlannedWorkPackage(
                ref_id="WP-10",
                title="Finale Abgabe Bachelorarbeit",
                work_package_type="Milestone",
                action="keep",
                effort_days=0.0,
                depends_on=["WP-09"],
                phase="writing_submission",
            ),
        ],
    )


def _static_llms(
    plan_fn: Any,
) -> tuple[Runnable[Any, Any], Runnable[Any, Any], Runnable[Any, Any], Runnable[Any, Any]]:
    c_llm: Runnable[Any, Any] = RunnableLambda(
        lambda _p: ConstraintsAnalysis(
            deadline_date="2026-12-11",
            remaining_workdays=30,
            closed_work_package_refs=["WP-03"],
            blocked_methodology="Qualitative Interviews",
        )
    )
    m_llm: Runnable[Any, Any] = RunnableLambda(
        lambda _p: AlternativeMethodChoice(
            method_name="Dokumentenanalyse",
            rationale="Unabhaengig",
            data_source="Satzungen",
            risks=["Verfuegbarkeit"],
        )
    )
    r_llm: Runnable[Any, Any] = RunnableLambda(
        lambda _p: AdjustedResearchQuestion(
            research_question="Wie reguliert der EU AI Act kommunale KI-Verfahren?"
        )
    )
    p_llm: Runnable[Any, Any] = RunnableLambda(plan_fn)
    return c_llm, m_llm, r_llm, p_llm


async def test_task2b_revision_loop_hitl_live_write_and_no_secrets_in_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_API_KEY", "sk-secret-must-not-appear-in-state")
    settings = ClientSettings()

    fake_session = _RecordingMCPSession()

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_RecordingMCPSession]:
        yield fake_session

    mcp_client = OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "op-secret-must-not-appear-in-state",
        assigned_project_id=42,
        session_factory=_factory,
    )

    plan_calls = {"count": 0}

    def _plan_fn(_pv: Any) -> ProjectPlan:
        plan_calls["count"] += 1
        # 1st attempt is invalid (36 AT), 2nd attempt (after prepare_revision) is valid (29 AT)
        if plan_calls["count"] == 1:
            return _make_plan(effort_wp07=16.0)
        return _make_plan(effort_wp07=9.0)

    c_llm, m_llm, r_llm, p_llm = _static_llms(_plan_fn)

    snap1 = await start_planning_run(
        mcp_client,
        42,
        settings,
        thread_id="thread-2b-live",
        execution_mode="live_write",
        initial_context=_make_context(),
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )

    assert snap1.status == "interrupted"
    assert snap1.interrupt_payload is not None
    assert snap1.interrupt_payload["type"] == "human_approval"
    assert snap1.state["revision_count"] == 1
    assert len(snap1.state["revision_history"]) == 2
    assert len(snap1.state["openproject_diff"]) > 0

    # Ensure zero secrets or API keys exist anywhere in persisted checkpoints.sqlite
    raw_bytes = settings.checkpoints_db_path.read_bytes()
    assert b"op-secret-must-not-appear-in-state" not in raw_bytes
    assert b"sk-secret-must-not-appear-in-state" not in raw_bytes

    # Request changes -> regenerates plan -> pauses at human_approval again
    snap2 = await resume_planning_run(
        mcp_client,
        settings,
        thread_id="thread-2b-live",
        decision={"action": "request_changes", "feedback": "Bitte 1 AT mehr Puffer."},
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )
    assert snap2.status == "interrupted"
    assert snap2.interrupt_payload is not None
    assert snap2.interrupt_payload["type"] == "human_approval"

    # Approve -> executes apply_to_openproject in live_write mode with anti-duplicate marker
    snap3 = await resume_planning_run(
        mcp_client,
        settings,
        thread_id="thread-2b-live",
        decision={"action": "approve"},
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )
    assert snap3.status == "completed"
    summary = snap3.state["applied_changes_summary"]
    assert summary["mode"] == "live_write"
    assert summary["created"] == 1
    assert summary["updated"] == 3
    assert summary["canceled"] == 1

    create_call = next(
        args for name, args in fake_session.write_calls if name == "create_work_package"
    )
    assert extract_marker(create_call["description"]) is not None

    guard = SideEffectGuard(settings.side_effects_db_path)
    assert len(guard.list_mutations("thread-2b-live")) == 5


async def test_task2b_escalation_and_abort(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENPROJECT_API_KEY", "secret-client-op-token")
    settings = ClientSettings()

    c_llm, m_llm, r_llm, p_llm = _static_llms(lambda _pv: _make_plan(effort_wp07=20.0))

    snap1 = await start_planning_run(
        None,
        42,
        settings,
        thread_id="thread-esc",
        max_revisions=1,
        initial_context=_make_context(),
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )
    assert snap1.status == "interrupted"
    assert snap1.interrupt_payload is not None
    assert snap1.interrupt_payload["type"] == "human_escalation"
    assert snap1.state["revision_count"] == 1

    # Change method via escalation -> forced_method is honored, still invalid -> escalates again
    snap2 = await resume_planning_run(
        None,
        settings,
        thread_id="thread-esc",
        decision={"action": "change_method", "forced_method": "Vergleichende Fallstudie"},
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )
    assert snap2.status == "interrupted"
    assert snap2.state["selected_method"]["method_name"] == "Vergleichende Fallstudie"

    # Abort ends cleanly
    snap3 = await resume_planning_run(
        None,
        settings,
        thread_id="thread-esc",
        decision={"action": "abort"},
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )
    assert snap3.status == "completed"
    assert snap3.state["approval_status"] == "abort"
    # Verify checkpoints.sqlite is readable and never persists API keys
    with sqlite3.connect(settings.checkpoints_db_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
    assert count >= 1
    assert "api_key" not in snap3.state
    assert "secret-client-op-token" not in str(snap3.state)
    raw_db_bytes = settings.checkpoints_db_path.read_bytes()
    assert b"secret-client-op-token" not in raw_db_bytes
