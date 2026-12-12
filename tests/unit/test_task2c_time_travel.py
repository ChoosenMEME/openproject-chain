"""Unit tests for Task 2C checkpointing, restart resume, Replay, Fork, and 8-criteria compare."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import Runnable, RunnableLambda

from openproject_chain.config import ClientSettings
from openproject_chain.domain.plan_validator import validate_project_plan
from openproject_chain.schemas.planning import AlternativeMethodChoice, ProjectPlan
from openproject_chain.workflows.task2b_langgraph import resume_planning_run, start_planning_run
from openproject_chain.workflows.task2c_time_travel import (
    ScientificSuitabilityEvaluation,
    compare_plans_eight_criteria,
    fork_with_alternative_method,
    list_checkpoints,
    replay_from_checkpoint,
)
from tests.unit.test_task2b_langgraph import (
    _make_context,
    _make_plan,
    _RecordingMCPSession,
    _static_llms,
)


async def test_task2c_restart_persistence_replay_and_fork(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLIENT_DATA_DIR", str(tmp_path))
    settings = ClientSettings()

    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient

    fake_session = _RecordingMCPSession()

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_RecordingMCPSession]:
        yield fake_session

    mcp_client = OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "tok",
        assigned_project_id=42,
        session_factory=_factory,
    )

    c_llm, m_llm, r_llm, p_llm = _static_llms(lambda _pv: _make_plan(effort_wp07=9.0))

    # 1. Start run in live_write mode -> pauses at human_approval interrupt
    snap_paused = await start_planning_run(
        mcp_client,
        42,
        settings,
        thread_id="thread-2c",
        execution_mode="live_write",
        initial_context=_make_context(),
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )
    assert snap_paused.status == "interrupted"

    # 2. Simulate container restart: resume purely from persisted checkpoints.sqlite
    snap_resumed = await resume_planning_run(
        mcp_client,
        settings,
        thread_id="thread-2c",
        decision={"action": "approve"},
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )
    assert snap_resumed.status == "completed"
    writes_after_live = len(fake_session.write_calls)
    assert writes_after_live == 5

    # 3. Inspect checkpoint history
    history = await list_checkpoints(
        settings.checkpoints_db_path, "thread-2c", client_settings=settings
    )
    assert len(history) >= 6
    constraints_ckpt = next(h for h in history if h.last_node == "analyze_constraints")

    # 4. Replay from analyze_constraints: MUST enforce dry_run and perform ZERO MCP writes
    replay_comp = await replay_from_checkpoint(
        settings.checkpoints_db_path,
        "thread-2c",
        constraints_ckpt.checkpoint_id,
        settings,
        mcp_client=mcp_client,
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        plan_llm=p_llm,
    )
    assert replay_comp.replayed_snapshot.state["execution_mode"] == "dry_run"
    assert len(fake_session.write_calls) == writes_after_live  # no duplicate writes!
    assert replay_comp.plans_match is True

    # 5. Fork with an alternative method at analyze_constraints (dry_run)
    def _fork_plan_fn(_pv: Any) -> ProjectPlan:
        return _make_plan(effort_wp07=7.0, method_name="Quantitative Prozessdatenanalyse")

    fork_m_llm: Runnable[Any, Any] = RunnableLambda(
        lambda _p: AlternativeMethodChoice(
            method_name="Quantitative Prozessdatenanalyse",
            rationale="Nutzung vorhandener Verwaltungs-Logs",
            data_source="Kommunale Vorgangsstatistiken",
            risks=["Datenqualitaet"],
        )
    )
    fork_p_llm: Runnable[Any, Any] = RunnableLambda(_fork_plan_fn)

    fork_res = await fork_with_alternative_method(
        settings.checkpoints_db_path,
        "thread-2c",
        "Quantitative Prozessdatenanalyse",
        settings,
        checkpoint_id=constraints_ckpt.checkpoint_id,
        mcp_client=mcp_client,
        constraints_llm=c_llm,
        method_llm=fork_m_llm,
        rq_llm=r_llm,
        plan_llm=fork_p_llm,
    )
    assert (
        fork_res.snapshot.state["selected_method"]["method_name"]
        == "Quantitative Prozessdatenanalyse"
    )
    assert fork_res.snapshot.state["execution_mode"] == "dry_run"
    assert len(fake_session.write_calls) == writes_after_live  # still zero new writes!

    # Original checkpoint remains completely untouched
    history_after = await list_checkpoints(
        settings.checkpoints_db_path, "thread-2c", client_settings=settings
    )
    orig_ckpt_after = next(
        h for h in history_after if h.checkpoint_id == constraints_ckpt.checkpoint_id
    )
    assert orig_ckpt_after.selected_method_name == ""

    # 6. 8-criteria comparison
    ctx = _make_context()
    plan_a = ProjectPlan.model_validate(snap_resumed.state["current_plan"])
    report_a = validate_project_plan(plan_a, ctx)
    plan_b = ProjectPlan.model_validate(fork_res.snapshot.state["current_plan"])
    report_b = validate_project_plan(plan_b, ctx)

    eval_llm: Runnable[Any, Any] = RunnableLambda(
        lambda _p: ScientificSuitabilityEvaluation(
            plan_a_assessment="Hohe qualitative Tiefe bei Rechts- und Satzungsanalyse.",
            plan_b_assessment="Hohe empirische Objektivitaet durch Prozessdaten.",
            recommendation="Fork bietet +2 AT mehr Puffer bei klarer Datenbasis.",
        )
    )
    comparison = compare_plans_eight_criteria(
        plan_a,
        report_a,
        plan_b,
        report_b,
        evaluator_llm=eval_llm,
    )
    assert len(comparison.rows) == 8
    assert [row.criterion for row in comparison.rows] == [
        "Forschungsmethode",
        "Forschungsfrage",
        "Datengrundlage",
        "Arbeitspakete",
        "Arbeitsaufwand",
        "Zeitlicher Puffer",
        "Wissenschaftliche Eignung",
        "Fachliche Risiken",
    ]
    assert "Fork" in comparison.recommendation
