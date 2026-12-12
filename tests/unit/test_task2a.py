"""Unit tests for Task 2A linear 7-stage planning, CLI config priority, and exit code 2."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import Runnable, RunnableLambda
from typer.testing import CliRunner

from openproject_chain.cli import app as cli_app
from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.schemas.feedback import (
    FeedbackAnalysisResult,
    FeedbackValidationReport,
    ProjectContext,
)
from openproject_chain.schemas.planning import (
    AlternativeMethodChoice,
    PlannedWorkPackage,
    ProjectPlan,
)
from openproject_chain.workflows.artifacts import resolve_openproject_target, save_run_artifact
from openproject_chain.workflows.task1a_mcp_agent import Task1AResult, TokenUsage
from openproject_chain.workflows.task1b_feedback_chain import Task1BResult
from openproject_chain.workflows.task2a_linear_planning import (
    TASK2A_STAGES,
    AdjustedResearchQuestion,
    ConstraintsAnalysis,
    PlanValidationError,
    run_task2a,
)


@dataclass
class _FakeTextContent:
    text: str


@dataclass
class _FakeCallToolResult:
    content: list[_FakeTextContent]
    isError: bool = False
    structuredContent: Any = None


class _FakeMCPSession:
    async def call_tool(self, name: str, _arguments: dict[str, Any]) -> _FakeCallToolResult:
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
        else:
            payload = {"_embedded": {"elements": []}}
        return _FakeCallToolResult(content=[_FakeTextContent(text=json.dumps(payload))])


def _make_plan(*, excessive_effort: bool = False) -> ProjectPlan:
    return ProjectPlan(
        selected_method=AlternativeMethodChoice(
            method_name="Systematische Dokumentenanalyse",
            rationale="Unabhaengig von Interviewpartnern",
            data_source="Kommunale Satzungen und EU AI Act",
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
                title="Kriterienraster Dokumentenanalyse",
                action="update",
                effort_days=4.0,
                depends_on=["WP-04"],
                phase="methodology",
            ),
            PlannedWorkPackage(
                ref_id="WP-06",
                title="Experteninterviews",
                action="cancel",
                effort_days=0.0,
                phase="data_collection_analysis",
            ),
            PlannedWorkPackage(
                ref_id="WP-07",
                title="Dokumentenkorpus auswerten",
                action="update",
                effort_days=15.0 if excessive_effort else 10.0,
                depends_on=["WP-05"],
                phase="data_collection_analysis",
            ),
            PlannedWorkPackage(
                ref_id="WP-08",
                title="Diskussion & Grenzen",
                action="keep",
                effort_days=5.0,
                depends_on=["WP-07"],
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


async def test_run_task2a_valid_and_controlled_abort(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLIENT_DATA_DIR", str(tmp_path))
    settings = ClientSettings()

    fake_session = _FakeMCPSession()

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_FakeMCPSession]:
        yield fake_session

    mcp_client = OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "tok",
        assigned_project_id=42,
        session_factory=_factory,
    )

    c_llm: Runnable[Any, Any] = RunnableLambda(
        lambda _p: ConstraintsAnalysis(
            deadline_date="2026-12-11",
            remaining_workdays=30,
            closed_work_package_refs=["WP-03"],
            blocked_methodology="Qualitative Interviews",
        )
    )
    m_llm: Runnable[Any, Any] = RunnableLambda(lambda _p: _make_plan().selected_method)
    r_llm: Runnable[Any, Any] = RunnableLambda(
        lambda _p: AdjustedResearchQuestion(
            research_question="Wie reguliert der EU AI Act kommunale KI-Verfahren?"
        )
    )
    d_llm: Runnable[Any, Any] = RunnableLambda(lambda _p: _make_plan(excessive_effort=False))

    ok_res = await run_task2a(
        mcp_client,
        42,
        settings,
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        draft_plan_llm=d_llm,
        refined_plan_llm=d_llm,
    )
    assert ok_res.stage_history == list(TASK2A_STAGES)
    assert ok_res.validation_report.is_valid is True
    assert ok_res.artifact_path is not None

    bad_llm: Runnable[Any, Any] = RunnableLambda(lambda _p: _make_plan(excessive_effort=True))
    with pytest.raises(PlanValidationError) as exc_info:
        await run_task2a(
            mcp_client,
            42,
            settings,
            constraints_llm=c_llm,
            method_llm=m_llm,
            rq_llm=r_llm,
            draft_plan_llm=bad_llm,
            refined_plan_llm=bad_llm,
        )

    err = exc_info.value
    assert err.result.stage_history == list(TASK2A_STAGES)
    assert err.validation_report.is_valid is False
    assert err.validation_report.buffer_days == -3.0
    assert err.result.artifact_path is not None
    assert Path(err.result.artifact_path).is_file()


def test_resolve_openproject_target_priority(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLIENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENPROJECT_BASE_URL", "https://env.example.com")
    monkeypatch.setenv("OPENPROJECT_CLIENT_API_KEY", "env-key")
    monkeypatch.setenv("OPENPROJECT_PROJECT_ID", "11")

    settings = ClientSettings()
    # Env fallback works when no session file and no CLI flags exist
    env_target = resolve_openproject_target(settings)
    assert env_target.mcp_url == "https://env.example.com/mcp"
    assert env_target.api_key == "env-key"
    assert env_target.project_id == 11

    # client_session.json overrides Env
    settings.session_file_path.write_text(
        json.dumps(
            {
                "openproject": {
                    "mcp_url": "https://session.example.com/mcp",
                    "api_key": "session-key",
                    "project_id": 22,
                    "mcp_transport": "sse",
                },
                "scenario": {"current_date": "2026-11-02"},
            }
        ),
        encoding="utf-8",
    )
    session_target = resolve_openproject_target(settings)
    assert session_target.mcp_url == "https://session.example.com/mcp"
    assert session_target.api_key == "session-key"
    assert session_target.project_id == 22
    assert session_target.transport == "sse"

    # CLI flags override client_session.json
    cli_target = resolve_openproject_target(
        settings,
        project_id="99",
        mcp_url="https://cli.example.com/mcp",
        api_key="cli-key",
        current_date=date(2026, 11, 3),
    )
    assert cli_target.mcp_url == "https://cli.example.com/mcp"
    assert cli_target.api_key == "cli-key"
    assert cli_target.project_id == 99
    assert cli_target.current_date == date(2026, 11, 3)


def test_cli_task2a_exit_code_2_and_compare_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLIENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENPROJECT_BASE_URL", "https://op.example.com")
    monkeypatch.setenv("OPENPROJECT_CLIENT_API_KEY", "tok")
    monkeypatch.setenv("OPENPROJECT_PROJECT_ID", "42")

    runner = CliRunner()

    # Save 1A and 1B artifacts and verify compare-1a-1b CLI output
    settings = ClientSettings()
    res_1a = Task1AResult(
        project_id=42,
        model="gpt-4o",
        raw_text="Freitext",
        token_usage=TokenUsage(total_tokens=42),
        duration_sec=0.5,
        created_at="2026-12-12T12:00:00Z",
    )
    res_1b = Task1BResult(
        project_id=42,
        context=ProjectContext(project_id=42),
        analysis=FeedbackAnalysisResult(summary="Ok", proposals=[]),
        validation_report=FeedbackValidationReport(is_valid=True),
        duration_sec=0.3,
        created_at="2026-12-12T12:00:01Z",
    )
    save_run_artifact(settings.runs_dir, "task1a", res_1a)
    save_run_artifact(settings.runs_dir, "task1b", res_1b)

    cmp_res = runner.invoke(cli_app, ["compare-1a-1b"])
    assert cmp_res.exit_code == 0
    assert "Vergleich Aufgabe 1A vs. 1B" in cmp_res.stdout

    # Patch run_task2a to raise PlanValidationError and assert CLI exits with code 2
    from openproject_chain import cli as cli_module
    from openproject_chain.domain.plan_validator import validate_project_plan

    bad_plan = _make_plan(excessive_effort=True)
    ctx = ProjectContext(project_id=42)
    report = validate_project_plan(bad_plan, ctx)
    from openproject_chain.workflows.task2a_linear_planning import Task2AResult

    fake_result = Task2AResult(
        project_id=42,
        stage_history=list(TASK2A_STAGES),
        constraints=ConstraintsAnalysis(
            deadline_date="2026-12-11",
            remaining_workdays=30,
            blocked_methodology="Interviews",
        ),
        selected_method=bad_plan.selected_method,
        adjusted_research_question=AdjustedResearchQuestion(research_question="Frage"),
        draft_plan=bad_plan,
        final_plan=bad_plan,
        validation_report=report,
        created_at="2026-12-12T12:00:00Z",
        artifact_path=str(tmp_path / "task2a.json"),
    )

    async def _raise_validation_error(*_args: Any, **_kwargs: Any) -> Any:
        raise PlanValidationError(fake_result)

    monkeypatch.setattr(cli_module, "run_task2a", _raise_validation_error)
    t2a_res = runner.invoke(cli_app, ["task2a"])
    assert t2a_res.exit_code == 2
    assert "abgebrochen" in t2a_res.stdout
