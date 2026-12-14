"""Local client session persistence, offline state cache, and workshop server client."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field

from openproject_chain.clients.openproject_mcp import AuthScheme
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.config import ClientSettings
from openproject_chain.schemas.api import (
    ClientBootstrapResponse,
    ClientLoginRequest,
    ClientRecoveryRequest,
    ClientRunReportRequest,
    ClientSessionResponse,
    CourseProject,
    CourseProjectAccess,
    ProjectResetRequestCreate,
    ProjectResetRequestRecord,
    TaskId,
    WorkPackagePermissions,
    validate_openproject_base_url,
)
from openproject_chain.schemas.polls import ClientPollOut


class LocalClientSession(ClientSessionResponse):
    """Locally persisted session including the participant's personal OpenProject API key.

    The personal key is encrypted before it is written to the local session file.
    It is never transmitted to the workshop server or LangGraph state.
    """

    openproject_api_key: str = ""


class OpenProjectAccessStatus(BaseModel):
    """Result of verifying a personal OpenProject API key against the assigned project."""

    ok: bool
    status_code: int | None = None
    message: str
    hint: str = ""
    project_name: str | None = None
    openproject_user_id: int | None = None
    openproject_login: str | None = None
    projects: list[CourseProjectAccess] = Field(default_factory=list)
    selected_project_id: int | None = None
    missing_permissions: list[str] = Field(default_factory=list)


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
    course_projects: list[CourseProject] | None = None,
    required_permissions: tuple[str, ...] = ("read", "create", "edit"),
    auth_scheme: AuthScheme = "bearer",
    transport: httpx.BaseTransport | None = None,
) -> OpenProjectAccessStatus:
    """Discover approved projects and read-only evidence of WP permissions."""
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
        validated_url = validate_openproject_base_url(base_url)
    except ValueError:
        return OpenProjectAccessStatus(ok=False, message="Ungültige OpenProject-Serveradresse.")
    approved = {
        p.project_id: p
        for p in (
            course_projects
            if course_projects is not None
            else [CourseProject(project_id=int(project_id), project_identifier="", project_name="")]
            if str(project_id).isdigit() and int(project_id) > 0
            else []
        )
    }
    identity_user_id: int | None = None
    identity_login: str | None = None
    assigned_id = int(project_id) if str(project_id).isdigit() else 0
    try:
        with OpenProjectRESTClient(
            base_url=validated_url,
            api_key=cleaned_key,
            auth_scheme=auth_scheme,
            max_get_retries=1,
            timeout_seconds=10.0,
            transport=transport,
        ) as rest_client:
            user = rest_client.get_current_user()
            user_id = user.get("id")
            login = user.get("login")
            if (
                user.get("_type") != "User"
                or user.get("status") != "active"
                or not isinstance(user_id, int)
                or isinstance(user_id, bool)
                or user_id < 1
                or not isinstance(login, str)
                or not login.strip()
            ):
                return OpenProjectAccessStatus(
                    ok=False,
                    status_code=403,
                    message="Das OpenProject-Konto ist nicht als aktiver Benutzer verfügbar.",
                )
            identity_user_id = user_id
            identity_login = login.strip()
            discovered = rest_client.list_projects()
            try:
                capabilities = rest_client.list_capabilities(user_id)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in {403, 404, 405, 501}:
                    raise
                capabilities = []
            projects: list[CourseProjectAccess] = []
            for project in discovered:
                raw_id = project.get("id")
                if not isinstance(raw_id, int) or raw_id not in approved:
                    continue
                approved_project = approved[raw_id]
                if not approved_project.available and raw_id != assigned_id:
                    continue
                raw_links = project.get("_links")
                links: dict[str, Any] = raw_links if isinstance(raw_links, dict) else {}
                cap_actions: set[str] = set()
                for capability in capabilities:
                    cap_links = capability.get("_links")
                    if not isinstance(cap_links, dict):
                        continue
                    principal = cap_links.get("principal")
                    context = cap_links.get("context")
                    action = cap_links.get("action")
                    if (
                        not isinstance(principal, dict)
                        or not isinstance(context, dict)
                        or not isinstance(action, dict)
                    ):
                        continue
                    if principal.get("href") != f"/api/v3/users/{user_id}":
                        continue
                    if context.get("href") not in {
                        f"/api/v3/projects/{raw_id}",
                        f"/api/v3/workspaces/{raw_id}",
                    }:
                        continue
                    cap_actions.add(str(action.get("href", "")).rsplit("/api/v3/actions/", 1)[-1])
                try:
                    work_packages = rest_client.list_work_packages(raw_id)
                    can_read = True
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code not in {403, 404}:
                        raise
                    work_packages = []
                    can_read = False
                wp_links = [
                    wp.get("_links", {})
                    for wp in work_packages
                    if isinstance(wp, dict) and isinstance(wp.get("_links"), dict)
                ]
                can_create = (
                    "work_packages/create" in cap_actions
                    or "createWorkPackageImmediate" in links
                    or "createWorkPackage" in links
                )
                can_edit = (
                    bool({"work_packages/edit", "work_packages/update"} & cap_actions)
                    or "editWorkPackage" in links
                    or any("update" in item or "editWorkPackage" in item for item in wp_links)
                )
                can_delete = bool(
                    {"work_packages/delete", "work_packages/destroy"} & cap_actions
                ) or any("delete" in item for item in wp_links)
                permissions = WorkPackagePermissions(
                    read=can_read,
                    create=can_create,
                    edit=can_edit,
                    delete=can_delete if work_packages or capabilities else None,
                )
                projects.append(
                    CourseProjectAccess(
                        project_id=raw_id,
                        project_identifier=str(
                            project.get("identifier") or approved_project.project_identifier
                        ),
                        project_name=str(project.get("name") or approved_project.project_name),
                        permissions=permissions,
                        eligible=can_read and can_create and can_edit,
                    )
                )
        assigned = next((p for p in projects if p.project_id == assigned_id), None)
        eligible = [p for p in projects if p.eligible]
        selected_id = eligible[0].project_id if assigned_id == 0 and len(eligible) == 1 else None
        selected = assigned or next((p for p in projects if p.project_id == selected_id), None)
        missing = (
            [name for name in required_permissions if not getattr(selected.permissions, name)]
            if selected is not None
            else list(required_permissions)
        )
        if assigned_id > 0 and assigned is None:
            message = "Kein Zugriff auf das serverseitig zugewiesene Kursprojekt."
        elif assigned_id == 0 and len(eligible) > 1:
            message = "Mehrere geeignete Kursprojekte gefunden. Bitte eines auswählen."
        elif assigned_id == 0 and selected is None:
            message = "Kein geeignetes freigegebenes Kursprojekt gefunden."
        elif missing:
            message = "Erforderliche Arbeitspaket-Berechtigungen fehlen: " + ", ".join(missing)
        else:
            assert selected is not None
            message = f"OpenProject-Projekt {selected.project_name} und Berechtigungen geprüft."
        return OpenProjectAccessStatus(
            ok=selected is not None and not missing,
            status_code=200 if selected is not None and not missing else 403,
            message=message,
            project_name=selected.project_name if selected is not None else None,
            openproject_user_id=identity_user_id,
            openproject_login=identity_login,
            projects=projects,
            selected_project_id=selected_id,
            missing_permissions=missing,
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
            if identity_user_id is None:
                return OpenProjectAccessStatus(
                    ok=False,
                    status_code=code,
                    message=f"OpenProject-Benutzer konnte nicht geprüft werden (HTTP {code}).",
                    hint="Bitte persönlichen API-Key und OpenProject-Adresse prüfen.",
                )
            return OpenProjectAccessStatus(
                ok=False,
                status_code=code,
                message=f"Kein Zugriff auf die Kursprojekte (HTTP {code}).",
                hint=(
                    "Bitte prüfen Sie, ob Ihr OpenProject-Benutzer Mitglied dieses Projekts ist, "
                    "oder wenden Sie sich an den Dozenten."
                ),
                openproject_user_id=identity_user_id,
                openproject_login=identity_login,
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

    @property
    def key_path(self) -> Path:
        """Local encryption key for personal API keys, kept in the client data volume."""
        return self.settings.data_dir / "client_secret.key"

    def _cipher(self) -> Fernet:
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            key = self.key_path.read_bytes()
        except FileNotFoundError:
            key = Fernet.generate_key()
            try:
                fd = os.open(self.key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                key = self.key_path.read_bytes()
            else:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(key)
                if os.name != "nt":
                    self.key_path.chmod(0o600)
        return Fernet(key)

    def load_session(self) -> LocalClientSession | None:
        """Load local client session if present and valid."""
        if not self.session_path.is_file():
            return None
        try:
            raw = json.loads(self.session_path.read_text(encoding="utf-8"))
            ciphertext = raw.pop("openproject_api_key_ciphertext", None)
            if ciphertext is not None:
                raw["openproject_api_key"] = (
                    self._cipher().decrypt(ciphertext.encode("ascii")).decode("utf-8")
                )
            session = LocalClientSession.model_validate(raw)
            if "openproject_api_key" in raw and ciphertext is None and session.openproject_api_key:
                self.save_session(session)
            return session
        except (ValueError, KeyError, TypeError, InvalidToken, OSError):
            return None

    def save_session(self, session: LocalClientSession) -> None:
        """Atomically persist the session without a plaintext personal API key."""
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        payload = session.model_dump(mode="json", exclude={"openproject_api_key"})
        if session.openproject_api_key:
            payload["openproject_api_key_ciphertext"] = (
                self._cipher().encrypt(session.openproject_api_key.encode("utf-8")).decode("ascii")
            )
        fd, temp_path = tempfile.mkstemp(dir=self.session_path.parent, prefix=".session-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            if os.name != "nt":
                os.chmod(temp_path, 0o600)
            os.replace(temp_path, self.session_path)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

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

    async def login(self, display_name: str) -> ClientSessionResponse:
        """Create a new participant profile with a persistent device token."""
        req = ClientLoginRequest(display_name=display_name)
        async with self._client() as client:
            resp = await client.post(
                "/api/v1/client/login", json=req.model_dump(mode="json", exclude_none=True)
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return ClientSessionResponse.model_validate(resp.json())

    async def recover(self, recovery_code: str) -> ClientSessionResponse:
        """Redeem an instructor-issued code and obtain a new device session."""
        req = ClientRecoveryRequest(recovery_code=recovery_code.strip())
        async with self._client() as client:
            resp = await client.post("/api/v1/client/recover", json=req.model_dump(mode="json"))
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return ClientSessionResponse.model_validate(resp.json())

    async def update_openproject_identity(
        self,
        session_token: str,
        user_id: int | None,
        login: str | None,
        *,
        projects: list[CourseProjectAccess] | None = None,
        selected_project_id: int | None = None,
    ) -> None:
        """Sync only verified identity metadata; never transmit the personal key."""
        async with self._client() as client:
            resp = await client.put(
                "/api/v1/client/openproject-identity",
                json={
                    "user_id": user_id,
                    "login": login,
                    "projects": [p.model_dump(mode="json") for p in (projects or [])],
                    "selected_project_id": selected_project_id,
                },
                headers={"Authorization": f"Bearer {session_token}"},
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))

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

    async def get_task_help(self, session_token: str, task_id: TaskId) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.get(
                f"/api/v1/client/tasks/{task_id}/help",
                headers={"Authorization": f"Bearer {session_token}"},
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return dict(resp.json())

    async def unlock_task_help(
        self, session_token: str, task_id: TaskId, *, hint_number: int | None = None
    ) -> dict[str, Any]:
        path = (
            f"/api/v1/client/tasks/{task_id}/hints/{hint_number}"
            if hint_number is not None
            else f"/api/v1/client/tasks/{task_id}/solution"
        )
        async with self._client() as client:
            resp = await client.post(
                path,
                headers={"Authorization": f"Bearer {session_token}"},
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

    async def get_project_reset_status(
        self, session_token: str
    ) -> ProjectResetRequestRecord | None:
        """Fetch the latest OpenProject project reset request for this participant."""
        async with self._client() as client:
            resp = await client.get(
                "/api/v1/client/project-reset",
                headers={"Authorization": f"Bearer {session_token}"},
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        raw = resp.json().get("request")
        return ProjectResetRequestRecord.model_validate(raw) if raw is not None else None

    async def request_project_reset(
        self, session_token: str, reason: str = ""
    ) -> ProjectResetRequestRecord:
        """Submit an OpenProject project reset request to the workshop server."""
        req = ProjectResetRequestCreate(reason=reason)
        async with self._client() as client:
            resp = await client.post(
                "/api/v1/client/project-reset",
                headers={"Authorization": f"Bearer {session_token}"},
                json=req.model_dump(mode="json"),
            )
        if resp.status_code >= 400:
            raise WorkshopServerError(resp.status_code, _extract_error_detail(resp))
        return ProjectResetRequestRecord.model_validate(resp.json())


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
        refreshed = LocalClientSession.model_validate(
            {**session.model_dump(), **bootstrap.model_dump()}
        )
        if refreshed != session:
            store.save_session(refreshed)
            session = refreshed
        return session, bootstrap, False
    except WorkshopServerError as exc:
        if exc.status_code == 401:
            store.clear_session()
            return None, None, False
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
