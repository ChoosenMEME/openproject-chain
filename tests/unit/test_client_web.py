"""Unit tests for the Client Web Interface (registration, offline cache, HITL, Time Travel)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from openproject_chain.client_web.app import create_client_app
from openproject_chain.client_web.session_store import (
    ClientSessionStore,
    OpenProjectAccessStatus,
    WorkshopServerClient,
    resolve_effective_api_key,
    verify_openproject_access,
)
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
from openproject_chain.workflows.artifacts import resolve_openproject_target, save_run_artifact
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
        *,
        openproject_api_key: str = "",
    ) -> Task1AResult:
        del openproject_api_key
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
        *,
        openproject_api_key: str = "",
    ) -> Task1BResult:
        del settings, openproject_api_key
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
        *,
        openproject_api_key: str = "",
    ) -> Task2AResult:
        del settings, openproject_api_key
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
        openproject_api_key: str = "",
    ) -> PlanningRunSnapshot:
        del bootstrap, settings, openproject_api_key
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
        openproject_api_key: str = "",
    ) -> PlanningRunSnapshot:
        del bootstrap, settings, decision, openproject_api_key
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
        openproject_api_key: str = "",
    ) -> ReplayComparison:
        del bootstrap, settings, openproject_api_key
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
        openproject_api_key: str = "",
    ) -> ForkResult:
        del bootstrap, settings, openproject_api_key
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


def _ok_checker(
    _base_url: str,
    _api_key: str,
    project_id: int | str,
    **_kwargs: Any,
) -> OpenProjectAccessStatus:
    return OpenProjectAccessStatus(
        ok=True,
        status_code=200,
        message=f"Zugriff auf Projekt #{project_id} OK.",
        project_name="Workshop Ada",
    )


def test_client_web_full_workshop_flow_and_offline_fallback(tmp_path: Path) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        openproject_api_key="server-admin-secret",
        data_dir=tmp_path,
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
        data_dir=tmp_path / "client_data",
    )
    srv_client = WorkshopServerClient(
        "http://workshop.test",
        transport=httpx.ASGITransport(app=server_app),
    )
    client_app = create_client_app(
        client_settings,
        server_client=srv_client,
        workflow_runner=_FakeWorkflowRunner(),
        access_checker=_ok_checker,
    )
    tc = TestClient(client_app)

    # 1. Initial visit only asks for a display name.
    home = tc.get("/")
    assert home.status_code == 200
    assert "Workshop-Anmeldung" in home.text
    assert "OpenProject" not in home.text
    assert 'name="display_name"' in home.text
    assert 'name="project_id"' not in home.text
    assert 'name="openproject_api_key"' not in home.text

    # 2. A new name creates an isolated profile without a key.
    reg = tc.post(
        "/login",
        data={"display_name": "Ada Lovelace"},
        follow_redirects=True,
    )
    assert reg.status_code == 200
    assert client_settings.session_file_path.is_file()
    assert server_db.get_participant_by_display_name("Ada Lovelace") is not None
    assert client_settings.state_cache_path.is_file()
    session_raw = client_settings.session_file_path.read_text(encoding="utf-8")
    assert '"openproject_api_key"' not in session_raw
    assert "server-admin-secret" not in session_raw
    assert "Noch kein Projekt zugewiesen" in reg.text
    assert "Kein persönlicher OpenProject-API-Key hinterlegt" in reg.text
    assert "Wartet auf Freischaltung durch Dozenten" in reg.text

    # Locked task POST returns 403
    assert tc.post("/tasks/1a/run").status_code == 403

    participant = server_db.get_participant_by_display_name("Ada Lovelace")
    assert participant is not None
    server_db.update_participant(
        participant.id, project_id=1001, project_identifier="ws-ada", project_name="Workshop Ada"
    )

    # 3. Instructor unlocks all tasks -> client dashboard shows unlocked links
    for tid in ("1A", "1B", "2A", "2B", "2C"):
        server_db.set_task_unlocked(tid, True)

    no_key_run = tc.post("/tasks/1a/run")
    assert no_key_run.status_code == 400
    assert "Kein persönlicher OpenProject-API-Key hinterlegt" in no_key_run.text

    saved_key = tc.post("/settings/api-key", data={"openproject_api_key": "ada-personal-secret"})
    assert saved_key.status_code == 200
    assert "ada-personal-secret" not in client_settings.session_file_path.read_text(
        encoding="utf-8"
    )
    session = ClientSessionStore(client_settings).load_session()
    assert session is not None
    assert session.openproject_api_key == "ada-personal-secret"
    assert resolve_openproject_target(client_settings).api_key == "ada-personal-secret"
    old_format = ClientSessionStore(client_settings).load_session()
    assert old_format is not None
    client_settings.session_file_path.write_text(old_format.model_dump_json(), encoding="utf-8")
    migrated = ClientSessionStore(client_settings).load_session()
    assert migrated is not None
    assert migrated.openproject_api_key == "ada-personal-secret"
    assert "ada-personal-secret" not in client_settings.session_file_path.read_text(
        encoding="utf-8"
    )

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
        access_checker=_ok_checker,
    )
    offline_tc = TestClient(offline_app)
    offline_dash = offline_tc.get("/dashboard")
    assert offline_dash.status_code == 200
    assert "Offline-Cache aktiv" in offline_dash.text


def test_personal_api_key_never_sent_to_server_and_settings_handles_401_403(
    tmp_path: Path,
) -> None:
    captured_server_bodies: list[bytes] = []

    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        data_dir=tmp_path,
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=_FakeProvisioner(),
    )
    inner_transport = httpx.ASGITransport(app=server_app)

    class _SpyTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            captured_server_bodies.append(request.content)
            return await inner_transport.handle_async_request(request)

    def _op_handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        if auth == "Bearer bad-key":
            return httpx.Response(401, json={"message": "Unauthorized"})
        if auth == "Bearer no-member-key" and request.url.path != "/api/v3/users/me":
            return httpx.Response(403, json={"message": "Forbidden"})
        if request.url.path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "id": 12, "login": "grace", "status": "active"}
            )
        if request.url.path == "/api/v3/projects":
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "_embedded": {
                        "elements": [
                            {
                                "id": 77,
                                "name": "Grace Projekt",
                                "identifier": "grace-projekt",
                                "_links": {
                                    "createWorkPackageImmediate": {
                                        "href": "/api/v3/projects/77/work_packages",
                                        "method": "post",
                                    }
                                },
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v3/capabilities":
            return httpx.Response(404)
        if request.url.path == "/api/v3/projects/77/work_packages":
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "_embedded": {
                        "elements": [
                            {
                                "id": 1,
                                "_links": {
                                    "update": {"href": "/api/v3/work_packages/1", "method": "patch"}
                                },
                            }
                        ]
                    },
                },
            )
        return httpx.Response(200, json={"id": 77, "name": "Grace Projekt"})

    op_transport = httpx.MockTransport(_op_handler)

    def _real_checker(
        base_url: str, api_key: str, project_id: int | str, **kwargs: Any
    ) -> OpenProjectAccessStatus:
        return verify_openproject_access(
            base_url, api_key, project_id, transport=op_transport, **kwargs
        )

    client_settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        data_dir=tmp_path / "client_data",
    )
    client_app = create_client_app(
        client_settings,
        server_client=WorkshopServerClient("http://workshop.test", transport=_SpyTransport()),
        workflow_runner=_FakeWorkflowRunner(),
        access_checker=_real_checker,
    )
    tc = TestClient(client_app)

    # Login succeeds without a key; validation happens in local settings.
    login = tc.post("/login", data={"display_name": "Grace Hopper"})
    assert login.status_code == 200
    assert "Kein persönlicher OpenProject-API-Key hinterlegt" in login.text
    participant = server_db.get_participant_by_display_name("Grace Hopper")
    assert participant is not None
    server_db.update_participant(participant.id, project_id=77)

    resp_401 = tc.post("/settings/api-key", data={"openproject_api_key": "bad-key"})
    assert resp_401.status_code == 400
    assert 'id="settings-api-key-error"' in resp_401.text
    assert "401" in resp_401.text
    # Ensure personal key was NEVER sent to workshop server
    assert all(b"bad-key" not in body for body in captured_server_bodies)

    # Update to key lacking project membership -> 403 inline error
    resp_403 = tc.post("/settings/api-key", data={"openproject_api_key": "no-member-key"})
    assert resp_403.status_code == 400
    assert 'id="settings-api-key-error"' in resp_403.text
    assert "403" in resp_403.text
    assert server_db.get_participant_by_id(participant.id).openproject_login == "grace"  # type: ignore[union-attr]

    # Update to valid key -> succeeds and never exposes raw key in HTML
    resp_ok = tc.post("/settings/api-key", data={"openproject_api_key": "good-key"})
    assert resp_ok.status_code == 200
    assert "Berechtigungen geprüft" in resp_ok.text
    assert "good-key" not in resp_ok.text
    assert all(b"good-key" not in body for body in captured_server_bodies)
    assert server_db.get_participant_by_id(participant.id).openproject_user_id == 12  # type: ignore[union-attr]

    cleared = tc.post("/settings/api-key", data={"openproject_api_key": ""})
    assert cleared.status_code == 200
    assert server_db.get_participant_by_id(participant.id).openproject_login is None  # type: ignore[union-attr]


def test_openproject_links_follow_server_bootstrap_without_key(tmp_path: Path) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="secret",
        openproject_base_url="https://first.example.com/op",
        data_dir=tmp_path / "server",
    )
    server_app = create_server_app(server_settings, provisioner=_FakeProvisioner())
    client_settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        data_dir=tmp_path / "client",
    )
    client_app = create_client_app(
        client_settings,
        server_client=WorkshopServerClient(
            "http://workshop.test", transport=httpx.ASGITransport(app=server_app)
        ),
        workflow_runner=_FakeWorkflowRunner(),
    )
    tc = TestClient(client_app)
    assert tc.post("/login", data={"display_name": "Alice"}).status_code == 200
    for path in ("/dashboard", "/settings"):
        page = tc.get(path)
        assert (
            'href="https://first.example.com/op" target="_blank" rel="noopener noreferrer"'
            in page.text
        )
        assert "OpenProject öffnen" in page.text
        assert "api_key=" not in page.text
    server_settings.openproject_base_url = "https://second.example.com"
    for path in ("/dashboard", "/settings"):
        page = tc.get(path)
        assert (
            'href="https://second.example.com" target="_blank" rel="noopener noreferrer"'
            in page.text
        )
        assert 'href="https://first.example.com/op"' not in page.text
    assert (
        tc.post("/login", data={"display_name": "Bob"}, follow_redirects=False).status_code == 303
    )
    original = ClientSessionStore(client_settings).load_session()
    assert original is not None
    instructor = TestClient(server_app)
    instructor.post("/api/v1/instructor/login", json={"username": "instructor", "password": "pw"})
    reset = instructor.post(
        f"/api/v1/instructor/participants/{original.participant_id}/reset-session"
    )
    code = reset.json()["recovery_code"]
    assert tc.get("/").status_code == 200
    assert ClientSessionStore(client_settings).load_session() is None
    assert tc.get("/recover").status_code == 200
    assert tc.post("/recover", data={"recovery_code": "x" * 32}).status_code == 401
    restored = tc.post("/recover", data={"recovery_code": code}, follow_redirects=False)
    assert restored.status_code == 303
    again = ClientSessionStore(client_settings).load_session()
    assert again is not None
    assert again.participant_id == original.participant_id
    assert again.session_token != original.session_token


def test_api_key_priority_session_over_env_fallback(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENPROJECT_API_KEY", "env-fallback-key")
    cfg = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        openproject_api_key="env-fallback-key",
        data_dir=tmp_path / "client_data",
    )
    key_env, src_env = resolve_effective_api_key(None, cfg)
    assert key_env == "env-fallback-key"
    assert src_env == "env"

    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        data_dir=tmp_path,
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=_FakeProvisioner(),
    )
    client_app = create_client_app(
        cfg,
        server_client=WorkshopServerClient(
            "http://workshop.test",
            transport=httpx.ASGITransport(app=server_app),
        ),
        workflow_runner=_FakeWorkflowRunner(),
        access_checker=_ok_checker,
    )
    tc = TestClient(client_app)

    # Login without entering key in form falls back to OPENPROJECT_API_KEY
    login_resp = tc.post(
        "/login",
        data={"display_name": "Env User", "openproject_api_key": ""},
        follow_redirects=False,
    )
    assert login_resp.status_code == 303
    assert login_resp.headers["location"] == "/dashboard"
    participant = server_db.get_participant_by_display_name("Env User")
    assert participant is not None
    server_db.update_participant(participant.id, project_id=88)

    # Session key overrides env key
    loaded = ClientSessionStore(cfg).load_session()
    assert loaded is not None
    with_session_key = loaded.model_copy(update={"openproject_api_key": "ui-session-key"})
    key_sess, src_sess = resolve_effective_api_key(with_session_key, cfg)
    assert key_sess == "ui-session-key"
    assert src_sess == "session"
