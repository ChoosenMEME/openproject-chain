"""Participant poll pages (HTMX partials) for the local client web app."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from openproject_chain.client_web.session_store import (
    ClientSessionStore,
    LocalClientSession,
    WorkshopServerClient,
    WorkshopServerError,
    resolve_client_state,
)
from openproject_chain.schemas.api import ClientBootstrapResponse
from openproject_chain.schemas.polls import ClientPollOut


def _parse_answer(poll_type: str, form: Any) -> tuple[Any, Any]:
    """Return (answer for the API, draft value to re-render on errors)."""
    if poll_type == "single_choice":
        raw = form.get("choice")
        value = int(raw) if isinstance(raw, str) and raw.lstrip("-").isdigit() else None
        return value, value
    if poll_type == "multiple_choice":
        values = [int(v) for v in form.getlist("choices") if str(v).lstrip("-").isdigit()]
        return values, values
    if poll_type == "scale":
        raw = form.get("scale")
        value = int(raw) if isinstance(raw, str) and raw.lstrip("-").isdigit() else None
        return value, value
    text = form.get("text")
    return text if isinstance(text, str) else "", text if isinstance(text, str) else ""


def register_client_polls(
    fastapi_app: FastAPI,
    store: ClientSessionStore,
    srv: WorkshopServerClient,
    templates: Jinja2Templates,
    base_ctx: Any,
) -> None:
    """Register /polls pages and HTMX fragments."""

    async def _session() -> tuple[LocalClientSession, ClientBootstrapResponse, bool] | None:
        session, bootstrap, offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return None
        return session, bootstrap, offline

    async def _load(session: LocalClientSession) -> tuple[list[ClientPollOut], str | None]:
        try:
            return await srv.list_polls(session.session_token), None
        except WorkshopServerError as exc:
            return [], f"Umfragen konnten nicht geladen werden: {exc.detail}"
        except httpx.HTTPError:
            return [], "Der Workshop-Server ist nicht erreichbar (Umfragen nur online verfügbar)."

    def _render_card(
        request: Request,
        poll: ClientPollOut,
        *,
        error: str | None = None,
        saved: bool = False,
        draft: Any = None,
    ) -> Response:
        return templates.TemplateResponse(
            request,
            "partials/poll_card_wrapper.html",
            {"p": poll, "error": error, "saved": saved, "draft": draft},
        )

    @fastapi_app.get("/polls", response_class=HTMLResponse)
    async def polls_page(request: Request) -> Response:
        state = await _session()
        if state is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        session, bootstrap, offline = state
        polls, error = await _load(session)
        return templates.TemplateResponse(
            request,
            "client/polls.html",
            {**base_ctx(bootstrap, offline, "polls", session), "polls": polls, "error": error},
        )

    @fastapi_app.get("/polls/fragment", response_class=HTMLResponse)
    async def polls_fragment(request: Request) -> Response:
        state = await _session()
        if state is None:
            return Response(status_code=status.HTTP_401_UNAUTHORIZED)
        polls, _error = await _load(state[0])
        return templates.TemplateResponse(request, "partials/poll_list.html", {"polls": polls})

    @fastapi_app.get("/polls/badge", response_class=HTMLResponse)
    async def polls_badge(request: Request) -> Response:
        state = await _session()
        count = 0
        if state is not None:
            polls, _error = await _load(state[0])
            count = sum(1 for p in polls if p.status == "open" and not p.answered)
        return templates.TemplateResponse(
            request,
            "partials/poll_badge.html",
            {"poll_count": count, "poll_initial": False},
        )

    @fastapi_app.get("/polls/{poll_id}/results", response_class=HTMLResponse)
    async def poll_results_fragment(request: Request, poll_id: int) -> Response:
        state = await _session()
        if state is None:
            return Response(status_code=status.HTTP_401_UNAUTHORIZED)
        polls, _error = await _load(state[0])
        poll = next((p for p in polls if p.id == poll_id), None)
        if poll is None:
            return HTMLResponse("")
        return templates.TemplateResponse(request, "partials/poll_client_results.html", {"p": poll})

    @fastapi_app.post("/polls/{poll_id}/answer", response_class=HTMLResponse)
    async def poll_answer(request: Request, poll_id: int) -> Response:
        state = await _session()
        if state is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        session = state[0]
        form = await request.form()
        poll_type = str(form.get("poll_type", ""))
        answer, draft = _parse_answer(poll_type, form)
        error: str | None = None
        saved = False
        try:
            await srv.submit_poll_answer(session.session_token, poll_id, answer)
            saved = True
        except WorkshopServerError as exc:
            error = exc.detail if exc.status_code != 422 else f"Eingabe ungültig: {exc.detail}"
        except httpx.HTTPError:
            error = "Der Workshop-Server ist nicht erreichbar. Bitte erneut versuchen."

        if request.headers.get("HX-Request") != "true":
            return RedirectResponse(url="/polls", status_code=status.HTTP_303_SEE_OTHER)

        polls, _load_error = await _load(session)
        poll = next((p for p in polls if p.id == poll_id), None)
        if poll is None:
            return HTMLResponse("", headers={"HX-Trigger": "poll-answered"})
        response = _render_card(
            request, poll, error=error, saved=saved, draft=draft if error else None
        )
        response.headers["HX-Trigger"] = "poll-answered"
        return response
