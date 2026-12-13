"""HTML routes for poll management and the Beamer presentation mode (/instructor/polls)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, Response, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from openproject_chain.config import ServerSettings
from openproject_chain.schemas.polls import (
    POLL_STATUS_LABELS,
    POLL_TYPE_LABELS,
    PollCreate,
    ScaleConfig,
)
from openproject_chain.server.poll_routes import to_http_error
from openproject_chain.server.poll_service import PollService
from openproject_chain.server.polls import (
    PollImportError,
    PollNotFoundError,
    parse_import_payload,
)
from openproject_chain.server.security import (
    INSTRUCTOR_SESSION_COOKIE,
    verify_instructor_session_token,
)
from openproject_chain.ui.templating import get_templates

_MAX_IMPORT_BYTES = 512 * 1024


def _default_form() -> dict[str, Any]:
    return {
        "title": "",
        "question": "",
        "poll_type": "single_choice",
        "options": "",
        "scale_min": 1,
        "scale_max": 5,
        "scale_min_label": "",
        "scale_max_label": "",
        "max_length": 500,
        "anonymous": False,
        "show_results": False,
    }


def _safe_next(target: str | None, default: str) -> str:
    """Only allow redirects back into /instructor/polls (no open redirect)."""
    if target and target.startswith("/instructor/polls") and "//" not in target:
        return target
    return default


def register_poll_ui(fastapi_app: FastAPI) -> None:
    """Register instructor poll pages, form handlers and the presentation view."""
    templates = get_templates()

    def _service() -> PollService:
        service: PollService = fastapi_app.state.poll_service
        return service

    def _current_instructor(request: Request) -> str | None:
        cfg: ServerSettings = fastapi_app.state.settings
        token = request.cookies.get(INSTRUCTOR_SESSION_COOKIE, "")
        username = verify_instructor_session_token(token, cfg.session_secret_key)
        if username is None or username != cfg.instructor_username:
            return None
        return username

    def _login_redirect() -> RedirectResponse:
        return RedirectResponse(url="/instructor/login", status_code=status.HTTP_303_SEE_OTHER)

    def _back(next_url: str | None, message: str, ok: bool = True) -> RedirectResponse:
        base = _safe_next(next_url, "/instructor/polls")
        if base.startswith("/instructor/polls/") and base.endswith("/present"):
            return RedirectResponse(url=base, status_code=status.HTTP_303_SEE_OTHER)
        variant = "success" if ok else "danger"
        return RedirectResponse(
            url=f"/instructor/polls?flash={quote(message)}&variant={variant}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    def _render_page(
        request: Request,
        username: str,
        *,
        flash_message: str | None = None,
        flash_variant: str = "success",
        form: dict[str, Any] | None = None,
        form_error: str | None = None,
        http_status: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        service = _service()
        return templates.TemplateResponse(
            request,
            "instructor/polls.html",
            {
                "instructor_username": username,
                "polls": service.repo.list_polls(),
                "participant_count": service.repo.participant_count(),
                "flash_message": flash_message,
                "flash_variant": flash_variant,
                "form": form or _default_form(),
                "form_error": form_error,
            },
            status_code=http_status,
        )

    @fastapi_app.get("/instructor/polls", response_class=HTMLResponse)
    def polls_page(
        request: Request,
        flash: str | None = None,
        variant: str = "success",
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return _login_redirect()
        return _render_page(
            request,
            username,
            flash_message=flash,
            flash_variant="danger" if variant == "danger" else "success",
        )

    @fastapi_app.get("/instructor/polls/table", response_class=HTMLResponse)
    def polls_table_fragment(request: Request) -> Response:
        if _current_instructor(request) is None:
            return Response(status_code=status.HTTP_401_UNAUTHORIZED)
        service = _service()
        return templates.TemplateResponse(
            request,
            "partials/poll_table.html",
            {
                "polls": service.repo.list_polls(),
                "participant_count": service.repo.participant_count(),
            },
        )

    @fastapi_app.post("/instructor/polls", response_class=HTMLResponse)
    async def polls_create(
        request: Request,
        title: str = Form(""),
        question: str = Form(""),
        poll_type: str = Form("single_choice"),
        options: str = Form(""),
        scale_min: int = Form(1),
        scale_max: int = Form(5),
        scale_min_label: str = Form(""),
        scale_max_label: str = Form(""),
        max_length: int = Form(500),
        anonymous: str | None = Form(None),
        show_results: str | None = Form(None),
    ) -> Response:
        username = _current_instructor(request)
        if username is None:
            return _login_redirect()
        form: dict[str, Any] = {
            "title": title,
            "question": question,
            "poll_type": poll_type,
            "options": options,
            "scale_min": scale_min,
            "scale_max": scale_max,
            "scale_min_label": scale_min_label,
            "scale_max_label": scale_max_label,
            "max_length": max_length,
            "anonymous": anonymous is not None,
            "show_results": show_results is not None,
        }
        try:
            data = PollCreate.model_validate(
                {
                    "title": title,
                    "question": question,
                    "poll_type": poll_type,
                    "options": [line for line in options.splitlines() if line.strip()],
                    "scale": ScaleConfig(
                        min=scale_min,
                        max=scale_max,
                        min_label=scale_min_label.strip(),
                        max_label=scale_max_label.strip(),
                    ).model_dump()
                    if poll_type == "scale"
                    else None,
                    "max_length": max_length,
                    "anonymous": anonymous is not None,
                    "show_results_to_clients": show_results is not None,
                }
            )
        except ValidationError as exc:
            detail = to_http_error(exc).detail
            return _render_page(
                request,
                username,
                form=form,
                form_error=f"Eingabe ungültig: {detail}",
                http_status=422,
            )
        poll = await _service().create(data)
        return _back(None, f"Frage „{poll.title}“ wurde als Entwurf angelegt.")

    @fastapi_app.post("/instructor/polls/import", response_class=HTMLResponse)
    async def polls_import(request: Request, file: UploadFile = File(...)) -> Response:  # noqa: B008
        username = _current_instructor(request)
        if username is None:
            return _login_redirect()
        raw = await file.read(_MAX_IMPORT_BYTES + 1)
        if len(raw) > _MAX_IMPORT_BYTES:
            return _back(None, "Import fehlgeschlagen: Datei ist größer als 512 KB.", ok=False)
        try:
            created = _service().repo.import_polls(parse_import_payload(raw))
        except PollImportError as exc:
            return _back(None, f"Import fehlgeschlagen: {exc}", ok=False)
        return _back(None, f"{len(created)} Frage(n) als Entwurf importiert.")

    @fastapi_app.post("/instructor/polls/{poll_id}/{action}")
    async def polls_action(
        request: Request,
        poll_id: int,
        action: str,
        next: str | None = Form(None),  # noqa: A002
        visible: str | None = Form(None),
    ) -> Response:
        if _current_instructor(request) is None:
            return _login_redirect()
        service = _service()
        try:
            if action == "open":
                poll = await service.open(poll_id)
                return _back(next, f"Frage „{poll.title}“ ist jetzt geöffnet.")
            if action == "close":
                poll = await service.close(poll_id)
                return _back(next, f"Frage „{poll.title}“ wurde geschlossen.")
            if action == "reset":
                poll = await service.reset(poll_id)
                return _back(next, f"Antworten zu „{poll.title}“ gelöscht, Status: Entwurf.")
            if action == "delete":
                title = service.repo.get(poll_id).title
                await service.delete(poll_id)
                return _back("/instructor/polls", f"Frage „{title}“ wurde gelöscht.")
            if action == "toggle-results":
                show = visible == "true"
                poll = await service.set_results_visible(poll_id, show)
                state = "sichtbar" if show else "ausgeblendet"
                return _back(next, f"Ergebnisse zu „{poll.title}“ sind jetzt {state}.")
        except PollNotFoundError:
            return _back(None, "Frage nicht gefunden.", ok=False)
        return Response(status_code=status.HTTP_404_NOT_FOUND)

    def _present_context(poll_id: int) -> dict[str, Any]:
        service = _service()
        poll = service.repo.get(poll_id)
        polls = service.repo.list_polls()
        ids = [p.id for p in polls]
        index = ids.index(poll_id)
        return {
            "poll": poll,
            "results": service.repo.aggregate(poll_id),
            "position": index + 1,
            "total": len(ids),
            "prev_id": ids[index - 1] if index > 0 else None,
            "next_id": ids[index + 1] if index + 1 < len(ids) else None,
            "status_label": POLL_STATUS_LABELS[poll.status],
            "type_label": POLL_TYPE_LABELS[poll.poll_type],
        }

    @fastapi_app.get("/instructor/polls/{poll_id}/present", response_class=HTMLResponse)
    def poll_present_page(request: Request, poll_id: int) -> Response:
        if _current_instructor(request) is None:
            return _login_redirect()
        try:
            context = _present_context(poll_id)
        except PollNotFoundError:
            return _back(None, "Frage nicht gefunden.", ok=False)
        return templates.TemplateResponse(request, "instructor/poll_present.html", context)

    @fastapi_app.get("/instructor/polls/{poll_id}/present/fragment", response_class=HTMLResponse)
    def poll_present_fragment(request: Request, poll_id: int) -> Response:
        if _current_instructor(request) is None:
            return Response(status_code=status.HTTP_401_UNAUTHORIZED)
        try:
            context = _present_context(poll_id)
        except PollNotFoundError:
            return Response(status_code=status.HTTP_404_NOT_FOUND)
        return templates.TemplateResponse(request, "partials/poll_present_fragment.html", context)
