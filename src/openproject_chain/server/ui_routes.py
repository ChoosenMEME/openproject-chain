"""HTML routes for the Instructor Web Interface (/instructor)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal, cast
from urllib.parse import quote_plus

from fastapi import FastAPI, Form, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from openproject_chain.config import ServerSettings
from openproject_chain.schemas.api import (
    TASK_IDS,
    InstructorParticipantCreateRequest,
    InstructorParticipantUpdateRequest,
    SSEEventPayload,
    TaskId,
)
from openproject_chain.server.database import (
    DuplicateDisplayNameError,
    ServerDatabase,
)
from openproject_chain.server.provisioning import (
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
from openproject_chain.ui.templating import get_templates


def register_instructor_ui(fastapi_app: FastAPI) -> None:
    """Register HTML templates and form handlers for /instructor."""
    templates = get_templates()

    def _available_projects() -> tuple[list[Any], str | None]:
        prov: ProjectProvisioner = fastapi_app.state.provisioner
        try:
            return prov.list_projects(), None
        except Exception as exc:
            return [], f"OpenProject-Projekte konnten nicht geladen werden: {exc}"

    def _selected_project(project_id: int) -> Any:
        projects, error = _available_projects()
        if error:
            raise ValueError(error)
        project = next((item for item in projects if item.project_id == project_id), None)
        if project is None:
            raise ValueError("Das ausgewählte Projekt ist in OpenProject nicht verfügbar.")
        return project

    def _current_instructor(request: Request) -> str | None:
        cfg: ServerSettings = fastapi_app.state.settings
        cookie_token = request.cookies.get(INSTRUCTOR_SESSION_COOKIE, "")
        username = verify_instructor_session_token(cookie_token, cfg.session_secret_key)
        if username is None or username != cfg.instructor_username:
            return None
        return username

    def _render_dashboard(
        request: Request,
        instructor_username: str,
        *,
        flash_message: str | None = None,
        flash_variant: str = "success",
    ) -> HTMLResponse:
        db: ServerDatabase = fastapi_app.state.database
        dashboard = db.build_dashboard_response()
        learning_progress = db.list_learning_progress()
        participant_total = len(dashboard.participants)
        learning_stats = {}
        for task_id in TASK_IDS:
            entries = [progress.get(task_id, {}) for progress in learning_progress.values()]
            learning_stats[task_id] = {
                "started": sum(bool(entry.get("started_at")) for entry in entries),
                "completed": sum(bool(entry.get("completed_at")) for entry in entries),
                "average_hints": (
                    round(
                        sum(
                            len(entry.get("hints", []))
                            + (1 if entry.get("solution_unlocked_at") else 0)
                            for entry in entries
                        )
                        / participant_total,
                        1,
                    )
                    if participant_total
                    else 0.0
                ),
                "hint_stages": [
                    sum(
                        any(hint["number"] == number for hint in entry.get("hints", []))
                        for entry in entries
                    )
                    for number in (1, 2, 3)
                ],
                "solutions": sum(bool(entry.get("solution_unlocked_at")) for entry in entries),
            }
        projects, project_error = _available_projects()
        assignments = {
            p.project_id: p.display_name for p in dashboard.participants if p.project_id > 0
        }
        active_sessions = sum(1 for p in dashboard.participants if p.has_active_session)
        reset_requests = db.list_reset_requests()
        return templates.TemplateResponse(
            request,
            "instructor/dashboard.html",
            {
                "instructor_username": instructor_username,
                "dashboard": dashboard,
                "learning_progress": learning_progress,
                "learning_stats": learning_stats,
                "reset_requests": reset_requests,
                "projects": projects,
                "project_error": project_error,
                "assignments": assignments,
                "active_sessions": active_sessions,
                "task_ids": TASK_IDS,
                "flash_message": flash_message,
                "flash_variant": flash_variant,
            },
        )

    @fastapi_app.get("/instructor/login", response_class=HTMLResponse)
    def instructor_login_page(request: Request) -> Response:
        if _current_instructor(request) is not None:
            return RedirectResponse(url="/instructor", status_code=status.HTTP_303_SEE_OTHER)
        return templates.TemplateResponse(
            request,
            "instructor/login.html",
            {"error": None, "username": ""},
        )

    @fastapi_app.post("/instructor/login", response_class=HTMLResponse)
    def instructor_login_submit(
        request: Request,
        username: str = Form(...),
        password: str = Form(...),
    ) -> Response:
        cfg: ServerSettings = fastapi_app.state.settings
        cleaned_user = username.strip()
        limiter: RateLimiter | None = getattr(fastapi_app.state, "rate_limiter", None)
        if limiter is not None:
            client_ip = resolve_client_ip(
                request.headers.get("x-forwarded-for"),
                request.headers.get("x-real-ip"),
                request.client.host if request.client else None,
            )
            if not limiter.check_and_record(f"instructor_login:{client_ip}"):
                return templates.TemplateResponse(
                    request,
                    "instructor/login.html",
                    {
                        "error": "Zu viele Anmeldeversuche. Bitte kurz warten.",
                        "username": cleaned_user,
                    },
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                )
        if cleaned_user != cfg.instructor_username or not verify_password(
            password, cfg.instructor_password_hash
        ):
            return templates.TemplateResponse(
                request,
                "instructor/login.html",
                {
                    "error": "Anmeldung fehlgeschlagen. Bitte Benutzername und Passwort prüfen.",
                    "username": cleaned_user,
                },
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        token = create_instructor_session_token(cleaned_user, cfg.session_secret_key)
        redirect = RedirectResponse(url="/instructor", status_code=status.HTTP_303_SEE_OTHER)
        redirect.set_cookie(
            key=INSTRUCTOR_SESSION_COOKIE,
            value=token,
            httponly=True,
            samesite="lax",
            secure=is_https_request(request.url.scheme, request.headers.get("x-forwarded-proto")),
            max_age=43_200,
        )
        return redirect

    @fastapi_app.post("/instructor/logout")
    def instructor_logout_submit() -> RedirectResponse:
        redirect = RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        redirect.delete_cookie(key=INSTRUCTOR_SESSION_COOKIE)
        return redirect

    @fastapi_app.get("/instructor", response_class=HTMLResponse)
    def instructor_dashboard_page(
        request: Request,
        flash: str | None = None,
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        return _render_dashboard(request, username, flash_message=flash)

    @fastapi_app.post("/instructor/tasks/{task_id}/toggle")
    async def instructor_toggle_task_form(
        request: Request,
        task_id: str,
        unlocked: str = Form(...),
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        if task_id not in TASK_IDS:
            return RedirectResponse(
                url="/instructor?flash=Unbekannte+Aufgabenstufe",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        db: ServerDatabase = fastapi_app.state.database
        sse_bus: SSEBroadcaster = fastapi_app.state.broadcaster
        typed_task_id = cast(TaskId, task_id)
        target_state = unlocked.strip().lower() == "true"
        unlocked_tasks = db.set_task_unlocked(typed_task_id, target_state)
        stage_2_summary = (
            await asyncio.to_thread(
                seed_stage_2_for_all_participants, db, fastapi_app.state.provisioner
            )
            if typed_task_id == "2A" and target_state
            else None
        )
        await sse_bus.broadcast(
            SSEEventPayload(
                event="task_unlocked" if target_state else "task_locked",
                task_id=typed_task_id,
                unlocked_tasks=unlocked_tasks,
                timestamp=datetime.now(UTC),
            )
        )
        msg = (
            f"Aufgabe {typed_task_id} freigeschaltet."
            if target_state
            else f"Aufgabe {typed_task_id} gesperrt."
        )
        if stage_2_summary is not None:
            msg += (
                f" Stage 2 (Eskalation WP-06): {stage_2_summary['created']} neu, "
                f"{stage_2_summary['skipped']} vorhanden, "
                f"{stage_2_summary['failed']} fehlgeschlagen."
            )
        return RedirectResponse(
            url=f"/instructor?flash={quote_plus(msg)}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @fastapi_app.post("/instructor/participants/create", response_class=HTMLResponse)
    def instructor_create_participant_form(
        request: Request,
        display_name: str = Form(...),
        project_id: int = Form(...),
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        try:
            project = _selected_project(project_id)
            req = InstructorParticipantCreateRequest(
                display_name=display_name,
                project_id=project_id,
                project_identifier=project.project_identifier,
                project_name=project.project_name,
            )
            created = db.create_participant(
                display_name=req.display_name,
                project_id=req.project_id,
                project_identifier=req.project_identifier,
                project_name=req.project_name,
                reserve_project=True,
            )
        except (ValidationError, ValueError, DuplicateDisplayNameError) as exc:
            return _render_dashboard(
                request,
                username,
                flash_message=f"Teilnehmer konnte nicht angelegt werden: {exc}",
                flash_variant="danger",
            )
        return _render_dashboard(
            request,
            username,
            flash_message=(
                f"Teilnehmer '{created.display_name}' (Projekt #{created.project_id}) angelegt."
            ),
        )

    @fastapi_app.post(
        "/instructor/participants/{participant_id}/edit",
        response_class=HTMLResponse,
    )
    def instructor_edit_participant_form(
        request: Request,
        participant_id: int,
        display_name: str = Form(...),
        project_id: int = Form(...),
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        try:
            project = _selected_project(project_id)
            req = InstructorParticipantUpdateRequest(
                display_name=display_name,
                project_id=project_id,
                project_identifier=project.project_identifier,
                project_name=project.project_name,
            )
            updated = db.update_participant(
                participant_id,
                display_name=req.display_name,
                project_id=req.project_id,
                project_identifier=req.project_identifier,
                project_name=req.project_name,
                reserve_project=True,
            )
        except (ValidationError, ValueError, DuplicateDisplayNameError) as exc:
            return _render_dashboard(
                request,
                username,
                flash_message=f"Änderung fehlgeschlagen: {exc}",
                flash_variant="danger",
            )
        if updated is None:
            return _render_dashboard(
                request,
                username,
                flash_message=f"Teilnehmer {participant_id} wurde nicht gefunden.",
                flash_variant="danger",
            )
        return _render_dashboard(
            request,
            username,
            flash_message=f"Teilnehmer '{updated.display_name}' aktualisiert.",
        )

    @fastapi_app.post(
        "/instructor/participants/{participant_id}/reset-session",
        response_class=HTMLResponse,
    )
    def instructor_reset_session_form(
        request: Request,
        participant_id: int,
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        participant = db.get_participant_by_id(participant_id)
        recovery_code = generate_session_token()
        if participant is None or not db.issue_recovery_token(
            participant_id, hash_token(recovery_code)
        ):
            return _render_dashboard(
                request,
                username,
                flash_message=f"Teilnehmer {participant_id} wurde nicht gefunden.",
                flash_variant="danger",
            )
        result = _render_dashboard(
            request,
            username,
            flash_message=(
                f"Session für '{participant.display_name}' zurückgesetzt. "
                f"Einmaliger Wiederherstellungscode: {recovery_code} "
                "Bitte jetzt sicher an die betreffende Person übergeben."
            ),
        )
        result.headers["Cache-Control"] = "no-store"
        return result

    @fastapi_app.post("/instructor/participants/{participant_id}/delete")
    def instructor_delete_participant_form(
        request: Request,
        participant_id: int,
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        db.delete_participant(participant_id)
        return RedirectResponse(
            url="/instructor?flash=Teilnehmerkonto+gelöscht.",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @fastapi_app.post("/instructor/seed", response_class=HTMLResponse)
    def instructor_seed_form(
        request: Request,
        action: Literal["stage_1", "stage_2", "reset"] = Form(...),
        participant_id: int | None = Form(default=None),
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        prov: ProjectProvisioner = fastapi_app.state.provisioner
        participants = db.list_participants()
        targets = (
            [p for p in participants if p.id == participant_id]
            if participant_id is not None
            else participants
        )
        if participant_id is not None and any(t.project_id <= 0 for t in targets):
            return _render_dashboard(
                request,
                username,
                flash_message="Teilnehmer hat noch kein zugewiesenes OpenProject-Projekt.",
                flash_variant="danger",
            )
        results: list[Any] = []
        seen_projects: set[int] = set()
        try:
            for target in targets:
                if target.project_id <= 0 or target.project_id in seen_projects:
                    continue
                seen_projects.add(target.project_id)
                results.append(prov.seed_project(target.project_id, action))
            msg = f"Szenario-Aktion '{action}' für {len(results)} Projekt(e) abgeschlossen."
            return _render_dashboard(request, username, flash_message=msg)
        except Exception as exc:
            return _render_dashboard(
                request,
                username,
                flash_message=f"Seeding fehlgeschlagen: {exc}",
                flash_variant="danger",
            )

    @fastapi_app.post(
        "/instructor/reset-requests/{request_id}/execute", response_class=HTMLResponse
    )
    async def instructor_execute_reset_form(
        request: Request,
        request_id: int,
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        prov: ProjectProvisioner = fastapi_app.state.provisioner
        sse_bus: SSEBroadcaster = fastapi_app.state.broadcaster
        try:
            completed = await execute_reset_request(db, prov, sse_bus, request_id)
        except Exception as exc:
            return _render_dashboard(
                request,
                username,
                flash_message=f"Projekt-Reset fehlgeschlagen: {exc}",
                flash_variant="danger",
            )
        if completed is None:
            return _render_dashboard(
                request,
                username,
                flash_message=f"Reset-Anfrage {request_id} nicht gefunden.",
                flash_variant="danger",
            )
        return _render_dashboard(
            request,
            username,
            flash_message=(
                f"Projekt #{completed.project_id} ({completed.display_name}) wurde auf den "
                "Ausgangszustand zurückgesetzt."
            ),
        )

    @fastapi_app.post("/instructor/reset-requests/{request_id}/reject", response_class=HTMLResponse)
    async def instructor_reject_reset_form(
        request: Request,
        request_id: int,
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        sse_bus: SSEBroadcaster = fastapi_app.state.broadcaster
        rejected = await reject_reset_request(db, sse_bus, request_id)
        if rejected is None:
            return _render_dashboard(
                request,
                username,
                flash_message=f"Reset-Anfrage {request_id} nicht gefunden.",
                flash_variant="danger",
            )
        return _render_dashboard(
            request,
            username,
            flash_message=(
                f"Reset-Anfrage für Projekt #{rejected.project_id} ({rejected.display_name}) "
                "wurde abgelehnt."
            ),
        )
