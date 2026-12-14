"""FastAPI client web application for login, local tasks, project access and SSE."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from typing import Any, cast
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
from openproject_chain.client_web.task_routes import register_task_routes
from openproject_chain.config import ClientSettings, get_client_settings
from openproject_chain.schemas.api import (
    TASK_IDS,
    ClientBootstrapResponse,
    ClientSessionResponse,
    TaskId,
)
from openproject_chain.ui.templating import get_templates, mount_ui_static

AccessChecker = Callable[..., OpenProjectAccessStatus]


def create_client_app(
    settings: ClientSettings | None = None,
    *,
    server_client: WorkshopServerClient | None = None,
    access_checker: AccessChecker | None = None,
) -> FastAPI:
    """Create and configure the local participant client FastAPI application."""
    cfg = settings or get_client_settings()
    store = ClientSessionStore(cfg)
    srv = server_client or WorkshopServerClient(cfg.workshop_server_url)
    checker: AccessChecker = access_checker or verify_openproject_access
    templates = get_templates()

    fastapi_app = FastAPI(title="OpenProject-Chain Client", version=__version__)
    fastapi_app.state.settings = cfg
    fastapi_app.state.store = store
    fastapi_app.state.server_client = srv
    fastapi_app.state.access_checker = checker
    fastapi_app.state.latest_access_status = None
    mount_ui_static(fastapi_app)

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
                                if (
                                    event_name == "project_reset_completed"
                                    and isinstance(parsed, dict)
                                    and (
                                        parsed.get("participant_id") == session.participant_id
                                        or (
                                            session.openproject.project_id > 0
                                            and parsed.get("project_id")
                                            == session.openproject.project_id
                                        )
                                    )
                                ):
                                    pending_file = (
                                        cfg.data_dir
                                        / f"task_2c_pending_{session.participant_id}.json"
                                    )
                                    if pending_file.is_file():
                                        pending_data = json.loads(
                                            pending_file.read_text(encoding="utf-8")
                                        )
                                        pending_data["stale_due_to_reset"] = True
                                        pending_file.write_text(
                                            json.dumps(pending_data, ensure_ascii=False),
                                            encoding="utf-8",
                                        )
                                    latest_2c = cfg.data_dir / "task_2c_latest.json"
                                    if latest_2c.is_file():
                                        latest_data = json.loads(
                                            latest_2c.read_text(encoding="utf-8")
                                        )
                                        latest_data["stale"] = True
                                        latest_2c.write_text(
                                            json.dumps(latest_data, ensure_ascii=False),
                                            encoding="utf-8",
                                        )
                            yield {"event": event_name, "data": data_str}
            except httpx.HTTPError:
                return

        return EventSourceResponse(_stream(), ping=15)

    @fastapi_app.get("/dashboard", response_class=HTMLResponse)
    async def dashboard_page(request: Request, flash: str | None = None) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        reset_request = None
        if not is_offline:
            with suppress(WorkshopServerError, httpx.HTTPError):
                reset_request = await srv.get_project_reset_status(session.session_token)
        return templates.TemplateResponse(
            request,
            "client/dashboard.html",
            {
                **_base_ctx(bootstrap, is_offline, "dashboard", session),
                "reset_request": reset_request,
                "flash_message": flash,
            },
        )

    @fastapi_app.post("/project/reset-request")
    async def request_project_reset_submit(reason: str = Form("")) -> Response:
        session, bootstrap, is_offline = await resolve_client_state(store, srv)
        if session is None or bootstrap is None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        if is_offline or bootstrap.openproject.project_id <= 0:
            return RedirectResponse(
                url="/dashboard?flash=Projekt-Reset+derzeit+nicht+möglich.",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        try:
            await srv.request_project_reset(session.session_token, reason=reason)
        except (WorkshopServerError, httpx.HTTPError) as exc:
            return RedirectResponse(
                url=f"/dashboard?flash=Anfrage+fehlgeschlagen:+{quote(str(exc))}",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        return RedirectResponse(
            url="/dashboard?flash=OpenProject-Projekt-Reset+angefragt.",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    register_task_routes(fastapi_app, cfg, store, srv, checker, _base_ctx)
    return fastapi_app


app = create_client_app()
