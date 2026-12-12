"""Local client session persistence, offline state cache, and workshop server client."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from openproject_chain.config import ClientSettings
from openproject_chain.schemas.api import (
    ClientBootstrapResponse,
    ClientReconnectRequest,
    ClientRegisterRequest,
    ClientRunReportRequest,
    ClientSessionResponse,
    TaskId,
)


class CachedClientState(BaseModel):
    """Offline fallback cache stored in /app/data/client_state_cache.json."""

    bootstrap: ClientBootstrapResponse
    cached_at: str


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

    def load_session(self) -> ClientSessionResponse | None:
        """Load local client session if present and valid."""
        if not self.session_path.is_file():
            return None
        try:
            raw = self.session_path.read_text(encoding="utf-8")
            return ClientSessionResponse.model_validate_json(raw)
        except Exception:
            return None

    def save_session(self, session: ClientSessionResponse) -> None:
        """Persist client session to disk."""
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        self.session_path.write_text(session.model_dump_json(indent=2), encoding="utf-8")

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

    async def register(self, display_name: str) -> ClientSessionResponse:
        """Register a new participant by display_name."""
        req = ClientRegisterRequest(display_name=display_name)
        async with self._client() as client:
            resp = await client.post("/api/v1/client/register", json=req.model_dump(mode="json"))
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return ClientSessionResponse.model_validate(resp.json())

    async def reconnect(self, display_name: str, reconnect_code: str) -> ClientSessionResponse:
        """Reconnect using display_name and a 6-digit one-time code."""
        req = ClientReconnectRequest(display_name=display_name, reconnect_code=reconnect_code)
        async with self._client() as client:
            resp = await client.post("/api/v1/client/reconnect", json=req.model_dump(mode="json"))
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


async def resolve_client_state(
    store: ClientSessionStore,
    server_client: WorkshopServerClient,
) -> tuple[ClientSessionResponse | None, ClientBootstrapResponse | None, bool]:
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
