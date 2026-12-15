"""FastAPI workshop server application with manual participant management, SSE, and API."""

from __future__ import annotations

import asyncio
import runpy
import sqlite3
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from openproject_chain import __version__
from openproject_chain.config import ServerSettings, get_server_settings
from openproject_chain.domain.calendar_utils import compute_deadline_date
from openproject_chain.schemas.api import (
    TASK_IDS,
    ClientBootstrapResponse,
    ClientLoginRequest,
    ClientRecoveryRequest,
    ClientRunReportRequest,
    ClientSessionResponse,
    CourseProject,
    InstructorDashboardResponse,
    InstructorParticipantCreateRequest,
    InstructorParticipantUpdateRequest,
    InstructorSeedRequest,
    InstructorTaskToggleRequest,
    OpenProjectBootstrapConfig,
    OpenProjectIdentityUpdate,
    ProjectResetRequestCreate,
    ProjectResetRequestRecord,
    ScenarioBootstrapConfig,
    SSEEventPayload,
    TaskId,
)
from openproject_chain.server.database import (
    DuplicateDisplayNameError,
    DuplicateProjectAssignmentError,
    ParticipantRecord,
    ServerDatabase,
)
from openproject_chain.server.poll_routes import register_poll_api
from openproject_chain.server.poll_service import PollService
from openproject_chain.server.poll_ui_routes import register_poll_ui
from openproject_chain.server.polls import PollRepository
from openproject_chain.server.provisioning import (
    OpenProjectProvisioner,
    ProjectProvisioner,
    execute_reset_request,
    reject_reset_request,
    seed_stage_2_for_all_participants,
)
from openproject_chain.server.security import (
    INSTRUCTOR_SESSION_COOKIE,
    RateLimiter,
    create_instructor_session_token,
    generate_session_token,
    hash_token,
    is_https_request,
    resolve_client_ip,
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
    course_projects: list[CourseProject],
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
            course_projects=course_projects,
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
        client_ip = resolve_client_ip(
            request.headers.get("x-forwarded-for"),
            request.headers.get("x-real-ip"),
            request.client.host if request.client else None,
        )
        if not limiter.check_and_record(f"{bucket}:{client_ip}"):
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
        """Return service health status after checking database write access."""
        try:
            db.check_writable()
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Server database is not writable.",
            ) from exc
        return {"status": "ok", "service": "server", "version": __version__}

    @fastapi_app.post("/api/v1/client/login", response_model=ClientSessionResponse)
    def login_client(
        body: ClientLoginRequest,
        request: Request,
    ) -> ClientSessionResponse:
        """Create a persistent client identity without allowing name-based reentry."""
        _enforce_rate_limit(request, "login")
        if db.display_name_exists(body.display_name):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Dieser Benutzername ist bereits vergeben.",
            )
        raw_token = generate_session_token()
        try:
            participant = db.create_participant(
                body.display_name,
                project_id=0,
                project_identifier="",
                project_name="Noch kein Projekt zugewiesen",
                session_token_hash=hash_token(raw_token),
            )
        except (DuplicateDisplayNameError, DuplicateProjectAssignmentError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        bootstrap = _build_bootstrap_response(
            participant, cfg, db.get_unlocked_tasks(), db.list_course_projects(participant.id)
        )
        return ClientSessionResponse(
            **bootstrap.model_dump(),
            session_token=raw_token,
        )

    @fastapi_app.put("/api/v1/client/openproject-identity", response_model=ParticipantRecord)
    def set_client_openproject_identity(
        body: OpenProjectIdentityUpdate,
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> ParticipantRecord:
        """Record or clear the OpenProject identity verified by this client."""
        if (body.user_id is None) != (body.login is None or not body.login):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Benutzer-ID und Benutzername müssen gemeinsam gesetzt werden.",
            )
        try:
            allowed = {p.project_id: p for p in db.list_course_projects(participant.id)}
            projects = [
                p.model_copy(
                    update={
                        "project_name": allowed[p.project_id].project_name,
                        "project_identifier": allowed[p.project_id].project_identifier,
                    }
                )
                for p in body.projects
                if p.project_id in allowed
            ]
            updated = db.update_openproject_identity(
                participant.id,
                body.user_id,
                body.login,
                cfg.openproject_base_url.rstrip("/"),
                projects=projects if body.user_id is not None else [],
            )
            if body.selected_project_id is not None:
                if body.selected_project_id not in {p.project_id for p in projects}:
                    raise ValueError(
                        "Das ausgewählte Projekt wurde nicht als Kursprojekt gemeldet."
                    )
                updated = db.assign_course_project(participant.id, body.selected_project_id)
            return updated
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @fastapi_app.post("/api/v1/client/recover", response_model=ClientSessionResponse)
    def recover_client(body: ClientRecoveryRequest, request: Request) -> ClientSessionResponse:
        """Redeem an instructor-issued code exactly once for an existing profile."""
        _enforce_rate_limit(request, "login")
        raw_token = generate_session_token()
        participant = db.redeem_recovery_token(
            hash_token(body.recovery_code.strip()), hash_token(raw_token)
        )
        if participant is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Ungültiger Wiederherstellungscode.",
            )
        bootstrap = _build_bootstrap_response(
            participant, cfg, db.get_unlocked_tasks(), db.list_course_projects(participant.id)
        )
        return ClientSessionResponse(**bootstrap.model_dump(), session_token=raw_token)

    @fastapi_app.get("/api/v1/client/bootstrap", response_model=ClientBootstrapResponse)
    def get_client_bootstrap(
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> ClientBootstrapResponse:
        """Return current OpenProject config, scenario settings, and unlocked tasks."""
        return _build_bootstrap_response(
            participant, cfg, db.get_unlocked_tasks(), db.list_course_projects(participant.id)
        )

    @fastapi_app.get("/api/v1/client/events")
    async def client_events(
        request: Request,
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> EventSourceResponse:
        """Stream live task_unlocked / task_locked / announcement SSE events."""

        async def _event_generator() -> AsyncIterator[dict[str, str]]:
            async with sse_bus.subscribe() as queue:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                        if payload.event in {"progress_updated", "project_reset_requested"}:
                            continue
                        if (
                            payload.participant_id is not None
                            and payload.participant_id != participant.id
                        ):
                            continue
                        yield {
                            "event": payload.event,
                            "data": payload.model_dump_json(),
                        }
                    except TimeoutError:
                        continue

        return EventSourceResponse(_event_generator(), ping=15)

    @fastapi_app.post("/api/v1/client/runs")
    async def report_client_run(
        body: ClientRunReportRequest,
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> dict[str, Any]:
        """Record a client workflow run status for the instructor live matrix."""
        db.record_task_run(participant.id, body)
        await sse_bus.broadcast(
            SSEEventPayload(
                event="progress_updated",
                task_id=body.task_id,
                unlocked_tasks=db.get_unlocked_tasks(),
                timestamp=datetime.now(UTC),
            )
        )
        return {
            "status": "recorded",
            "participant_id": participant.id,
            "task_id": body.task_id,
            "run_status": body.status,
        }

    def _help_content() -> tuple[dict[str, Any], dict[str, Any]]:
        source = Path("server_resources/help.py")
        if not source.is_file():
            raise HTTPException(status_code=503, detail="Aufgabenhilfen nicht installiert.")
        content = runpy.run_path(str(source))
        return content["HINTS"], content["SOLUTIONS"]

    def _require_unlocked_task(task_id: str) -> TaskId:
        if task_id not in TASK_IDS:
            raise HTTPException(status_code=404, detail="Keine Hilfen für diese Aufgabe.")
        if task_id not in db.get_unlocked_tasks():
            raise HTTPException(status_code=403, detail="Aufgabe noch nicht freigeschaltet.")
        return cast(TaskId, task_id)

    @fastapi_app.get("/api/v1/client/tasks/{task_id}/help")
    def task_help_status(
        task_id: str,
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> dict[str, Any]:
        tid = _require_unlocked_task(task_id)
        hints, solutions = _help_content()
        unlocked = db.get_task_help(participant.id, tid)
        unlocked_count = len(unlocked["hints"]) + (1 if unlocked["solution_unlocked_at"] else 0)
        return {
            "hints": [
                {**entry, "text": hints[tid][entry["number"] - 1]} for entry in unlocked["hints"]
            ],
            "solution": solutions[tid] if unlocked["solution_unlocked_at"] else None,
            "solution_unlocked_at": unlocked["solution_unlocked_at"],
            "total_hints": 4,
            "unlocked_count": unlocked_count,
        }

    @fastapi_app.post("/api/v1/client/tasks/{task_id}/hints/{number}")
    async def unlock_task_hint(
        task_id: str,
        number: int,
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> dict[str, Any]:
        tid = _require_unlocked_task(task_id)
        if number not in (1, 2, 3, 4):
            raise HTTPException(status_code=404, detail="Unbekannter Tipp.")
        if number == 4:
            current = db.get_task_help(participant.id, tid)
            if len(current["hints"]) < 3:
                raise HTTPException(
                    status_code=409,
                    detail="Tipps müssen der Reihe nach freigeschaltet werden.",
                )
            db.unlock_task_help(participant.id, tid)
        else:
            try:
                db.unlock_task_help(participant.id, tid, hint_number=number)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        await sse_bus.broadcast(
            SSEEventPayload(
                event="progress_updated",
                task_id=tid,
                unlocked_tasks=db.get_unlocked_tasks(),
                timestamp=datetime.now(UTC),
            )
        )
        return task_help_status(tid, participant)

    @fastapi_app.post("/api/v1/client/tasks/{task_id}/solution")
    async def unlock_task_solution(
        task_id: str,
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> dict[str, Any]:
        tid = _require_unlocked_task(task_id)
        current = db.get_task_help(participant.id, tid)
        if len(current["hints"]) < 3:
            raise HTTPException(
                status_code=409,
                detail="Tipps müssen der Reihe nach freigeschaltet werden.",
            )
        db.unlock_task_help(participant.id, tid)
        await sse_bus.broadcast(
            SSEEventPayload(
                event="progress_updated",
                task_id=tid,
                unlocked_tasks=db.get_unlocked_tasks(),
                timestamp=datetime.now(UTC),
            )
        )
        return task_help_status(tid, participant)

    @fastapi_app.post("/api/v1/instructor/login")
    def instructor_login(
        body: InstructorLoginRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        """Authenticate instructor and set signed HttpOnly session cookie."""
        _enforce_rate_limit(request, "instructor_login")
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
            secure=is_https_request(request.url.scheme, request.headers.get("x-forwarded-proto")),
            max_age=43_200,
        )
        return {"authenticated": True, "username": body.username}

    @fastapi_app.post("/api/v1/instructor/logout")
    def instructor_logout(response: Response) -> dict[str, bool]:
        """Clear the instructor session cookie."""
        response.delete_cookie(key=INSTRUCTOR_SESSION_COOKIE)
        return {"authenticated": False}

    @fastapi_app.get("/api/v1/instructor/events")
    async def instructor_events(
        request: Request,
        _instructor: str = Depends(_require_instructor),
    ) -> EventSourceResponse:
        async def events() -> AsyncIterator[dict[str, str]]:
            async with sse_bus.subscribe() as queue:
                while not await request.is_disconnected():
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=15)
                        yield {"event": payload.event, "data": payload.model_dump_json()}
                    except TimeoutError:
                        continue

        return EventSourceResponse(events(), ping=15)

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
        stage_2_summary = (
            await asyncio.to_thread(seed_stage_2_for_all_participants, db, prov)
            if typed_task_id == "2A" and body.unlocked
            else None
        )
        event_payload = SSEEventPayload(
            event="task_unlocked" if body.unlocked else "task_locked",
            task_id=typed_task_id,
            unlocked_tasks=unlocked_tasks,
            timestamp=datetime.now(UTC),
        )
        notified = await sse_bus.broadcast(event_payload)
        payload: dict[str, Any] = {
            "task_id": typed_task_id,
            "unlocked": body.unlocked,
            "unlocked_tasks": unlocked_tasks,
            "notified_clients": notified,
        }
        if stage_2_summary is not None:
            payload["stage_2_seeding"] = stage_2_summary
        return payload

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
                reserve_project=True,
            )
        except (DuplicateDisplayNameError, DuplicateProjectAssignmentError) as exc:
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
                reserve_project=True,
            )
        except (DuplicateDisplayNameError, DuplicateProjectAssignmentError) as exc:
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
        response: Response,
        _instructor: str = Depends(_require_instructor),
    ) -> dict[str, Any]:
        """Revoke a session and issue a one-time recovery code for device switching."""
        recovery_code = generate_session_token()
        if not db.issue_recovery_token(participant_id, hash_token(recovery_code)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Participant {participant_id} not found.",
            )
        response.headers["Cache-Control"] = "no-store"
        return {"reset": True, "participant_id": participant_id, "recovery_code": recovery_code}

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

        seen_projects: set[int] = set()
        results = []
        for p in targets:
            if p.project_id <= 0 or p.project_id in seen_projects:
                continue
            seen_projects.add(p.project_id)
            results.append(prov.seed_project(p.project_id, body.action).model_dump(mode="json"))
        return {
            "action": body.action,
            "count": len(results),
            "results": results,
        }

    @fastapi_app.get("/api/v1/client/project-reset")
    def get_client_project_reset(
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> dict[str, Any]:
        """Return the latest project reset request for the authenticated participant."""
        latest = db.get_latest_reset_request(participant.id)
        return {"request": latest.model_dump(mode="json") if latest is not None else None}

    @fastapi_app.post(
        "/api/v1/client/project-reset",
        response_model=ProjectResetRequestRecord,
    )
    async def request_client_project_reset(
        body: ProjectResetRequestCreate,
        participant: ParticipantRecord = Depends(_require_client),  # noqa: B008
    ) -> ProjectResetRequestRecord:
        """Create a project reset request and notify the instructor dashboard via SSE."""
        if participant.project_id <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Kein OpenProject-Projekt zugewiesen.",
            )
        req = db.create_reset_request(
            participant.id,
            participant.project_id,
            participant.project_name,
            body.reason,
        )
        await sse_bus.broadcast(
            SSEEventPayload(
                event="project_reset_requested",
                participant_id=participant.id,
                project_id=participant.project_id,
                reset_request_id=req.id,
                reset_status=req.status,
                unlocked_tasks=db.get_unlocked_tasks(),
                message=(
                    f"{participant.display_name} hat einen Reset für "
                    f"Projekt #{participant.project_id} angefragt."
                ),
                timestamp=datetime.now(UTC),
            )
        )
        return req

    @fastapi_app.get(
        "/api/v1/instructor/reset-requests",
        response_model=list[ProjectResetRequestRecord],
    )
    def list_instructor_reset_requests(
        _instructor: str = Depends(_require_instructor),
    ) -> list[ProjectResetRequestRecord]:
        """List all participant project reset requests."""
        return db.list_reset_requests()

    @fastapi_app.post(
        "/api/v1/instructor/reset-requests/{request_id}/execute",
        response_model=ProjectResetRequestRecord,
    )
    async def execute_instructor_reset_request(
        request_id: int,
        _instructor: str = Depends(_require_instructor),
    ) -> ProjectResetRequestRecord:
        """Reset only the requesting participant's OpenProject project to initial Stage 1."""
        try:
            completed = await execute_reset_request(db, prov, sse_bus, request_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Projekt-Reset fehlgeschlagen: {exc}",
            ) from exc
        if completed is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reset-Anfrage {request_id} nicht gefunden.",
            )
        return completed

    @fastapi_app.post(
        "/api/v1/instructor/reset-requests/{request_id}/reject",
        response_model=ProjectResetRequestRecord,
    )
    async def reject_instructor_reset_request(
        request_id: int,
        _instructor: str = Depends(_require_instructor),
    ) -> ProjectResetRequestRecord:
        """Reject a participant's project reset request."""
        rejected = await reject_reset_request(db, sse_bus, request_id)
        if rejected is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reset-Anfrage {request_id} nicht gefunden.",
            )
        return rejected

    return fastapi_app


app = create_server_app()
