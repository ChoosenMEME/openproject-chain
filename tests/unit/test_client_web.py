"""Unit tests for the Client Web Interface (registration, offline cache, HITL, Time Travel)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from openproject_chain.client_web.app import create_client_app
from openproject_chain.client_web.session_store import WorkshopServerClient
from openproject_chain.config import ClientSettings, ServerSettings
from openproject_chain.domain.plan_validator import validate_project_plan
from openproject_chain.schemas.api import ClientBootstrapResponse
from openproject_chain.schemas.feedback import (
    ChangeProposal,
    FeedbackAnalysisResult,
    FeedbackValidationReport,
    ProjectContext,
)
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.security import hash_password
from openproject_chain.workflows.artifacts import save_run_artifact
from openproject_chain.workflows.task1a_mcp_agent import Task1AResult, TokenUsage, ToolCallLogEntry
from openproject_chain.workflows.task1b_feedback_chain import Task1BResult
from openproject_chain.workflows.task2a_linear_planning import (
    TASK2A_STAGES,
    AdjustedResearchQuestion,
    ConstraintsAnalysis,
    PlanValidationError,
    Task2AResult,
)
from openproject_chain.workflows.task2b_langgraph import ExecutionMode, PlanningRunSnapshot
from openproject_chain.workflows.task2c_time_travel import (
    CheckpointSummary,
    ForkResult,
    ReplayComparison,
)
from tests.unit.test_server_api import _FakeProvisioner
from tests.unit.test_task2b_langgraph import _make_context, _make_plan


class _FakeWorkflowRunner:
    async def run_1a(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
    ) -> Task1AResult:
        res = Task1AResult(
            project_id=bootstrap.openproject.project_id,
            model=settings.llm_model,
            raw_text="Aufgabe 1A: EU AI Act in WP-04 ergaenzen.",
            tool_calls_log=[
                ToolCallLogEntry(
                    iteration=1,
                    tool_name="search_work_packages",
                    arguments={"project_id": bootstrap.openproject.project_id},
                    result_preview='{"total": 10}',
                )
            ],
            token_usage=TokenUsage(prompt_tokens=50, completion_tokens=20, total_tokens=70),
            iterations=2,
            duration_sec=0.8,
            created_at=datetime.now(UTC).isoformat(),
        )
        path = save_run_artifact(settings.runs_dir, "task1a", res)
        res.artifact_path = str(path)
        return res

    async def run_1b(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
    ) -> Task1BResult:
        del settings
        return Task1BResult(
            project_id=bootstrap.openproject.project_id,
            context=ProjectContext(project_id=bootstrap.openproject.project_id),
            analysis=FeedbackAnalysisResult(
                summary="Strukturierte Analyse",
                proposals=[
                    ChangeProposal(
                        action="update",
                        target_work_package_id=104,
                        target_work_package_title="WP-04 Literaturanalyse",
                        source_comment_id=2,
                        source_comment_excerpt="EU AI Act",
                        change_description="EU AI Act ergaenzen.",
                        priority="high",
                        estimated_effort_hours=8.0,
                    )
                ],
            ),
            validation_report=FeedbackValidationReport(is_valid=True),
            duration_sec=0.5,
            created_at=datetime.now(UTC).isoformat(),
        )

    async def run_2a(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
    ) -> Task2AResult:
        del settings
        bad_plan = _make_plan(effort_wp07=16.0)
        ctx = _make_context()
        rep = validate_project_plan(bad_plan, ctx)
        res = Task2AResult(
            project_id=bootstrap.openproject.project_id,
            stage_history=list(TASK2A_STAGES),
            constraints=ConstraintsAnalysis(
                deadline_date="2026-12-11",
                remaining_workdays=30,
                blocked_methodology="Interviews",
            ),
            selected_method=bad_plan.selected_method,
            adjusted_research_question=AdjustedResearchQuestion(research_question="Frage?"),
            draft_plan=bad_plan,
            final_plan=bad_plan,
            validation_report=rep,
            duration_sec=1.1,
            created_at=datetime.now(UTC).isoformat(),
        )
        raise PlanValidationError(res)

    async def start_2b(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        execution_mode: ExecutionMode,
    ) -> PlanningRunSnapshot:
        del bootstrap, settings
        plan = _make_plan(effort_wp07=9.0)
        return PlanningRunSnapshot(
            thread_id=thread_id,
            checkpoint_id="ckpt-2b-1",
            status="interrupted",
            next_nodes=["human_approval"],
            interrupt_payload={
                "type": "human_approval",
                "openproject_diff": [
                    {
                        "action": "CREATE",
                        "ref_id": "WP-11",
                        "title": "DSGVO-Checkliste",
                        "effort_days": 2.0,
                        "start_date": "2026-11-16",
                        "due_date": "2026-11-17",
                    }
                ],
            },
            state={
                "last_node": "human_approval",
                "revision_count": 1,
                "max_revisions": 4,
                "execution_mode": execution_mode,
                "selected_method": plan.selected_method.model_dump(mode="json"),
                "current_plan": plan.model_dump(mode="json"),
                "project_context": _make_context().model_dump(mode="json"),
                "validation_report": {
                    "is_valid": True,
                    "total_effort_days": 29.0,
                    "buffer_days": 1.0,
                    "issues": [],
                },
            },
        )

    async def resume_2b(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        decision: dict[str, Any],
    ) -> PlanningRunSnapshot:
        del bootstrap, settings, decision
        plan = _make_plan(effort_wp07=9.0)
        return PlanningRunSnapshot(
            thread_id=thread_id,
            checkpoint_id="ckpt-2b-2",
            status="completed",
            next_nodes=[],
            state={
                "last_node": "apply_to_openproject",
                "revision_count": 1,
                "max_revisions": 4,
                "execution_mode": "dry_run",
                "selected_method": plan.selected_method.model_dump(mode="json"),
                "current_plan": plan.model_dump(mode="json"),
                "project_context": _make_context().model_dump(mode="json"),
                "validation_report": {
                    "is_valid": True,
                    "total_effort_days": 29.0,
                    "buffer_days": 1.0,
                },
                "applied_changes_summary": {"mode": "dry_run", "skipped": 5},
            },
        )

    async def history_2c(
        self,
        settings: ClientSettings,
        *,
        thread_id: str,
    ) -> list[CheckpointSummary]:
        del settings
        return [
            CheckpointSummary(
                checkpoint_id="ckpt-1234567890",
                thread_id=thread_id,
                last_node="analyze_constraints",
                revision_count=0,
                selected_method_name="Dokumentenanalyse",
                is_valid=True,
                buffer_days=1.0,
                execution_mode="dry_run",
            )
        ]

    async def replay_2c(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        checkpoint_id: str,
    ) -> ReplayComparison:
        del bootstrap, settings
        snap = PlanningRunSnapshot(
            thread_id=thread_id,
            checkpoint_id=checkpoint_id,
            status="interrupted",
            state={"execution_mode": "dry_run"},
        )
        return ReplayComparison(
            thread_id=thread_id,
            source_checkpoint_id=checkpoint_id,
            original_plan_hash="abcdef123456",
            replayed_plan_hash="abcdef123456",
            plans_match=True,
            replayed_snapshot=snap,
        )

    async def fork_2c(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        new_method: str,
    ) -> ForkResult:
        del bootstrap, settings
        fork_plan = _make_plan(effort_wp07=7.0, method_name=new_method)
        snap = PlanningRunSnapshot(
            thread_id=thread_id,
            checkpoint_id="ckpt-fork-1",
            status="interrupted",
            state={
                "execution_mode": "dry_run",
                "selected_method": fork_plan.selected_method.model_dump(mode="json"),
                "current_plan": fork_plan.model_dump(mode="json"),
            },
        )
        return ForkResult(
            thread_id=thread_id,
            source_checkpoint_id="ckpt-1234567890",
            forked_checkpoint_id="ckpt-fork-1",
            forced_method=new_method,
            snapshot=snap,
        )


def test_client_web_full_workshop_flow_and_offline_fallback(tmp_path: Path) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        server_db_path=tmp_path / "server.sqlite",
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=_FakeProvisioner(),
    )

    client_settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        client_data_dir=tmp_path / "client_data",
    )
    srv_client = WorkshopServerClient(
        "http://workshop.test",
        transport=httpx.ASGITransport(app=server_app),
    )
    client_app = create_client_app(
        client_settings,
        server_client=srv_client,
        workflow_runner=_FakeWorkflowRunner(),
    )
    tc = TestClient(client_app)

    # 1. Initial visit shows centered registration card
    home = tc.get("/")
    assert home.status_code == 200
    assert "Workshop-Anmeldung" in home.text
    assert 'name="display_name"' in home.text

    # 2. Register persists session + cache and shows locked tasks
    reg = tc.post("/register", data={"display_name": "Ada Lovelace"}, follow_redirects=True)
    assert reg.status_code == 200
    assert client_settings.session_file_path.is_file()
    assert client_settings.state_cache_path.is_file()
    assert "Wartet auf Freischaltung durch Dozenten" in reg.text

    # Locked task POST returns 403
    assert tc.post("/tasks/1a/run").status_code == 403

    # 3. Instructor unlocks all tasks -> client dashboard shows unlocked links
    for tid in ("1A", "1B", "2A", "2B", "2C"):
        server_db.set_task_unlocked(tid, True)

    dash = tc.get("/dashboard")
    assert dash.status_code == 200
    assert "5 / 5" in dash.text
    assert 'href="/tasks/1a"' in dash.text

    # 4. Run 1A, 1B (with comparison), 2A, 2B (HITL diff + approve), 2C (Replay + Fork + 8-criteria)
    r1a = tc.post("/tasks/1a/run")
    assert r1a.status_code == 200
    assert "EU AI Act in WP-04" in r1a.text

    r1b = tc.post("/tasks/1b/run")
    assert r1b.status_code == 200
    assert "Side-by-Side-Vergleich" in r1b.text

    r2a = tc.post("/tasks/2a/run")
    assert r2a.status_code == 200
    assert "Abgebrochen" in r2a.text
    assert "-6.0 AT" in r2a.text

    r2b_start = tc.post(
        "/tasks/2b/start",
        data={"thread_id": "run-2b", "execution_mode": "dry_run"},
    )
    assert r2b_start.status_code == 200
    assert "Geplanter OpenProject-Diff" in r2b_start.text
    assert "CREATE" in r2b_start.text
    assert "Freigeben" in r2b_start.text

    r2c_page = tc.get("/tasks/2c?thread_id=run-2b")
    assert r2c_page.status_code == 200
    assert "ckpt-1234567" in r2c_page.text
    assert 'id="fork-dialog"' in r2c_page.text

    r2c_replay = tc.post(
        "/tasks/2c/replay",
        data={"thread_id": "run-2b", "checkpoint_id": "ckpt-1234567890"},
    )
    assert r2c_replay.status_code == 200
    assert "Replay-Ergebnis" in r2c_replay.text

    r2c_fork = tc.post(
        "/tasks/2c/fork",
        data={"thread_id": "run-2b", "new_method": "Quantitative Prozessdatenanalyse"},
    )
    assert r2c_fork.status_code == 200
    assert "8-Kriterien-Vergleich" in r2c_fork.text
    assert "Wissenschaftliche Eignung" in r2c_fork.text

    # 5. Offline fallback when server is unreachable
    def _failing_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Workshop server down")

    offline_app = create_client_app(
        client_settings,
        server_client=WorkshopServerClient(
            "http://workshop.test",
            transport=httpx.MockTransport(_failing_handler),
        ),
        workflow_runner=_FakeWorkflowRunner(),
    )
    offline_tc = TestClient(offline_app)
    offline_dash = offline_tc.get("/dashboard")
    assert offline_dash.status_code == 200
    assert "Offline-Cache aktiv" in offline_dash.text
