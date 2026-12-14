"""Unit tests for client registration, local task pages and offline behavior."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from openproject_chain.client_web.app import create_client_app
from openproject_chain.client_web.session_store import (
    ClientSessionStore,
    OpenProjectAccessStatus,
    WorkshopServerClient,
    resolve_effective_api_key,
    verify_openproject_access,
)
from openproject_chain.config import ClientSettings, ServerSettings
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.security import hash_password
from openproject_chain.workflows.artifacts import resolve_openproject_target
from tests.unit.test_server_api import _FakeProvisioner


def _ok_checker(
    _base_url: str,
    _api_key: str,
    project_id: int | str,
    **_kwargs: Any,
) -> OpenProjectAccessStatus:
    return OpenProjectAccessStatus(
        ok=True,
        status_code=200,
        message=f"Zugriff auf Projekt #{project_id} OK.",
        project_name="Workshop Ada",
    )


def test_client_web_full_workshop_flow_and_offline_fallback(tmp_path: Path) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        openproject_api_key="server-admin-secret",
        data_dir=tmp_path,
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=_FakeProvisioner(),
    )

    client_settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        data_dir=tmp_path / "client_data",
        workspace_dir=tmp_path / "workspace",
    )
    srv_client = WorkshopServerClient(
        "http://workshop.test",
        transport=httpx.ASGITransport(app=server_app),
    )
    client_app = create_client_app(
        client_settings,
        server_client=srv_client,
        access_checker=_ok_checker,
    )
    tc = TestClient(client_app)

    # 1. Initial visit only asks for a display name.
    home = tc.get("/")
    assert home.status_code == 200
    assert "Workshop-Anmeldung" in home.text
    assert "OpenProject" not in home.text
    assert 'name="display_name"' in home.text
    assert 'name="project_id"' not in home.text
    assert 'name="openproject_api_key"' not in home.text

    # 2. A new name creates an isolated profile without a key.
    reg = tc.post(
        "/login",
        data={"display_name": "Ada Lovelace"},
        follow_redirects=True,
    )
    assert reg.status_code == 200
    assert client_settings.session_file_path.is_file()
    assert server_db.get_participant_by_display_name("Ada Lovelace") is not None
    assert client_settings.state_cache_path.is_file()
    session_raw = client_settings.session_file_path.read_text(encoding="utf-8")
    assert '"openproject_api_key"' not in session_raw
    assert "server-admin-secret" not in session_raw
    assert "Noch kein Projekt zugewiesen" in reg.text
    assert "Kein persönlicher OpenProject-API-Key hinterlegt" in reg.text
    assert "Wartet auf Freischaltung durch Dozenten" in reg.text

    # Locked task POST returns 403
    assert tc.post("/tasks/1a/run").status_code == 403

    participant = server_db.get_participant_by_display_name("Ada Lovelace")
    assert participant is not None
    server_db.update_participant(
        participant.id, project_id=1001, project_identifier="ws-ada", project_name="Workshop Ada"
    )

    # 3. Instructor unlocks all tasks -> client dashboard shows unlocked links
    for tid in ("1A", "1B", "2A", "2B", "2C"):
        server_db.set_task_unlocked(tid, True)

    no_key_run = tc.post("/tasks/1a/run")
    assert no_key_run.status_code == 400
    assert "Kein persönlicher OpenProject-API-Key hinterlegt" in no_key_run.text

    saved_key = tc.post("/settings/api-key", data={"openproject_api_key": "ada-personal-secret"})
    assert saved_key.status_code == 200
    assert "ada-personal-secret" not in client_settings.session_file_path.read_text(
        encoding="utf-8"
    )
    session = ClientSessionStore(client_settings).load_session()
    assert session is not None
    assert session.openproject_api_key == "ada-personal-secret"
    assert resolve_openproject_target(client_settings).api_key == "ada-personal-secret"
    old_format = ClientSessionStore(client_settings).load_session()
    assert old_format is not None
    client_settings.session_file_path.write_text(old_format.model_dump_json(), encoding="utf-8")
    migrated = ClientSessionStore(client_settings).load_session()
    assert migrated is not None
    assert migrated.openproject_api_key == "ada-personal-secret"
    assert "ada-personal-secret" not in client_settings.session_file_path.read_text(
        encoding="utf-8"
    )

    dash = tc.get("/dashboard")
    assert dash.status_code == 200
    assert "5 / 5" in dash.text
    assert 'href="/tasks/1a"' in dash.text

    # 4. The unified page shows the real local file and executes saved Python code.
    page_1a = tc.get("/tasks/1a")
    assert page_1a.status_code == 200
    assert "workspace/task_1a.py" in page_1a.text
    source = client_app.state.workspace.file("1B")
    source.write_text("print('aus Teilnehmerdatei')\n", encoding="utf-8")
    page_1b = tc.get("/tasks/1b")
    assert "aus Teilnehmerdatei" in page_1b.text
    r1b = tc.post("/tasks/1b/run", follow_redirects=False)
    assert r1b.status_code == 303
    assert r1b.headers["location"] == "/tasks/1b"
    r1b = tc.get(r1b.headers["location"])
    assert "aus Teilnehmerdatei" in r1b.text
    assert "Teilweise korrekt" in r1b.text
    assert "ada-personal-secret" not in r1b.text
    assert source.read_text(encoding="utf-8") == "print('aus Teilnehmerdatei')\n"
    assert "workspace/task_2a.py" in tc.get("/tasks/2a").text
    assert "workspace/task_2b.py" in tc.get("/tasks/2b").text
    assert "workspace/task_2c.py" in tc.get("/tasks/2c").text

    # 5. Offline fallback when server is unreachable
    def _failing_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Workshop server down")

    offline_app = create_client_app(
        client_settings,
        server_client=WorkshopServerClient(
            "http://workshop.test",
            transport=httpx.MockTransport(_failing_handler),
        ),
        access_checker=_ok_checker,
    )
    offline_tc = TestClient(offline_app)
    offline_dash = offline_tc.get("/dashboard")
    assert offline_dash.status_code == 200
    assert "Offline-Cache aktiv" in offline_dash.text


def test_personal_api_key_never_sent_to_server_and_settings_handles_401_403(
    tmp_path: Path,
) -> None:
    captured_server_bodies: list[bytes] = []

    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        data_dir=tmp_path,
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=_FakeProvisioner(),
    )
    inner_transport = httpx.ASGITransport(app=server_app)

    class _SpyTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            captured_server_bodies.append(request.content)
            return await inner_transport.handle_async_request(request)

    def _op_handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        if auth == "Bearer bad-key":
            return httpx.Response(401, json={"message": "Unauthorized"})
        if auth == "Bearer no-member-key" and request.url.path != "/api/v3/users/me":
            return httpx.Response(403, json={"message": "Forbidden"})
        if request.url.path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "id": 12, "login": "grace", "status": "active"}
            )
        if request.url.path == "/api/v3/projects":
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "_embedded": {
                        "elements": [
                            {
                                "id": 77,
                                "name": "Grace Projekt",
                                "identifier": "grace-projekt",
                                "_links": {
                                    "createWorkPackageImmediate": {
                                        "href": "/api/v3/projects/77/work_packages",
                                        "method": "post",
                                    }
                                },
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/v3/capabilities":
            return httpx.Response(404)
        if request.url.path == "/api/v3/projects/77/work_packages":
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "_embedded": {
                        "elements": [
                            {
                                "id": 1,
                                "_links": {
                                    "update": {"href": "/api/v3/work_packages/1", "method": "patch"}
                                },
                            }
                        ]
                    },
                },
            )
        return httpx.Response(200, json={"id": 77, "name": "Grace Projekt"})

    op_transport = httpx.MockTransport(_op_handler)

    def _real_checker(
        base_url: str, api_key: str, project_id: int | str, **kwargs: Any
    ) -> OpenProjectAccessStatus:
        return verify_openproject_access(
            base_url, api_key, project_id, transport=op_transport, **kwargs
        )

    client_settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        data_dir=tmp_path / "client_data",
    )
    client_app = create_client_app(
        client_settings,
        server_client=WorkshopServerClient("http://workshop.test", transport=_SpyTransport()),
        access_checker=_real_checker,
    )
    tc = TestClient(client_app)

    # Login succeeds without a key; validation happens in local settings.
    login = tc.post("/login", data={"display_name": "Grace Hopper"})
    assert login.status_code == 200
    assert "Kein persönlicher OpenProject-API-Key hinterlegt" in login.text
    participant = server_db.get_participant_by_display_name("Grace Hopper")
    assert participant is not None
    server_db.update_participant(participant.id, project_id=77)

    resp_401 = tc.post("/settings/api-key", data={"openproject_api_key": "bad-key"})
    assert resp_401.status_code == 400
    assert 'id="settings-api-key-error"' in resp_401.text
    assert "401" in resp_401.text
    # Ensure personal key was NEVER sent to workshop server
    assert all(b"bad-key" not in body for body in captured_server_bodies)

    # Update to key lacking project membership -> 403 inline error
    resp_403 = tc.post("/settings/api-key", data={"openproject_api_key": "no-member-key"})
    assert resp_403.status_code == 400
    assert 'id="settings-api-key-error"' in resp_403.text
    assert "403" in resp_403.text
    assert server_db.get_participant_by_id(participant.id).openproject_login == "grace"  # type: ignore[union-attr]

    # Update to valid key -> succeeds and never exposes raw key in HTML
    resp_ok = tc.post("/settings/api-key", data={"openproject_api_key": "good-key"})
    assert resp_ok.status_code == 200
    assert "Berechtigungen geprüft" in resp_ok.text
    assert "good-key" not in resp_ok.text
    assert all(b"good-key" not in body for body in captured_server_bodies)
    assert server_db.get_participant_by_id(participant.id).openproject_user_id == 12  # type: ignore[union-attr]

    cleared = tc.post("/settings/api-key", data={"openproject_api_key": ""})
    assert cleared.status_code == 200
    assert server_db.get_participant_by_id(participant.id).openproject_login is None  # type: ignore[union-attr]


def test_openproject_links_follow_server_bootstrap_without_key(tmp_path: Path) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="secret",
        openproject_base_url="https://first.example.com/op",
        data_dir=tmp_path / "server",
    )
    server_app = create_server_app(server_settings, provisioner=_FakeProvisioner())
    client_settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        data_dir=tmp_path / "client",
    )
    client_app = create_client_app(
        client_settings,
        server_client=WorkshopServerClient(
            "http://workshop.test", transport=httpx.ASGITransport(app=server_app)
        ),
    )
    tc = TestClient(client_app)
    assert tc.post("/login", data={"display_name": "Alice"}).status_code == 200
    for path in ("/dashboard", "/settings"):
        page = tc.get(path)
        assert (
            'href="https://first.example.com/op" target="_blank" rel="noopener noreferrer"'
            in page.text
        )
        assert "OpenProject öffnen" in page.text
        assert "api_key=" not in page.text
    server_settings.openproject_base_url = "https://second.example.com"
    for path in ("/dashboard", "/settings"):
        page = tc.get(path)
        assert (
            'href="https://second.example.com" target="_blank" rel="noopener noreferrer"'
            in page.text
        )
        assert 'href="https://first.example.com/op"' not in page.text
    assert (
        tc.post("/login", data={"display_name": "Bob"}, follow_redirects=False).status_code == 303
    )
    original = ClientSessionStore(client_settings).load_session()
    assert original is not None
    instructor = TestClient(server_app)
    instructor.post("/api/v1/instructor/login", json={"username": "instructor", "password": "pw"})
    reset = instructor.post(
        f"/api/v1/instructor/participants/{original.participant_id}/reset-session"
    )
    code = reset.json()["recovery_code"]
    assert tc.get("/").status_code == 200
    assert ClientSessionStore(client_settings).load_session() is None
    assert tc.get("/recover").status_code == 200
    assert tc.post("/recover", data={"recovery_code": "x" * 32}).status_code == 401
    restored = tc.post("/recover", data={"recovery_code": code}, follow_redirects=False)
    assert restored.status_code == 303
    again = ClientSessionStore(client_settings).load_session()
    assert again is not None
    assert again.participant_id == original.participant_id
    assert again.session_token != original.session_token


def test_api_key_priority_session_over_env_fallback(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENPROJECT_API_KEY", "env-fallback-key")
    cfg = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        openproject_api_key="env-fallback-key",
        data_dir=tmp_path / "client_data",
    )
    key_env, src_env = resolve_effective_api_key(None, cfg)
    assert key_env == "env-fallback-key"
    assert src_env == "env"

    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        data_dir=tmp_path,
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=_FakeProvisioner(),
    )
    client_app = create_client_app(
        cfg,
        server_client=WorkshopServerClient(
            "http://workshop.test",
            transport=httpx.ASGITransport(app=server_app),
        ),
        access_checker=_ok_checker,
    )
    tc = TestClient(client_app)

    # Login without entering key in form falls back to OPENPROJECT_API_KEY
    login_resp = tc.post(
        "/login",
        data={"display_name": "Env User", "openproject_api_key": ""},
        follow_redirects=False,
    )
    assert login_resp.status_code == 303
    assert login_resp.headers["location"] == "/dashboard"
    participant = server_db.get_participant_by_display_name("Env User")
    assert participant is not None
    server_db.update_participant(participant.id, project_id=88)

    # Session key overrides env key
    loaded = ClientSessionStore(cfg).load_session()
    assert loaded is not None
    with_session_key = loaded.model_copy(update={"openproject_api_key": "ui-session-key"})
    key_sess, src_sess = resolve_effective_api_key(with_session_key, cfg)
    assert key_sess == "ui-session-key"
    assert src_sess == "session"


def test_task_start_error_handling_and_button_state_recovery(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        data_dir=tmp_path,
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=_FakeProvisioner(),
    )
    cfg = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        data_dir=tmp_path / "client_data",
        workspace_dir=tmp_path / "workspace",
    )
    client_app = create_client_app(
        cfg,
        server_client=WorkshopServerClient(
            "http://workshop.test",
            transport=httpx.ASGITransport(app=server_app),
        ),
        access_checker=_ok_checker,
    )
    tc = TestClient(client_app)
    assert tc.post("/login", data={"display_name": "Ada"}).status_code == 200
    participant = server_db.get_participant_by_display_name("Ada")
    assert participant is not None
    server_db.update_participant(participant.id, project_id=42)
    server_db.set_task_unlocked("1B", True)

    # Task page includes design-system #task-error banner, run label, stop button, and JS checks
    task_page = tc.get("/tasks/1b")
    assert task_page.status_code == 200
    assert 'id="task-error" class="opc-banner danger" role="alert" hidden' in task_page.text
    assert 'id="task-progress"' in task_page.text
    assert "task-progress-bar" in task_page.text
    assert "Aufgabenstellung" in task_page.text
    assert "Was du in der Datei ergänzt" in task_page.text
    assert "Was beim Ausführen geprüft wird" in task_page.text
    assert "data-run-label" in task_page.text
    assert 'id="task-stop"' in task_page.text
    assert "response.ok" in task_page.text
    assert "DOMParser" in task_page.text
    assert "Netzwerkfehler beim Starten der Aufgabe" in task_page.text

    # 1. Missing API key returns 400 with visible #task-error banner
    no_key = tc.post("/tasks/1b/run")
    assert no_key.status_code == 400
    assert 'id="task-error" class="opc-banner danger" role="alert">' in no_key.text
    assert "Kein persönlicher OpenProject-API-Key hinterlegt." in no_key.text

    # 2. Concurrent execution returns 409 with visible #task-error banner
    assert tc.post("/settings/api-key", data={"openproject_api_key": "ada-key"}).status_code == 200

    async def _already_running(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("Diese Aufgabe wird bereits ausgeführt.")

    monkeypatch.setattr(client_app.state.task_executor, "run", _already_running)
    conflict = tc.post("/tasks/1b/run")
    assert conflict.status_code == 409
    assert 'id="task-error" class="opc-banner danger" role="alert">' in conflict.text
    assert "Diese Aufgabe wird bereits ausgeführt." in conflict.text

    # 3. Locked task returns 403 plain-text error
    server_db.set_task_unlocked("1B", False)
    locked = tc.post("/tasks/1b/run")
    assert locked.status_code == 403
    assert "Aufgabe gesperrt" in locked.text
