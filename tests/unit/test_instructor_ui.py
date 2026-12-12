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
        server_db_path=tmp_path / "server.sqlite",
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


async def test_instructor_ui_login_unlock_reconnect_seed_and_delete(tmp_path: Path) -> None:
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

    # Register a participant via API
    reg = client.post("/api/v1/client/register", json={"display_name": "Ada Lovelace"})
    assert reg.status_code == 200
    pid = reg.json()["participant_id"]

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

    # Toggle registration closed
    reg_toggle = client.post(
        "/instructor/settings/registration",
        data={"registration_open": "false"},
        follow_redirects=True,
    )
    assert reg_toggle.status_code == 200
    assert db.is_registration_open() is False

    # Generate 6-digit reconnect code via UI
    code_page = client.post(f"/instructor/participants/{pid}/reconnect-code")
    assert code_page.status_code == 200
    assert "Einmal-Reconnect-Code" in code_page.text
    assert "Ada Lovelace" in code_page.text

    # Trigger Stage 2 seed via UI
    seed_page = client.post(
        "/instructor/seed",
        data={"action": "stage_2"},
        follow_redirects=True,
    )
    assert seed_page.status_code == 200
    assert "stage_2" in seed_page.text

    # Delete confirmation dialog exists on dashboard and delete works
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
