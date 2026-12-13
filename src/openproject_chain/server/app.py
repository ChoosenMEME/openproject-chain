"""FastAPI workshop server application with manual participant management, SSE, and API."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from openproject_chain import __version__
from openproject_chain.config import ServerSettings, get_server_settings
from openproject_chain.domain.calendar_utils import compute_deadline_date
from openproject_chain.schemas.api import (
    TASK_IDS,
    AvailableProject,
    ClientBootstrapResponse,
    ClientLoginRequest,
    ClientRunReportRequest,
    ClientSessionResponse,
    InstructorDashboardResponse,
    InstructorParticipantCreateRequest,
    InstructorParticipantUpdateRequest,
    InstructorSeedRequest,
    InstructorTaskToggleRequest,
    OpenProjectBootstrapConfig,
    ScenarioBootstrapConfig,
    SSEEventPayload,
    TaskId,
)
from openproject_chain.server.database import (
    DuplicateDisplayNameError,
    ParticipantRecord,
    ProjectUnavailableError,
    ServerDatabase,
)
from openproject_chain.server.poll_routes import register_poll_api
from openproject_chain.server.poll_service import PollService
from openproject_chain.server.poll_ui_routes import register_poll_ui
from openproject_chain.server.polls import PollRepository
from openproject_chain.server.provisioning import OpenProjectProvisioner, ProjectProvisioner
from openproject_chain.server.security import (
    INSTRUCTOR_SESSION_COOKIE,
    RateLimiter,
    create_instructor_session_token,
    generate_session_token,
    hash_token,
    verify_instructor_session_token,
    verify_password,
)
from openproject_chain.server.sse import SSEBroadcaster
from openproject_chain.server.ui_routes import register_instructor_ui
from openproject_chain.ui.templating import mount_ui_static


class InstructorLoginRequest(BaseModel):
    """Credentials payload for instructor authentication."""

    username: str
    password: str


def _build_bootstrap_response(
    participant: ParticipantRecord,
    settings: ServerSettings,
    unlocked_tasks: list[TaskId],
) -> ClientBootstrapResponse:
    deadline_date = compute_deadline_date(
        settings.scenario_current_date,
        settings.remaining_workdays,
    )
    return ClientBootstrapResponse(
        participant_id=participant.id,
        display_name=participant.display_name,
        openproject=OpenProjectBootstrapConfig(
            base_url=settings.openproject_base_url.rstrip("/"),
            mcp_path=settings.openproject_mcp_path,
            mcp_url=settings.openproject_mcp_url,
            mcp_transport=settings.mcp_server_transport,
            project_id=participant.project_id,
            project_identifier=participant.project_identifier,
            project_name=participant.project_name,
        ),
        scenario=ScenarioBootstrapConfig(
            current_date=settings.scenario_current_date,
            remaining_workdays=settings.remaining_workdays,
            hours_per_workday=settings.hours_per_workday,
            max_revisions=settings.max_revisions,
            deadline_date=deadline_date,
        ),
        unlocked_tasks=unlocked_tasks,
    )


def create_server_app(
    settings: ServerSettings | None = None,
    *,
    database: ServerDatabase | None = None,
    provisioner: ProjectProvisioner | None = None,
    broadcaster: SSEBroadcaster | None = None,
    rate_limiter: RateLimiter | None = None,
) -> FastAPI:
    """Create and configure the FastAPI workshop server application."""
    cfg = settings or get_server_settings()
    db = database or ServerDatabase(cfg.server_db_path)
    prov: ProjectProvisioner = provisioner or OpenProjectProvisioner(cfg)
    sse_bus = broadcaster or SSEBroadcaster()
    limiter = rate_limiter or RateLimiter(max_requests=30, window_seconds=60.0)

    fastapi_app = FastAPI(title="OpenProject-Chain Workshop Server", version=__version__)
    fastapi_app.state.settings = cfg
    fastapi_app.state.database = db
    fastapi_app.state.provisioner = prov
    fastapi_app.state.broadcaster = sse_bus
    fastapi_app.state.rate_limiter = limiter
    poll_service = PollService(PollRepository(db), sse_bus, SSEBroadcaster())
    fastapi_app.state.poll_service = poll_service
    mount_ui_static(fastapi_app)
    register_instructor_ui(fastapi_app)
    register_poll_ui(fastapi_app)

    def _enforce_rate_limit(request: Request, bucket: str) -> None:
        client_host = request.client.host if request.client else "unknown"
        if not limiter.check_and_record(f"{bucket}:{client_host}"):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please wait a moment and try again.",
            )

    def _require_client(
        authorization: str | None = Header(default=None),
    ) -> ParticipantRecord:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing or invalid Bearer token.",
            )
        token = authorization.removeprefix("Bearer ").strip()
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Empty Bearer token.",
            )
        participant = db.get_participant_by_token_hash(hash_token(token))
        if participant is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session token.",
            )
        return participant

    def _require_instructor(request: Request) -> str:
        cookie_token = request.cookies.get(INSTRUCTOR_SESSION_COOKIE, "")
        username = verify_instructor_session_token(cookie_token, cfg.session_secret_key)
        if username is None or username != cfg.instructor_username:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Instructor authentication required.",
            )
        return username

    register_poll_api(fastapi_app, poll_service, _require_client, _require_instructor)

    @fastapi_app.get("/health")
    def health() -> dict[str, str]:
        """Return service health status."""
        return {"status": "ok", "service": "server", "version": __version__}

    @fastapi_app.get("/api/v1/client/available-projects", response_model=list[AvailableProject])
    def available_client_projects() -> list[AvailableProject]:
        """List prepared projects that can be claimed at first login."""
        return db.list_available_projects()

    @fastapi_app.post("/api/v1/client/login", response_model=ClientSessionResponse)
    def login_client(
        body: ClientLoginRequest,
        request: Request,
    ) -> ClientSessionResponse:
        """Log in by existing name or claim a prepared project with a chosen name."""
        _enforce_rate_limit(request, "login")
        participant = db.get_participant_by_display_name(body.display_name)
        if participant is None:
            if body.project_id is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=(
                        "Name unbekannt. Bitte ein verfügbares Projekt für die "
                        "Registrierung wählen."
                    ),
                )
            raw_token = generate_session_token()
            try:
                participant = db.claim_project(
                    body.project_id, body.display_name, hash_token(raw_token)
                )
            except (ProjectUnavailableError, DuplicateDisplayNameError) as exc:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
            bootstrap = _build_bootstrap_response(participant, cfg, db.get_unlocked_tasks())
            return ClientSessionResponse(**bootstrap.model_dump(), session_token=raw_token)
        if body.project_id is not None and body.project_id != participant.project_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Dieser Anzeigename gehört zu einem anderen Projekt.",
            )
        if participant.has_active_session:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Für diesen Teilnehmer ist bereits eine aktive Session vorhanden – "
                    "bei Gerätewechsel bitte den Dozenten bitten, die Session zurückzusetzen."
                ),
            )

        raw_token = generate_session_token()
        activated = db.activate_participant_session(participant.id, hash_token(raw_token))
        if activated is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Für diesen Teilnehmer ist bereits eine aktive Session vorhanden – "
                    "bei Gerätewechsel bitte den Dozenten bitten, die Session zurückzusetzen."
                ),
            )

        bootstrap = _build_bootstrap_response(activated, cfg, db.get_unlocked_tasks())
        return ClientSessionResponse(
            **bootstrap.model_dump(),
            session_token=raw_token,
        )

    @fastapi_app.get("/api/v1/client/bootstrap", response_model=ClientBootstrapResponse)
    def get_client_bootstrap(
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> ClientBootstrapResponse:
        """Return current OpenProject config, scenario settings, and unlocked tasks."""
        return _build_bootstrap_response(participant, cfg, db.get_unlocked_tasks())

    @fastapi_app.get("/api/v1/client/events")
    async def client_events(
        request: Request,
        _participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> EventSourceResponse:
        """Stream live task_unlocked / task_locked / announcement SSE events."""

        async def _event_generator() -> AsyncIterator[dict[str, str]]:
            async with sse_bus.subscribe() as queue:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield {
                            "event": payload.event,
                            "data": payload.model_dump_json(),
                        }
                    except TimeoutError:
                        continue

        return EventSourceResponse(_event_generator(), ping=15)

    @fastapi_app.post("/api/v1/client/runs")
    def report_client_run(
        body: ClientRunReportRequest,
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> dict[str, Any]:
        """Record a client workflow run status for the instructor live matrix."""
        db.record_task_run(participant.id, body)
        return {
            "status": "recorded",
            "participant_id": participant.id,
            "task_id": body.task_id,
            "run_status": body.status,
        }

    @fastapi_app.post("/api/v1/instructor/login")
    def instructor_login(
        body: InstructorLoginRequest,
        response: Response,
    ) -> dict[str, Any]:
        """Authenticate instructor and set signed HttpOnly session cookie."""
        if body.username != cfg.instructor_username or not verify_password(
            body.password, cfg.instructor_password_hash
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid instructor credentials.",
            )
        token = create_instructor_session_token(body.username, cfg.session_secret_key)
        response.set_cookie(
            key=INSTRUCTOR_SESSION_COOKIE,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=43_200,
        )
        return {"authenticated": True, "username": body.username}

    @fastapi_app.post("/api/v1/instructor/logout")
    def instructor_logout(response: Response) -> dict[str, bool]:
        """Clear the instructor session cookie."""
        response.delete_cookie(key=INSTRUCTOR_SESSION_COOKIE)
        return {"authenticated": False}

    @fastapi_app.get(
        "/api/v1/instructor/dashboard",
        response_model=InstructorDashboardResponse,
    )
    def instructor_dashboard(
        _instructor: str = Depends(_require_instructor),
    ) -> InstructorDashboardResponse:
        """Return live participant matrix, task states, and plenary metrics."""
        return db.build_dashboard_response()

    @fastapi_app.patch("/api/v1/instructor/tasks/{task_id}")
    async def toggle_task(
        task_id: str,
        body: InstructorTaskToggleRequest,
        _instructor: str = Depends(_require_instructor),
    ) -> dict[str, Any]:
        """Unlock or lock a task stage and push an immediate SSE event to all clients."""
        if task_id not in TASK_IDS:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown task_id: {task_id!r}",
            )
        typed_task_id = cast(TaskId, task_id)
        unlocked_tasks = db.set_task_unlocked(typed_task_id, body.unlocked)
        event_payload = SSEEventPayload(
            event="task_unlocked" if body.unlocked else "task_locked",
            task_id=typed_task_id,
            unlocked_tasks=unlocked_tasks,
            timestamp=datetime.now(UTC),
        )
        notified = await sse_bus.broadcast(event_payload)
        return {
            "task_id": typed_task_id,
            "unlocked": body.unlocked,
            "unlocked_tasks": unlocked_tasks,
            "notified_clients": notified,
        }

    @fastapi_app.post(
        "/api/v1/instructor/participants",
        response_model=ParticipantRecord,
        status_code=status.HTTP_201_CREATED,
    )
    def create_participant_endpoint(
        body: InstructorParticipantCreateRequest,
        _instructor: str = Depends(_require_instructor),
    ) -> ParticipantRecord:
        """Manually create a participant and assign an OpenProject project ID."""
        try:
            return db.create_participant(
                display_name=body.display_name,
                project_id=body.project_id,
                project_identifier=body.project_identifier,
                project_name=body.project_name,
            )
        except DuplicateDisplayNameError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc

    @fastapi_app.patch(
        "/api/v1/instructor/participants/{participant_id}",
        response_model=ParticipantRecord,
    )
    def update_participant_endpoint(
        participant_id: int,
        body: InstructorParticipantUpdateRequest,
        _instructor: str = Depends(_require_instructor),
    ) -> ParticipantRecord:
        """Update a participant's display_name or OpenProject project assignment."""
        try:
            updated = db.update_participant(
                participant_id,
                display_name=body.display_name,
                project_id=body.project_id,
                project_identifier=body.project_identifier,
                project_name=body.project_name,
            )
        except DuplicateDisplayNameError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Participant {participant_id} not found.",
            )
        return updated

    @fastapi_app.post("/api/v1/instructor/participants/{participant_id}/reset-session")
    def reset_participant_session_endpoint(
        participant_id: int,
        _instructor: str = Depends(_require_instructor),
    ) -> dict[str, Any]:
        """Invalidate a participant's active session token for device switching."""
        if not db.reset_participant_session(participant_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Participant {participant_id} not found.",
            )
        return {"reset": True, "participant_id": participant_id}

    @fastapi_app.delete("/api/v1/instructor/participants/{participant_id}")
    def delete_participant_endpoint(
        participant_id: int,
        _instructor: str = Depends(_require_instructor),
    ) -> dict[str, Any]:
        """Delete a participant account."""
        deleted = db.delete_participant(participant_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Participant {participant_id} not found.",
            )
        return {"deleted": True, "participant_id": participant_id}

    @fastapi_app.post("/api/v1/instructor/seed")
    def trigger_seed(
        body: InstructorSeedRequest,
        _instructor: str = Depends(_require_instructor),
    ) -> dict[str, Any]:
        """Trigger Stage 1, Stage 2, or Reset for selected or all participant projects."""
        all_participants = db.list_participants()
        if body.participant_ids is not None:
            target_ids = set(body.participant_ids)
            targets = [p for p in all_participants if p.id in target_ids]
        else:
            targets = all_participants

        results = [
            prov.seed_project(p.project_id, body.action).model_dump(mode="json") for p in targets
        ]
        return {
            "action": body.action,
            "count": len(results),
            "results": results,
        }

    return fastapi_app


app = create_server_app()
