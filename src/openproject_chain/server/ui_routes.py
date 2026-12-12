"""HTML routes for the Instructor Web Interface (/instructor)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from fastapi import FastAPI, Form, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse

from openproject_chain.config import ServerSettings
from openproject_chain.schemas.api import TASK_IDS, SSEEventPayload, TaskId
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.provisioning import ProjectProvisioner
from openproject_chain.server.security import (
    INSTRUCTOR_SESSION_COOKIE,
    create_instructor_session_token,
    generate_reconnect_code,
    hash_token,
    verify_instructor_session_token,
    verify_password,
)
from openproject_chain.server.sse import SSEBroadcaster
from openproject_chain.ui.templating import get_templates


def register_instructor_ui(fastapi_app: FastAPI) -> None:
    """Register HTML templates and form handlers for /instructor."""
    templates = get_templates()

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
        reconnect_code_info: dict[str, str] | None = None,
    ) -> HTMLResponse:
        db: ServerDatabase = fastapi_app.state.database
        dashboard = db.build_dashboard_response()
        return templates.TemplateResponse(
            request,
            "instructor/dashboard.html",
            {
                "instructor_username": instructor_username,
                "dashboard": dashboard,
                "task_ids": TASK_IDS,
                "flash_message": flash_message,
                "flash_variant": flash_variant,
                "reconnect_code_info": reconnect_code_info,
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
        return RedirectResponse(
            url=f"/instructor?flash={msg.replace(' ', '+')}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @fastapi_app.post("/instructor/settings/registration")
    def instructor_toggle_registration_form(
        request: Request,
        registration_open: str = Form(...),
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        new_val = registration_open.strip().lower() == "true"
        db.set_registration_open(new_val)
        msg = "Registrierung+geöffnet." if new_val else "Registrierung+geschlossen."
        return RedirectResponse(
            url=f"/instructor?flash={msg}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @fastapi_app.post(
        "/instructor/participants/{participant_id}/reconnect-code",
        response_class=HTMLResponse,
    )
    def instructor_generate_reconnect_code_form(
        request: Request,
        participant_id: int,
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)
        db: ServerDatabase = fastapi_app.state.database
        participant = db.get_participant_by_id(participant_id)
        if participant is None:
            return _render_dashboard(
                request,
                username,
                flash_message=f"Teilnehmer {participant_id} wurde nicht gefunden.",
                flash_variant="danger",
            )
        code = generate_reconnect_code()
        expires_at = datetime.now(UTC) + timedelta(minutes=10)
        db.create_reconnect_code(participant_id, hash_token(code), expires_at)
        return _render_dashboard(
            request,
            username,
            reconnect_code_info={
                "display_name": participant.display_name,
                "reconnect_code": code,
                "expires_at": expires_at.strftime("%H:%M:%S UTC"),
            },
        )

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
        results: list[Any] = []
        try:
            for target in targets:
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
