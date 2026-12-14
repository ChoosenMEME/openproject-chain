"""Unit tests for the Instructor HTML Web Interface (/instructor)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from openproject_chain.config import ServerSettings
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.security import hash_password
from openproject_chain.server.sse import SSEBroadcaster
from tests.unit.test_server_api import _FakeProvisioner


def _make_instructor_client(tmp_path: Path) -> tuple[TestClient, ServerDatabase, SSEBroadcaster]:
    settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_username="instructor",
        instructor_password_hash=hash_password("secret-pw", iterations=1_000),
        session_secret_key="instructor-ui-secret",
        data_dir=tmp_path,
    )
    db = ServerDatabase(settings.server_db_path)
    bus = SSEBroadcaster()
    app = create_server_app(
        settings,
        database=db,
        provisioner=_FakeProvisioner(),
        broadcaster=bus,
    )
    return TestClient(app), db, bus


async def test_instructor_ui_login_crud_unlock_reset_session_seed_and_delete(
    tmp_path: Path,
) -> None:
    client, db, bus = _make_instructor_client(tmp_path)

    # Unauthenticated access redirects to login
    anon = client.get("/instructor", follow_redirects=False)
    assert anon.status_code == 303
    assert anon.headers["location"] == "/instructor/login"

    # Invalid login preserves username and returns 401
    bad = client.post(
        "/instructor/login",
        data={"username": "instructor", "password": "wrong"},
    )
    assert bad.status_code == 401
    assert 'value="instructor"' in bad.text

    # Valid login redirects to /instructor
    good = client.post(
        "/instructor/login",
        data={"username": "instructor", "password": "secret-pw"},
        follow_redirects=True,
    )
    assert good.status_code == 200
    assert "Dozenten-Steuerung" in good.text
    assert 'class="ds-shell"' in good.text
    assert "Registrierung" not in good.text
    assert '<select id="create_project_id"' in good.text
    assert 'Workshop 42 (ws-42, #42)' in good.text

    # Create participant manually via UI form
    created = client.post(
        "/instructor/participants/create",
        data={
            "display_name": "Ada Lovelace",
            "project_id": "42",
        },
    )
    assert created.status_code == 200
    assert "Ada Lovelace" in created.text
    participants = db.list_participants()
    assert len(participants) == 1
    pid = participants[0].id
    assert participants[0].project_identifier == "ws-42"
    assert 'value="42" disabled' in created.text
    duplicate = client.post(
        "/instructor/participants/create",
        data={"display_name": "Grace Hopper", "project_id": "42"},
    )
    assert "bereits zugewiesen" in duplicate.text
    assert len(db.list_participants()) == 1

    # Edit participant via UI form
    edited = client.post(
        f"/instructor/participants/{pid}/edit",
        data={
            "display_name": "Ada Byron",
            "project_id": "43",
        },
    )
    assert edited.status_code == 200
    assert "Ada Byron" in edited.text
    updated = db.get_participant_by_id(pid)
    assert updated is not None
    assert updated.project_id == 43

    # A prepared name cannot be claimed by entering it. The instructor can still revoke
    # an existing session for an already provisioned profile.
    login_resp = client.post("/api/v1/client/login", json={"display_name": "Ada Byron"})
    assert login_resp.status_code == 409
    assert db.activate_participant_session(pid, "existing-token-hash") is not None
    reset_page = client.post(f"/instructor/participants/{pid}/reset-session")
    assert reset_page.status_code == 200
    assert "Session für" in reset_page.text
    assert "zurückgesetzt" in reset_page.text
    after_reset = db.get_participant_by_id(pid)
    assert after_reset is not None
    assert after_reset.has_active_session is False

    # Toggle task 1A via UI form -> triggers SSE push
    async with bus.subscribe() as queue:
        toggle = client.post(
            "/instructor/tasks/1A/toggle",
            data={"unlocked": "true"},
            follow_redirects=True,
        )
        assert toggle.status_code == 200
        assert "Aufgabe 1A freigeschaltet." in toggle.text
        ev = queue.get_nowait()
        assert ev.event == "task_unlocked"
        assert ev.task_id == "1A"

    # Trigger Stage 2 seed via UI
    seed_page = client.post(
        "/instructor/seed",
        data={"action": "stage_2"},
        follow_redirects=True,
    )
    assert seed_page.status_code == 200
    assert "stage_2" in seed_page.text

    # Edit and delete confirmation dialogs exist on dashboard and delete works
    assert f'id="edit-participant-{pid}"' in seed_page.text
    assert f'id="delete-participant-{pid}"' in seed_page.text
    assert 'class="ds-dialog"' in seed_page.text

    deleted = client.post(
        f"/instructor/participants/{pid}/delete",
        follow_redirects=True,
    )
    assert deleted.status_code == 200
    assert db.list_participants() == []

    # Logout clears session
    logout = client.post("/instructor/logout", follow_redirects=False)
    assert logout.status_code == 303
    assert logout.headers["location"] == "/instructor/login"
