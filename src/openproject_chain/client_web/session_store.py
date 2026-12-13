"""Local client session persistence, offline state cache, and workshop server client."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from openproject_chain.clients.openproject_mcp import AuthScheme
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.config import ClientSettings
from openproject_chain.schemas.api import (
    AvailableProject,
    ClientBootstrapResponse,
    ClientLoginRequest,
    ClientRunReportRequest,
    ClientSessionResponse,
    TaskId,
)
from openproject_chain.schemas.polls import ClientPollOut


class LocalClientSession(ClientSessionResponse):
    """Locally persisted session including the participant's personal OpenProject API key.

    Note: ``openproject_api_key`` is stored strictly locally in ``client_session.json``
    and is NEVER transmitted to the workshop server or LangGraph state.
    """

    openproject_api_key: str = ""


class OpenProjectAccessStatus(BaseModel):
    """Result of verifying a personal OpenProject API key against the assigned project."""

    ok: bool
    status_code: int | None = None
    message: str
    hint: str = ""
    project_name: str | None = None


class CachedClientState(BaseModel):
    """Offline fallback cache stored in DATA_DIR/client_state_cache.json."""

    bootstrap: ClientBootstrapResponse
    cached_at: str


def resolve_effective_api_key(
    session: LocalClientSession | None,
    settings: ClientSettings,
) -> tuple[str, Literal["session", "env", "none"]]:
    """Return (api_key, source) with priority: local client_session.json > OPENPROJECT_API_KEY."""
    if session is not None and session.openproject_api_key.strip():
        return session.openproject_api_key.strip(), "session"
    env_val = (
        settings.openproject_api_key.strip() or os.environ.get("OPENPROJECT_API_KEY", "").strip()
    )
    if env_val:
        return env_val, "env"
    return "", "none"


def verify_openproject_access(
    base_url: str,
    api_key: str,
    project_id: int | str,
    *,
    auth_scheme: AuthScheme = "bearer",
    transport: httpx.BaseTransport | None = None,
) -> OpenProjectAccessStatus:
    """Verify that ``api_key`` can access ``project_id`` on ``base_url`` via REST API v3."""
    cleaned_key = api_key.strip()
    if not cleaned_key:
        return OpenProjectAccessStatus(
            ok=False,
            status_code=None,
            message="Kein persönlicher OpenProject-API-Key hinterlegt.",
            hint=(
                "Bitte Ihren persönlichen API-Key eingeben (OpenProject -> Mein Konto -> "
                "Zugriffstoken) oder OPENPROJECT_API_KEY lokal setzen."
            ),
        )

    try:
        with OpenProjectRESTClient(
            base_url=base_url,
            api_key=cleaned_key,
            auth_scheme=auth_scheme,
            max_get_retries=1,
            timeout_seconds=10.0,
            transport=transport,
        ) as rest_client:
            project = rest_client.get_project(project_id)
        project_name = str(project.get("name") or f"Projekt #{project_id}")
        return OpenProjectAccessStatus(
            ok=True,
            status_code=200,
            message=f"Zugriff auf Projekt #{project_id} ({project_name}) erfolgreich geprüft.",
            project_name=project_name,
        )
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 401:
            return OpenProjectAccessStatus(
                ok=False,
                status_code=401,
                message="OpenProject-Authentifizierung fehlgeschlagen (HTTP 401).",
                hint=(
                    "Bitte prüfen Sie Ihren persönlichen OpenProject-API-Key in OpenProject "
                    "unter Mein Konto -> Zugriffstoken."
                ),
            )
        if code in {403, 404}:
            return OpenProjectAccessStatus(
                ok=False,
                status_code=code,
                message=f"Kein Zugriff auf das zugewiesene Projekt #{project_id} (HTTP {code}).",
                hint=(
                    "Bitte prüfen Sie, ob Ihr OpenProject-Benutzer Mitglied dieses Projekts ist, "
                    "oder wenden Sie sich an den Dozenten."
                ),
            )
        return OpenProjectAccessStatus(
            ok=False,
            status_code=code,
            message=f"OpenProject-Verbindungsprüfung fehlgeschlagen (HTTP {code}).",
            hint="Bitte OpenProject-Erreichbarkeit und Projekt-ID prüfen.",
        )
    except httpx.HTTPError as exc:
        return OpenProjectAccessStatus(
            ok=False,
            status_code=None,
            message=f"OpenProject nicht erreichbar: {exc.__class__.__name__}.",
            hint="Bitte Netzwerkverbindung und OPENPROJECT_BASE_URL prüfen.",
        )


class ClientSessionStore:
    """Reads and writes client_session.json and client_state_cache.json lazily."""

    def __init__(self, settings: ClientSettings) -> None:
        self.settings = settings

    @property
    def session_path(self) -> Path:
        """Path to persisted client_session.json."""
        return self.settings.session_file_path

    @property
    def cache_path(self) -> Path:
        """Path to offline client_state_cache.json."""
        return self.settings.state_cache_path

    def load_session(self) -> LocalClientSession | None:
        """Load local client session if present and valid."""
        if not self.session_path.is_file():
            return None
        try:
            raw = self.session_path.read_text(encoding="utf-8")
            return LocalClientSession.model_validate_json(raw)
        except Exception:
            return None

    def save_session(self, session: LocalClientSession) -> None:
        """Persist local client session to disk."""
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        self.session_path.write_text(session.model_dump_json(indent=2), encoding="utf-8")

    def update_openproject_api_key(self, api_key: str) -> LocalClientSession | None:
        """Update only the local personal OpenProject API key inside client_session.json."""
        session = self.load_session()
        if session is None:
            return None
        updated = session.model_copy(update={"openproject_api_key": api_key.strip()})
        self.save_session(updated)
        return updated

    def clear_session(self) -> None:
        """Remove local session and cache files."""
        if self.session_path.is_file():
            self.session_path.unlink()
        if self.cache_path.is_file():
            self.cache_path.unlink()

    def load_state_cache(self) -> CachedClientState | None:
        """Load cached bootstrap and unlock state for offline fallback."""
        if not self.cache_path.is_file():
            return None
        try:
            raw = self.cache_path.read_text(encoding="utf-8")
            return CachedClientState.model_validate_json(raw)
        except Exception:
            return None

    def save_state_cache(self, bootstrap: ClientBootstrapResponse) -> None:
        """Persist latest bootstrap and unlocked tasks to offline cache."""
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = CachedClientState(
            bootstrap=bootstrap,
            cached_at=datetime.now(UTC).isoformat(),
        )
        self.cache_path.write_text(payload.model_dump_json(indent=2), encoding="utf-8")

    def update_cached_unlocked_tasks(self, unlocked_tasks: list[TaskId]) -> None:
        """Update only unlocked_tasks inside client_state_cache.json when SSE arrives."""
        cached = self.load_state_cache()
        if cached is not None:
            updated = cached.bootstrap.model_copy(update={"unlocked_tasks": unlocked_tasks})
            self.save_state_cache(updated)


class WorkshopServerError(RuntimeError):
    """Raised when the workshop server rejects a request with a 4xx/5xx error."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Workshop server error {status_code}: {detail}")


def _extract_error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, dict) and data.get("detail"):
            return str(data["detail"])
    except (ValueError, json.JSONDecodeError):
        pass
    return response.text or f"HTTP {response.status_code}"


class WorkshopServerClient:
    """Async HTTP client talking to the central Workshop Server API."""

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._timeout_seconds = timeout_seconds

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self._timeout_seconds,
            transport=self._transport,
        )

    async def available_projects(self) -> list[AvailableProject]:
        """Fetch prepared projects for the first-login selector."""
        async with self._client() as client:
            resp = await client.get("/api/v1/client/available-projects")
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return [AvailableProject.model_validate(item) for item in resp.json()]

    async def login(
        self, display_name: str, project_id: int | None = None
    ) -> ClientSessionResponse:
        """Log in by name or claim a prepared project; never send API keys."""
        req = ClientLoginRequest(display_name=display_name, project_id=project_id)
        async with self._client() as client:
            resp = await client.post(
                "/api/v1/client/login", json=req.model_dump(mode="json", exclude_none=True)
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return ClientSessionResponse.model_validate(resp.json())

    async def fetch_bootstrap(self, session_token: str) -> ClientBootstrapResponse:
        """Fetch live bootstrap config and unlocked tasks using Bearer auth."""
        async with self._client() as client:
            resp = await client.get(
                "/api/v1/client/bootstrap",
                headers={"Authorization": f"Bearer {session_token}"},
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return ClientBootstrapResponse.model_validate(resp.json())

    async def report_run(
        self,
        session_token: str,
        report: ClientRunReportRequest,
    ) -> dict[str, Any]:
        """Report local workflow status and metrics to the workshop server."""
        async with self._client() as client:
            resp = await client.post(
                "/api/v1/client/runs",
                headers={"Authorization": f"Bearer {session_token}"},
                json=report.model_dump(mode="json"),
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return dict(resp.json())

    async def list_polls(self, session_token: str) -> list[ClientPollOut]:
        """Fetch visible polls (with own answers and released results)."""
        async with self._client() as client:
            resp = await client.get(
                "/api/v1/client/polls",
                headers={"Authorization": f"Bearer {session_token}"},
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return [ClientPollOut.model_validate(item) for item in resp.json()]

    async def submit_poll_answer(self, session_token: str, poll_id: int, answer: Any) -> None:
        """Create or update the participant's answer for an open poll."""
        async with self._client() as client:
            resp = await client.put(
                f"/api/v1/client/polls/{poll_id}/answer",
                headers={"Authorization": f"Bearer {session_token}"},
                json={"answer": answer},
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))


async def resolve_client_state(
    store: ClientSessionStore,
    server_client: WorkshopServerClient,
) -> tuple[LocalClientSession | None, ClientBootstrapResponse | None, bool]:
    """Return (session, bootstrap, is_offline), falling back to client_state_cache.json."""
    session = store.load_session()
    if session is None:
        return None, None, False

    try:
        bootstrap = await server_client.fetch_bootstrap(session.session_token)
        store.save_state_cache(bootstrap)
        return session, bootstrap, False
    except WorkshopServerError as exc:
        if exc.status_code == 401:
            return session, None, False
    except httpx.HTTPError:
        pass

    cached = store.load_state_cache()
    if cached is not None:
        return session, cached.bootstrap, True

    fallback_bootstrap = ClientBootstrapResponse(
        participant_id=session.participant_id,
        display_name=session.display_name,
        openproject=session.openproject,
        scenario=session.scenario,
        unlocked_tasks=session.unlocked_tasks,
    )
    return session, fallback_bootstrap, True
