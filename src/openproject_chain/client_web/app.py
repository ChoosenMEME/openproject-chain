"""FastAPI client web application: login, local API key, offline cache, SSE, HITL, Time Travel."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from typing import Any, Protocol, cast
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Form, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sse_starlette.sse import EventSourceResponse

from openproject_chain import __version__
from openproject_chain.client_web.poll_routes import register_client_polls
from openproject_chain.client_web.session_store import (
    ClientSessionStore,
    LocalClientSession,
    OpenProjectAccessStatus,
    WorkshopServerClient,
    WorkshopServerError,
    resolve_client_state,
    resolve_effective_api_key,
    verify_openproject_access,
)
from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings, get_client_settings
from openproject_chain.domain.plan_validator import validate_project_plan
from openproject_chain.schemas.api import (
    TASK_IDS,
    ClientBootstrapResponse,
    ClientRunReportRequest,
    ClientSessionResponse,
    RunStatus,
    TaskId,
)
from openproject_chain.schemas.feedback import ProjectContext
from openproject_chain.schemas.planning import ProjectPlan
from openproject_chain.ui.templating import get_templates, mount_ui_static
from openproject_chain.workflows.artifacts import load_latest_artifact
from openproject_chain.workflows.task1a_mcp_agent import Task1AResult, run_task1a
from openproject_chain.workflows.task1b_feedback_chain import (
    Task1BResult,
    Task1Comparison,
    compare_task1a_task1b,
    run_task1b,
)
from openproject_chain.workflows.task2a_linear_planning import (
    PlanValidationError,
    Task2AResult,
    run_task2a,
)
from openproject_chain.workflows.task2b_langgraph import (
    ExecutionMode,
    PlanningRunSnapshot,
    resume_planning_run,
    start_planning_run,
)
from openproject_chain.workflows.task2c_time_travel import (
    CheckpointSummary,
    EightCriteriaComparison,
    ForkResult,
    ReplayComparison,
    compare_plans_eight_criteria,
    fork_with_alternative_method,
    list_checkpoints,
    replay_from_checkpoint,
)

AccessChecker = Callable[..., OpenProjectAccessStatus]


class ClientWorkflowRunner(Protocol):
    """Protocol abstracting local workflow execution for clean testing."""

    async def run_1a(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        openproject_api_key: str = "",
    ) -> Task1AResult:
        """Execute Task 1A."""

    async def run_1b(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        openproject_api_key: str = "",
    ) -> Task1BResult:
        """Execute Task 1B."""

    async def run_2a(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        openproject_api_key: str = "",
    ) -> Task2AResult:
        """Execute Task 2A."""

    async def start_2b(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        execution_mode: ExecutionMode,
        openproject_api_key: str = "",
    ) -> PlanningRunSnapshot:
        """Start Task 2B."""

    async def resume_2b(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        decision: dict[str, Any],
        openproject_api_key: str = "",
    ) -> PlanningRunSnapshot:
        """Resume Task 2B/2C."""

    async def history_2c(
        self,
        settings: ClientSettings,
        *,
        thread_id: str,
    ) -> list[CheckpointSummary]:
        """List checkpoints."""

    async def replay_2c(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        checkpoint_id: str,
        openproject_api_key: str = "",
    ) -> ReplayComparison:
        """Replay from checkpoint."""

    async def fork_2c(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        new_method: str,
        openproject_api_key: str = "",
    ) -> ForkResult:
        """Fork with alternative method."""


class DefaultClientWorkflowRunner:
    """Live workflow runner executing Tasks 1A-2C against OpenProject 18 & LLM."""

    @staticmethod
    def _mcp(
        bootstrap: ClientBootstrapResponse,
        openproject_api_key: str,
    ) -> OpenProjectMCPClient:
        op = bootstrap.openproject
        return OpenProjectMCPClient(
            mcp_url=op.mcp_url,
            api_key=openproject_api_key,
            assigned_project_id=op.project_id,
            transport=op.mcp_transport,
        )

    async def run_1a(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        openproject_api_key: str = "",
    ) -> Task1AResult:
        return await run_task1a(
            self._mcp(bootstrap, openproject_api_key),
            bootstrap.openproject.project_id,
            settings,
        )

    async def run_1b(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        openproject_api_key: str = "",
    ) -> Task1BResult:
        budget = bootstrap.scenario.remaining_workdays * bootstrap.scenario.hours_per_workday
        return await run_task1b(
            self._mcp(bootstrap, openproject_api_key),
            bootstrap.openproject.project_id,
            settings,
            remaining_budget_hours=budget,
        )

    async def run_2a(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        openproject_api_key: str = "",
    ) -> Task2AResult:
        return await run_task2a(
            self._mcp(bootstrap, openproject_api_key),
            bootstrap.openproject.project_id,
            settings,
            current_date=bootstrap.scenario.current_date,
            remaining_workdays=bootstrap.scenario.remaining_workdays,
        )

    async def start_2b(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        execution_mode: ExecutionMode,
        openproject_api_key: str = "",
    ) -> PlanningRunSnapshot:
        return await start_planning_run(
            self._mcp(bootstrap, openproject_api_key),
            bootstrap.openproject.project_id,
            settings,
            thread_id=thread_id,
            execution_mode=execution_mode,
            current_date=bootstrap.scenario.current_date,
            remaining_workdays=bootstrap.scenario.remaining_workdays,
            hours_per_workday=bootstrap.scenario.hours_per_workday,
            max_revisions=bootstrap.scenario.max_revisions,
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
        return await resume_planning_run(
            self._mcp(bootstrap, openproject_api_key),
            settings,
            thread_id=thread_id,
            decision=decision,
        )

    async def history_2c(
        self,
        settings: ClientSettings,
        *,
        thread_id: str,
    ) -> list[CheckpointSummary]:
        return await list_checkpoints(
            settings.checkpoints_db_path,
            thread_id,
            client_settings=settings,
        )

    async def replay_2c(
        self,
        bootstrap: ClientBootstrapResponse,
        settings: ClientSettings,
        *,
        thread_id: str,
        checkpoint_id: str,
        openproject_api_key: str = "",
    ) -> ReplayComparison:
        return await replay_from_checkpoint(
            settings.checkpoints_db_path,
            thread_id,
            checkpoint_id,
            settings,
            mcp_client=self._mcp(bootstrap, openproject_api_key),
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
        return await fork_with_alternative_method(
            settings.checkpoints_db_path,
            thread_id,
            new_method,
            settings,
            mcp_client=self._mcp(bootstrap, openproject_api_key),
        )


def _load_latest_1a(settings: ClientSettings) -> Task1AResult | None:
    path = load_latest_artifact(settings.runs_dir, "task1a")
    if path is None or not path.is_file():
        return None
    return Task1AResult.model_validate_json(path.read_text(encoding="utf-8"))


def _load_latest_1b(settings: ClientSettings) -> Task1BResult | None:
    path = load_latest_artifact(settings.runs_dir, "task1b")
    if path is None or not path.is_file():
        return None
    return Task1BResult.model_validate_json(path.read_text(encoding="utf-8"))


def _load_latest_2a(settings: ClientSettings) -> Task2AResult | None:
    path = load_latest_artifact(settings.runs_dir, "task2a")
    if path is None or not path.is_file():
        return None
    return Task2AResult.model_validate_json(path.read_text(encoding="utf-8"))


def create_client_app(
    settings: ClientSettings | None = None,
    *,
    server_client: WorkshopServerClient | None = None,
    workflow_runner: ClientWorkflowRunner | None = None,
    access_checker: AccessChecker | None = None,
) -> FastAPI:
    """Create and configure the local participant client FastAPI application."""
    cfg = settings or get_client_settings()
    store = ClientSessionStore(cfg)
    srv = server_client or WorkshopServerClient(cfg.workshop_server_url)
    runner: ClientWorkflowRunner = workflow_runner or DefaultClientWorkflowRunner()
    checker: AccessChecker = access_checker or verify_openproject_access
    templates = get_templates()

    fastapi_app = FastAPI(title="OpenProject-Chain Client", version=__version__)
    fastapi_app.state.settings = cfg
    fastapi_app.state.store = store
    fastapi_app.state.server_client = srv
    fastapi_app.state.workflow_runner = runner
    fastapi_app.state.access_checker = checker
    fastapi_app.state.latest_snapshots = {}
    fastapi_app.state.latest_replay = None
    fastapi_app.state.latest_comparison = None
    fastapi_app.state.latest_access_status = None
    mount_ui_static(fastapi_app)

    async def _report_best_effort(
        session: LocalClientSession,
        report: ClientRunReportRequest,
    ) -> None:
        with suppress(WorkshopServerError, httpx.HTTPError):
            await srv.report_run(session.session_token, report)

    def _base_ctx(
        bootstrap: ClientBootstrapResponse,
        is_offline: bool,
        active_page: str,
        session: LocalClientSession | None = None,
    ) -> dict[str, Any]:
        effective_key, key_source = resolve_effective_api_key(session, cfg)
        access_status: OpenProjectAccessStatus | None = fastapi_app.state.latest_access_status
        return {
            "bootstrap": bootstrap,
            "is_offline": is_offline,
            "active_page": active_page,
            "task_ids": TASK_IDS,
            "has_api_key": bool(effective_key),
            "key_source": key_source,
            "access_status": access_status,
            "project_url": (
                f"{bootstrap.openproject.base_url}/projects/"
                f"{quote(bootstrap.openproject.project_identifier, safe='')}"
                if bootstrap.openproject.project_id > 0
                else None
            ),
        }

    def _verify_access(
        bootstrap: ClientBootstrapResponse,
        key: str,
        *,
        required_permissions: tuple[str, ...] = ("read", "create", "edit"),
    ) -> OpenProjectAccessStatus:
        return checker(
            bootstrap.openproject.base_url,
            key,
            bootstrap.openproject.project_id,
            course_projects=bootstrap.openproject.course_projects,
            required_permissions=required_permissions,
        )

    async def _check_access_for_run(
        session: LocalClientSession,
        bootstrap: ClientBootstrapResponse,
        *,
        required_permissions: tuple[str, ...] = ("read",),
    ) -> tuple[str, OpenProjectAccessStatus]:
        effective_key, _source = resolve_effective_api_key(session, cfg)
        if not effective_key:
            status_obj = OpenProjectAccessStatus(
                ok=False,
                message="Kein persönlicher OpenProject-API-Key hinterlegt.",
                hint="Bitte unter 'Lokale Einstellungen' Ihren persönlichen API-Key eingeben.",
            )
            fastapi_app.state.latest_access_status = status_obj
            return "", status_obj
        if bootstrap.openproject.project_id <= 0:
            status_obj = OpenProjectAccessStatus(
                ok=False,
                message="Noch kein Kursprojekt zugewiesen.",
                hint="Bitte den Dozenten um eine Projektzuweisung bitten.",
            )
            fastapi_app.state.latest_access_status = status_obj
            return effective_key, status_obj
        status_obj = _verify_access(
            bootstrap, effective_key, required_permissions=required_permissions
        )
        fastapi_app.state.latest_access_status = status_obj
        sync_error = await _sync_openproject_identity(session, status_obj)
        if sync_error:
            status_obj.hint = f"{status_obj.hint} {sync_error}".strip()
        return effective_key, status_obj

    async def _sync_openproject_identity(
        session: LocalClientSession,
        access_status: OpenProjectAccessStatus | None,
        *,
        selected_project_id: int | None = None,
    ) -> str | None:
        """Send only verified identity metadata through the existing client session."""
        user_id = access_status.openproject_user_id if access_status else None
        login = access_status.openproject_login if access_status else None
        projects = access_status.projects if access_status else []
        target_project_id = (
            selected_project_id
            if selected_project_id is not None
            else access_status.selected_project_id
            if access_status
            else None
        )
        try:
            await srv.update_openproject_identity(
                session.session_token,
                user_id,
                login,
                projects=projects,
                selected_project_id=target_project_id,
            )
        except (WorkshopServerError, httpx.HTTPError):
            return "OpenProject-Zuordnung konnte nicht zum Kursserver übertragen werden."
        return None

    @fastapi_app.get("/health")
    def health() -> dict[str, str]:
        """Return service health status."""
        return {"status": "ok", "service": "client", "version": __version__}

    register_client_polls(fastapi_app, store, srv, templates, _base_ctx)

    def _persist_server_session(server_session: ClientSessionResponse) -> None:
        local_session = LocalClientSession(**server_session.model_dump())
        store.save_session(local_session)
        store.save_state_cache(
            ClientBootstrapResponse(
                participant_id=local_session.participant_id,
                display_name=local_session.display_name,
                openproject=local_session.openproject,
                scenario=local_session.scenario,
                unlocked_tasks=local_session.unlocked_tasks,
            )
        )
        fastapi_app.state.latest_access_status = None

    @fastapi_app.get("/", response_class=HTMLResponse)
    async def root_page(request: Request) -> Response:
        session, bootstrap, _offline = await resolve_client_state(store, srv)
        if session is not None and bootstrap is not None:
            return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(
            request,
            "client/login.html",
            {
                "error": None,
                "display_name": "",
            },
        )

    @fastapi_app.post("/login", response_class=HTMLResponse)
    async def login_submit(
        request: Request,
        display_name: str = Form(...),
    ) -> Response:
        if store.load_session() is not None:
            return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
        cleaned = display_name.strip()

        try:
            server_session = await srv.login(cleaned)
        except WorkshopServerError as exc:
            code = exc.status_code if exc.status_code in {404, 409, 429} else 400
            return templates.TemplateResponse(
                request,
                "client/login.html",
                {
                    "error": exc.detail,
                    "display_name": cleaned,
                },
                status_code=code,
            )
        except Exception as exc:
            return templates.TemplateResponse(
                request,
                "client/login.html",
                {
                    "error": f"Workshop-Server nicht erreichbar: {exc}",
                    "display_name": cleaned,
                },
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        _persist_server_session(server_session)
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    @fastapi_app.get("/recover", response_class=HTMLResponse)
    def recovery_page(request: Request) -> Response:
        if store.load_session() is not None:
            return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(request, "client/recover.html", {"error": None})

    @fastapi_app.post("/recover", response_class=HTMLResponse)
    async def recovery_submit(request: Request, recovery_code: str = Form(...)) -> Response:
        if store.load_session() is not None:
            return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
        try:
            server_session = await srv.recover(recovery_code)
        except WorkshopServerError as exc:
            return templates.TemplateResponse(
                request,
                "client/recover.html",
                {"error": exc.detail},
                status_code=exc.status_code,
            )
        except Exception:
            return templates.TemplateResponse(
                request,
                "client/recover.html",
                {"error": "Workshop-Server nicht erreichbar."},
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        _persist_server_session(server_session)
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    @fastapi_app.post("/logout")
    async def logout_submit() -> Response:
        session = store.load_session()
        if session is not None:
            try:
                await srv.update_openproject_identity(session.session_token, None, None)
            except (WorkshopServerError, httpx.HTTPError):
                return RedirectResponse(
                    url="/settings?flash=Server+nicht+erreichbar.+Bitte+erneut+versuchen.",
                    status_code=status.HTTP_303_SEE_OTHER,
                )
        store.clear_session()
        fastapi_app.state.latest_access_status = None
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    @fastapi_app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request, flash: str | None = None) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(
            request,
            "client/settings.html",
            {
                **_base_ctx(bootstrap, is_offline, "settings", session),
                "api_key_error": None,
                "flash_message": flash,
            },
        )

    @fastapi_app.post("/settings/api-key", response_class=HTMLResponse)
    async def settings_update_api_key(
        request: Request,
        openproject_api_key: str = Form(""),
    ) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

        updated_session = store.update_openproject_api_key(openproject_api_key)
        assert updated_session is not None
        effective_key, _source = resolve_effective_api_key(updated_session, cfg)
        if not effective_key:
            fastapi_app.state.latest_access_status = OpenProjectAccessStatus(
                ok=False,
                message="Kein persönlicher OpenProject-API-Key hinterlegt.",
                hint="Bitte einen gültigen API-Key eingeben oder OPENPROJECT_API_KEY setzen.",
            )
            sync_error = await _sync_openproject_identity(updated_session, None)
            return templates.TemplateResponse(
                request,
                "client/settings.html",
                {
                    **_base_ctx(bootstrap, is_offline, "settings", updated_session),
                    "api_key_error": sync_error,
                    "flash_message": None if sync_error else "API-Key und Verknüpfung entfernt.",
                },
                status_code=(
                    status.HTTP_503_SERVICE_UNAVAILABLE if sync_error else status.HTTP_200_OK
                ),
            )

        access_status = _verify_access(bootstrap, effective_key)
        fastapi_app.state.latest_access_status = access_status
        sync_error = await _sync_openproject_identity(updated_session, access_status)
        if sync_error:
            return templates.TemplateResponse(
                request,
                "client/settings.html",
                {
                    **_base_ctx(bootstrap, is_offline, "settings", updated_session),
                    "api_key_error": sync_error,
                    "flash_message": None,
                },
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not access_status.ok:
            return templates.TemplateResponse(
                request,
                "client/settings.html",
                {
                    **_base_ctx(bootstrap, is_offline, "settings", updated_session),
                    "api_key_error": f"{access_status.message} {access_status.hint}".strip(),
                    "flash_message": None,
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        if access_status.selected_project_id is not None:
            refreshed_session, refreshed_bootstrap, refreshed_offline = await resolve_client_state(
                store, srv
            )
            if refreshed_session is not None and refreshed_bootstrap is not None:
                updated_session, bootstrap, is_offline = (
                    refreshed_session,
                    refreshed_bootstrap,
                    refreshed_offline,
                )

        return templates.TemplateResponse(
            request,
            "client/settings.html",
            {
                **_base_ctx(bootstrap, is_offline, "settings", updated_session),
                "api_key_error": None,
                "flash_message": access_status.message,
            },
        )

    @fastapi_app.post("/settings/check-connection", response_class=HTMLResponse)
    async def settings_check_connection(request: Request) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        effective_key, _source = resolve_effective_api_key(session, cfg)
        access_status = _verify_access(bootstrap, effective_key)
        fastapi_app.state.latest_access_status = access_status
        sync_error = await _sync_openproject_identity(session, access_status)
        if not sync_error and access_status.selected_project_id is not None:
            refreshed_session, refreshed_bootstrap, refreshed_offline = await resolve_client_state(
                store, srv
            )
            if refreshed_session is not None and refreshed_bootstrap is not None:
                session, bootstrap, is_offline = (
                    refreshed_session,
                    refreshed_bootstrap,
                    refreshed_offline,
                )
        return templates.TemplateResponse(
            request,
            "client/settings.html",
            {
                **_base_ctx(bootstrap, is_offline, "settings", session),
                "api_key_error": (
                    sync_error
                    or (
                        None
                        if access_status.ok
                        else f"{access_status.message} {access_status.hint}".strip()
                    )
                ),
                "flash_message": (
                    access_status.message if access_status.ok and not sync_error else None
                ),
            },
            status_code=(
                status.HTTP_503_SERVICE_UNAVAILABLE
                if sync_error
                else (status.HTTP_200_OK if access_status.ok else status.HTTP_400_BAD_REQUEST)
            ),
        )

    @fastapi_app.post("/settings/project", response_class=HTMLResponse)
    async def settings_select_project(request: Request, project_id: int = Form(...)) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        effective_key, _ = resolve_effective_api_key(session, cfg)
        access_status = _verify_access(bootstrap, effective_key)
        fastapi_app.state.latest_access_status = access_status
        candidate = next(
            (p for p in access_status.projects if p.project_id == project_id and p.eligible),
            None,
        )
        if bootstrap.openproject.project_id > 0 or candidate is None:
            return templates.TemplateResponse(
                request,
                "client/settings.html",
                {
                    **_base_ctx(bootstrap, is_offline, "settings", session),
                    "api_key_error": "Dieses Kursprojekt kann nicht ausgewählt werden.",
                    "flash_message": None,
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        sync_error = await _sync_openproject_identity(
            session, access_status, selected_project_id=project_id
        )
        if sync_error:
            return templates.TemplateResponse(
                request,
                "client/settings.html",
                {
                    **_base_ctx(bootstrap, is_offline, "settings", session),
                    "api_key_error": sync_error,
                    "flash_message": None,
                },
                status_code=status.HTTP_409_CONFLICT,
            )
        return RedirectResponse(
            url="/settings?flash=Kursprojekt+zugewiesen.",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @fastapi_app.get("/events/stream")
    async def events_proxy(request: Request) -> EventSourceResponse:
        session = store.load_session()

        async def _stream() -> AsyncIterator[dict[str, str]]:
            if session is None:
                return
            try:
                async with (
                    httpx.AsyncClient(
                        base_url=srv.base_url,
                        timeout=None,
                        transport=srv._transport,
                    ) as client,
                    client.stream(
                        "GET",
                        "/api/v1/client/events",
                        headers={"Authorization": f"Bearer {session.session_token}"},
                    ) as resp,
                ):
                    event_name = "message"
                    async for line in resp.aiter_lines():
                        if await request.is_disconnected():
                            break
                        if line.startswith("event:"):
                            event_name = line.removeprefix("event:").strip()
                        elif line.startswith("data:"):
                            data_str = line.removeprefix("data:").strip()
                            with suppress(ValueError, KeyError):
                                parsed = json.loads(data_str)
                                if (
                                    isinstance(parsed, dict)
                                    and not event_name.startswith("poll_")
                                    and isinstance(parsed.get("unlocked_tasks"), list)
                                ):
                                    store.update_cached_unlocked_tasks(
                                        [
                                            cast(TaskId, t)
                                            for t in parsed["unlocked_tasks"]
                                            if t in TASK_IDS
                                        ]
                                    )
                            yield {"event": event_name, "data": data_str}
            except httpx.HTTPError:
                return

        return EventSourceResponse(_stream(), ping=15)

    @fastapi_app.get("/dashboard", response_class=HTMLResponse)
    async def dashboard_page(request: Request) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(
            request,
            "client/dashboard.html",
            _base_ctx(bootstrap, is_offline, "dashboard", session),
        )

    @fastapi_app.get("/tasks/1a", response_class=HTMLResponse)
    async def task1a_page(request: Request, error: str | None = None) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(
            request,
            "client/task1a.html",
            {
                **_base_ctx(bootstrap, is_offline, "1A", session),
                "is_unlocked": "1A" in bootstrap.unlocked_tasks,
                "result": _load_latest_1a(cfg),
                "error": error,
            },
        )

    @fastapi_app.post("/tasks/1a/run", response_class=HTMLResponse)
    async def task1a_run(request: Request) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if "1A" not in bootstrap.unlocked_tasks:
            return Response(status_code=status.HTTP_403_FORBIDDEN, content="Aufgabe 1A gesperrt.")
        effective_key, access_status = await _check_access_for_run(session, bootstrap)
        if not access_status.ok:
            return templates.TemplateResponse(
                request,
                "client/task1a.html",
                {
                    **_base_ctx(bootstrap, is_offline, "1A", session),
                    "is_unlocked": True,
                    "result": _load_latest_1a(cfg),
                    "error": f"{access_status.message} {access_status.hint}".strip(),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        await _report_best_effort(session, ClientRunReportRequest(task_id="1A", status="running"))
        try:
            result = await runner.run_1a(bootstrap, cfg, openproject_api_key=effective_key)
            await _report_best_effort(
                session,
                ClientRunReportRequest(
                    task_id="1A",
                    status="completed",
                    duration_sec=result.duration_sec,
                ),
            )
            return templates.TemplateResponse(
                request,
                "client/task1a.html",
                {
                    **_base_ctx(bootstrap, is_offline, "1A", session),
                    "is_unlocked": True,
                    "result": result,
                    "error": None,
                },
            )
        except Exception as exc:
            await _report_best_effort(
                session,
                ClientRunReportRequest(task_id="1A", status="aborted", summary=str(exc)),
            )
            return templates.TemplateResponse(
                request,
                "client/task1a.html",
                {
                    **_base_ctx(bootstrap, is_offline, "1A", session),
                    "is_unlocked": True,
                    "result": _load_latest_1a(cfg),
                    "error": str(exc),
                },
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @fastapi_app.get("/tasks/1b", response_class=HTMLResponse)
    async def task1b_page(request: Request, error: str | None = None) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        res_1a = _load_latest_1a(cfg)
        res_1b = _load_latest_1b(cfg)
        comparison: Task1Comparison | None = (
            compare_task1a_task1b(res_1a, res_1b) if (res_1a and res_1b) else None
        )
        return templates.TemplateResponse(
            request,
            "client/task1b.html",
            {
                **_base_ctx(bootstrap, is_offline, "1B", session),
                "is_unlocked": "1B" in bootstrap.unlocked_tasks,
                "result": res_1b,
                "comparison": comparison,
                "error": error,
            },
        )

    @fastapi_app.post("/tasks/1b/run", response_class=HTMLResponse)
    async def task1b_run(request: Request) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if "1B" not in bootstrap.unlocked_tasks:
            return Response(status_code=status.HTTP_403_FORBIDDEN, content="Aufgabe 1B gesperrt.")
        effective_key, access_status = await _check_access_for_run(session, bootstrap)
        if not access_status.ok:
            return templates.TemplateResponse(
                request,
                "client/task1b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "1B", session),
                    "is_unlocked": True,
                    "result": _load_latest_1b(cfg),
                    "comparison": None,
                    "error": f"{access_status.message} {access_status.hint}".strip(),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        await _report_best_effort(session, ClientRunReportRequest(task_id="1B", status="running"))
        try:
            result = await runner.run_1b(bootstrap, cfg, openproject_api_key=effective_key)
            await _report_best_effort(
                session,
                ClientRunReportRequest(
                    task_id="1B",
                    status="completed" if result.validation_report.is_valid else "validation_error",
                    is_valid=result.validation_report.is_valid,
                    duration_sec=result.duration_sec,
                ),
            )
            res_1a = _load_latest_1a(cfg)
            comparison = compare_task1a_task1b(res_1a, result) if res_1a else None
            return templates.TemplateResponse(
                request,
                "client/task1b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "1B", session),
                    "is_unlocked": True,
                    "result": result,
                    "comparison": comparison,
                    "error": None,
                },
            )
        except Exception as exc:
            await _report_best_effort(
                session,
                ClientRunReportRequest(task_id="1B", status="aborted", summary=str(exc)),
            )
            return templates.TemplateResponse(
                request,
                "client/task1b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "1B", session),
                    "is_unlocked": True,
                    "result": _load_latest_1b(cfg),
                    "comparison": None,
                    "error": str(exc),
                },
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @fastapi_app.get("/tasks/2a", response_class=HTMLResponse)
    async def task2a_page(request: Request) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(
            request,
            "client/task2a.html",
            {
                **_base_ctx(bootstrap, is_offline, "2A", session),
                "is_unlocked": "2A" in bootstrap.unlocked_tasks,
                "result": _load_latest_2a(cfg),
                "error": None,
            },
        )

    @fastapi_app.post("/tasks/2a/run", response_class=HTMLResponse)
    async def task2a_run(request: Request) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if "2A" not in bootstrap.unlocked_tasks:
            return Response(status_code=status.HTTP_403_FORBIDDEN, content="Aufgabe 2A gesperrt.")
        effective_key, access_status = await _check_access_for_run(session, bootstrap)
        if not access_status.ok:
            return templates.TemplateResponse(
                request,
                "client/task2a.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2A", session),
                    "is_unlocked": True,
                    "result": _load_latest_2a(cfg),
                    "error": f"{access_status.message} {access_status.hint}".strip(),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        await _report_best_effort(session, ClientRunReportRequest(task_id="2A", status="running"))
        try:
            result = await runner.run_2a(bootstrap, cfg, openproject_api_key=effective_key)
            await _report_best_effort(
                session,
                ClientRunReportRequest(
                    task_id="2A",
                    status="completed",
                    is_valid=True,
                    selected_method=result.selected_method.method_name,
                    total_effort_days=result.validation_report.total_effort_days,
                    buffer_days=result.validation_report.buffer_days,
                    duration_sec=result.duration_sec,
                ),
            )
            return templates.TemplateResponse(
                request,
                "client/task2a.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2A", session),
                    "is_unlocked": True,
                    "result": result,
                    "error": None,
                },
            )
        except PlanValidationError as exc:
            await _report_best_effort(
                session,
                ClientRunReportRequest(
                    task_id="2A",
                    status="validation_error",
                    is_valid=False,
                    selected_method=exc.result.selected_method.method_name,
                    total_effort_days=exc.validation_report.total_effort_days,
                    buffer_days=exc.validation_report.buffer_days,
                    duration_sec=exc.result.duration_sec,
                ),
            )
            return templates.TemplateResponse(
                request,
                "client/task2a.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2A", session),
                    "is_unlocked": True,
                    "result": exc.result,
                    "error": str(exc),
                },
            )
        except Exception as exc:
            return templates.TemplateResponse(
                request,
                "client/task2a.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2A", session),
                    "is_unlocked": True,
                    "result": _load_latest_2a(cfg),
                    "error": str(exc),
                },
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def _report_from_snapshot(
        task_id: TaskId,
        snap: PlanningRunSnapshot,
    ) -> ClientRunReportRequest:
        st = snap.state
        rep = st.get("validation_report") or {}
        method = (st.get("selected_method") or {}).get("method_name")
        run_status: RunStatus = "waiting_hitl" if snap.status == "interrupted" else "completed"
        if snap.status == "completed" and st.get("approval_status") in {"abort", "reject"}:
            run_status = "aborted"
        return ClientRunReportRequest(
            task_id=task_id,
            status=run_status,
            is_valid=rep.get("is_valid"),
            selected_method=method,
            total_effort_days=rep.get("total_effort_days"),
            buffer_days=rep.get("buffer_days"),
            revision_count=st.get("revision_count"),
        )

    @fastapi_app.get("/tasks/2b", response_class=HTMLResponse)
    async def task2b_page(request: Request, thread_id: str = "run-2b") -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        snap = fastapi_app.state.latest_snapshots.get(thread_id)
        return templates.TemplateResponse(
            request,
            "client/task2b.html",
            {
                **_base_ctx(bootstrap, is_offline, "2B", session),
                "is_unlocked": "2B" in bootstrap.unlocked_tasks,
                "thread_id": thread_id,
                "snapshot": snap,
                "error": None,
            },
        )

    @fastapi_app.post("/tasks/2b/start", response_class=HTMLResponse)
    async def task2b_start(
        request: Request,
        thread_id: str = Form("run-2b"),
        execution_mode: ExecutionMode = Form("dry_run"),  # noqa: B008
    ) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if "2B" not in bootstrap.unlocked_tasks:
            return Response(status_code=status.HTTP_403_FORBIDDEN, content="Aufgabe 2B gesperrt.")
        needed = ("read",) if execution_mode == "dry_run" else ("read", "create", "edit")
        effective_key, access_status = await _check_access_for_run(
            session, bootstrap, required_permissions=needed
        )
        if not access_status.ok:
            return templates.TemplateResponse(
                request,
                "client/task2b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2B", session),
                    "is_unlocked": True,
                    "thread_id": thread_id.strip(),
                    "snapshot": fastapi_app.state.latest_snapshots.get(thread_id.strip()),
                    "error": f"{access_status.message} {access_status.hint}".strip(),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        await _report_best_effort(session, ClientRunReportRequest(task_id="2B", status="running"))
        try:
            snap = await runner.start_2b(
                bootstrap,
                cfg,
                thread_id=thread_id.strip(),
                execution_mode=execution_mode,
                openproject_api_key=effective_key,
            )
            fastapi_app.state.latest_snapshots[thread_id.strip()] = snap
            await _report_best_effort(session, _report_from_snapshot("2B", snap))
            return templates.TemplateResponse(
                request,
                "client/task2b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2B", session),
                    "is_unlocked": True,
                    "thread_id": thread_id.strip(),
                    "snapshot": snap,
                    "error": None,
                },
            )
        except Exception as exc:
            return templates.TemplateResponse(
                request,
                "client/task2b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2B", session),
                    "is_unlocked": True,
                    "thread_id": thread_id.strip(),
                    "snapshot": None,
                    "error": str(exc),
                },
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @fastapi_app.post("/tasks/2b/resume", response_class=HTMLResponse)
    async def task2b_resume(
        request: Request,
        thread_id: str = Form(...),
        action: str = Form(...),
        feedback: str = Form(""),
        forced_method: str = Form(""),
    ) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if "2B" not in bootstrap.unlocked_tasks:
            return Response(status_code=status.HTTP_403_FORBIDDEN, content="Aufgabe 2B gesperrt.")
        previous = fastapi_app.state.latest_snapshots.get(thread_id)
        dry_run = previous is not None and previous.state.get("execution_mode") == "dry_run"
        needed = ("read",) if dry_run else ("read", "create", "edit")
        effective_key, access_status = await _check_access_for_run(
            session, bootstrap, required_permissions=needed
        )
        if not access_status.ok:
            return templates.TemplateResponse(
                request,
                "client/task2b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2B", session),
                    "is_unlocked": True,
                    "thread_id": thread_id,
                    "snapshot": fastapi_app.state.latest_snapshots.get(thread_id),
                    "error": f"{access_status.message} {access_status.hint}".strip(),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        decision: dict[str, Any] = {"action": action, "feedback": feedback}
        if forced_method.strip():
            decision["forced_method"] = forced_method.strip()
        try:
            snap = await runner.resume_2b(
                bootstrap,
                cfg,
                thread_id=thread_id,
                decision=decision,
                openproject_api_key=effective_key,
            )
            fastapi_app.state.latest_snapshots[thread_id] = snap
            await _report_best_effort(session, _report_from_snapshot("2B", snap))
            return templates.TemplateResponse(
                request,
                "client/task2b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2B", session),
                    "is_unlocked": True,
                    "thread_id": thread_id,
                    "snapshot": snap,
                    "error": None,
                },
            )
        except Exception as exc:
            return templates.TemplateResponse(
                request,
                "client/task2b.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2B", session),
                    "is_unlocked": True,
                    "thread_id": thread_id,
                    "snapshot": fastapi_app.state.latest_snapshots.get(thread_id),
                    "error": str(exc),
                },
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @fastapi_app.get("/tasks/2c", response_class=HTMLResponse)
    async def task2c_page(request: Request, thread_id: str = "run-2b") -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        checkpoints = await runner.history_2c(cfg, thread_id=thread_id)
        return templates.TemplateResponse(
            request,
            "client/task2c.html",
            {
                **_base_ctx(bootstrap, is_offline, "2C", session),
                "is_unlocked": "2C" in bootstrap.unlocked_tasks,
                "thread_id": thread_id,
                "checkpoints": checkpoints,
                "replay_result": fastapi_app.state.latest_replay,
                "comparison": fastapi_app.state.latest_comparison,
                "info_message": None,
                "error": None,
            },
        )

    @fastapi_app.post("/tasks/2c/resume", response_class=HTMLResponse)
    async def task2c_resume(request: Request, thread_id: str = Form("run-2b")) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if "2C" not in bootstrap.unlocked_tasks:
            return Response(status_code=status.HTTP_403_FORBIDDEN, content="Aufgabe 2C gesperrt.")
        effective_key, access_status = await _check_access_for_run(session, bootstrap)
        if not access_status.ok:
            checkpoints = await runner.history_2c(cfg, thread_id=thread_id)
            return templates.TemplateResponse(
                request,
                "client/task2c.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2C", session),
                    "is_unlocked": True,
                    "thread_id": thread_id,
                    "checkpoints": checkpoints,
                    "replay_result": fastapi_app.state.latest_replay,
                    "comparison": fastapi_app.state.latest_comparison,
                    "info_message": None,
                    "error": f"{access_status.message} {access_status.hint}".strip(),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        snap = await runner.resume_2b(
            bootstrap,
            cfg,
            thread_id=thread_id,
            decision={"action": "approve"},
            openproject_api_key=effective_key,
        )
        fastapi_app.state.latest_snapshots[thread_id] = snap
        await _report_best_effort(session, _report_from_snapshot("2C", snap))
        checkpoints = await runner.history_2c(cfg, thread_id=thread_id)
        return templates.TemplateResponse(
            request,
            "client/task2c.html",
            {
                **_base_ctx(bootstrap, is_offline, "2C", session),
                "is_unlocked": True,
                "thread_id": thread_id,
                "checkpoints": checkpoints,
                "replay_result": fastapi_app.state.latest_replay,
                "comparison": fastapi_app.state.latest_comparison,
                "info_message": f"Thread '{thread_id}' fortgesetzt (Status: {snap.status}).",
                "error": None,
            },
        )

    @fastapi_app.post("/tasks/2c/replay", response_class=HTMLResponse)
    async def task2c_replay(
        request: Request,
        thread_id: str = Form(...),
        checkpoint_id: str = Form(...),
    ) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if "2C" not in bootstrap.unlocked_tasks:
            return Response(status_code=status.HTTP_403_FORBIDDEN, content="Aufgabe 2C gesperrt.")
        effective_key, access_status = await _check_access_for_run(session, bootstrap)
        if not access_status.ok:
            checkpoints = await runner.history_2c(cfg, thread_id=thread_id)
            return templates.TemplateResponse(
                request,
                "client/task2c.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2C", session),
                    "is_unlocked": True,
                    "thread_id": thread_id,
                    "checkpoints": checkpoints,
                    "replay_result": fastapi_app.state.latest_replay,
                    "comparison": fastapi_app.state.latest_comparison,
                    "info_message": None,
                    "error": f"{access_status.message} {access_status.hint}".strip(),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        replay_res = await runner.replay_2c(
            bootstrap,
            cfg,
            thread_id=thread_id,
            checkpoint_id=checkpoint_id,
            openproject_api_key=effective_key,
        )
        fastapi_app.state.latest_replay = replay_res
        checkpoints = await runner.history_2c(cfg, thread_id=thread_id)
        return templates.TemplateResponse(
            request,
            "client/task2c.html",
            {
                **_base_ctx(bootstrap, is_offline, "2C", session),
                "is_unlocked": True,
                "thread_id": thread_id,
                "checkpoints": checkpoints,
                "replay_result": replay_res,
                "comparison": fastapi_app.state.latest_comparison,
                "info_message": "Dry-Run-Replay erfolgreich abgeschlossen.",
                "error": None,
            },
        )

    @fastapi_app.post("/tasks/2c/fork", response_class=HTMLResponse)
    async def task2c_fork(
        request: Request,
        thread_id: str = Form(...),
        new_method: str = Form(...),
    ) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if "2C" not in bootstrap.unlocked_tasks:
            return Response(status_code=status.HTTP_403_FORBIDDEN, content="Aufgabe 2C gesperrt.")
        effective_key, access_status = await _check_access_for_run(session, bootstrap)
        if not access_status.ok:
            checkpoints = await runner.history_2c(cfg, thread_id=thread_id)
            return templates.TemplateResponse(
                request,
                "client/task2c.html",
                {
                    **_base_ctx(bootstrap, is_offline, "2C", session),
                    "is_unlocked": True,
                    "thread_id": thread_id,
                    "checkpoints": checkpoints,
                    "replay_result": fastapi_app.state.latest_replay,
                    "comparison": fastapi_app.state.latest_comparison,
                    "info_message": None,
                    "error": f"{access_status.message} {access_status.hint}".strip(),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        orig_snap: PlanningRunSnapshot | None = fastapi_app.state.latest_snapshots.get(thread_id)
        fork_res = await runner.fork_2c(
            bootstrap,
            cfg,
            thread_id=thread_id,
            new_method=new_method.strip(),
            openproject_api_key=effective_key,
        )
        comparison: EightCriteriaComparison | None = None
        if orig_snap is not None and orig_snap.state.get("current_plan"):
            ctx = ProjectContext.model_validate(
                orig_snap.state.get("project_context")
                or {"project_id": bootstrap.openproject.project_id}
            )
            plan_a = ProjectPlan.model_validate(orig_snap.state["current_plan"])
            plan_b = ProjectPlan.model_validate(fork_res.snapshot.state["current_plan"])
            report_a = validate_project_plan(
                plan_a,
                ctx,
                current_date=bootstrap.scenario.current_date,
                remaining_workdays=bootstrap.scenario.remaining_workdays,
            )
            report_b = validate_project_plan(
                plan_b,
                ctx,
                current_date=bootstrap.scenario.current_date,
                remaining_workdays=bootstrap.scenario.remaining_workdays,
            )
            comparison = compare_plans_eight_criteria(
                plan_a,
                report_a,
                plan_b,
                report_b,
                plan_a_label="Original",
                plan_b_label=f"Fork ({fork_res.forced_method})",
                client_settings=cfg if cfg.llm_api_key.strip() else None,
            )
            fastapi_app.state.latest_comparison = comparison

        checkpoints = await runner.history_2c(cfg, thread_id=thread_id)
        return templates.TemplateResponse(
            request,
            "client/task2c.html",
            {
                **_base_ctx(bootstrap, is_offline, "2C", session),
                "is_unlocked": True,
                "thread_id": thread_id,
                "checkpoints": checkpoints,
                "replay_result": fastapi_app.state.latest_replay,
                "comparison": comparison or fastapi_app.state.latest_comparison,
                "info_message": f"Fork mit Methode '{fork_res.forced_method}' erstellt (dry_run).",
                "error": None,
            },
        )

    return fastapi_app


app = create_client_app()
