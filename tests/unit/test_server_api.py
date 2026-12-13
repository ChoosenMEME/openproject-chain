"""Unit tests for the workshop server REST API, manual participants, login, and seeding."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

from fastapi.testclient import TestClient

from openproject_chain.clients.seeding import SeedResult
from openproject_chain.config import ServerSettings
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.security import RateLimiter, hash_password


class _FakeProvisioner:
    def __init__(self) -> None:
        self.seed_calls: list[tuple[int, str]] = []

    def seed_project(
        self,
        project_id: int,
        action: Literal["stage_1", "stage_2", "reset"],
    ) -> SeedResult:
        self.seed_calls.append((project_id, action))
        return SeedResult(
            project_id=project_id,
            action=action,
            created_work_packages=12 if action == "stage_1" else 0,
            created_comments=4 if action == "stage_1" else (1 if action == "stage_2" else 0),
            deleted_work_packages=10 if action == "reset" else 0,
        )


def _make_test_client(
    tmp_path: Path,
    *,
    rate_limit: int = 30,
) -> tuple[TestClient, ServerDatabase, _FakeProvisioner]:
    settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_username="instructor",
        instructor_password_hash=hash_password("super-secret-pw", iterations=1_000),
        session_secret_key="test-session-secret-key",
        openproject_base_url="https://op.example.com",
        openproject_api_key="server-admin-secret-key",
        data_dir=tmp_path,
    )
    db = ServerDatabase(settings.server_db_path)
    prov = _FakeProvisioner()
    app = create_server_app(
        settings,
        database=db,
        provisioner=prov,
        rate_limiter=RateLimiter(max_requests=rate_limit, window_seconds=60.0),
    )
    return TestClient(app), db, prov


def test_login_uses_prepared_projects_and_never_leaks_api_key(tmp_path: Path) -> None:
    client, db, _prov = _make_test_client(tmp_path)

    # 1. Unknown participant -> 404 and NO participant created in DB
    missing = client.post("/api/v1/client/login", json={"display_name": "Unknown User"})
    assert missing.status_code == 404
    assert "Name unbekannt" in missing.json()["detail"]
    assert db.list_participants() == []

    # 2. The old registration endpoint is unused; first login claims a project.
    assert client.post("/api/v1/client/register", json={"display_name": "Ada"}).status_code == 404

    # 3. Instructor creates participant manually
    db.create_participant(
        display_name="Ada Lovelace",
        project_id=1001,
        project_identifier="ws-ada",
        project_name="Workshop Ada",
    )
    projects = client.get("/api/v1/client/available-projects")
    assert projects.status_code == 200
    assert projects.json() == [
        {
            "project_id": 1001,
            "project_identifier": "ws-ada",
            "project_name": "Workshop Ada",
        }
    ]

    # 4. Case-insensitive login succeeds and NEVER returns server OPENPROJECT_API_KEY
    login = client.post("/api/v1/client/login", json={"display_name": "  ada lovelace  "})
    assert login.status_code == 200
    data = login.json()
    assert data["display_name"] == "Ada Lovelace"
    assert data["session_token"]
    assert data["openproject"]["project_id"] == 1001
    assert "api_key" not in data["openproject"]
    assert "server-admin-secret-key" not in login.text
    assert data["scenario"]["remaining_workdays"] == 30
    assert data["unlocked_tasks"] == []
    assert client.get("/api/v1/client/available-projects").json() == []

    token = data["session_token"]

    # 5. Double login while session is active -> 409 Conflict
    dup_login = client.post("/api/v1/client/login", json={"display_name": "Ada Lovelace"})
    assert dup_login.status_code == 409

    # 6. Bearer auth required on bootstrap & runs; bootstrap also never leaks api_key
    assert client.get("/api/v1/client/bootstrap").status_code == 401
    assert (
        client.get(
            "/api/v1/client/bootstrap",
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 401
    )

    boot = client.get(
        "/api/v1/client/bootstrap",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert boot.status_code == 200
    assert boot.json()["openproject"]["project_id"] == 1001
    assert "api_key" not in boot.json()["openproject"]
    assert "server-admin-secret-key" not in boot.text

    run_resp = client.post(
        "/api/v1/client/runs",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "task_id": "2B",
            "status": "completed",
            "is_valid": True,
            "selected_method": "Dokumentenanalyse",
            "total_effort_days": 28.0,
            "buffer_days": 2.0,
            "duration_sec": 3.4,
            "revision_count": 1,
        },
    )
    assert run_resp.status_code == 200
    assert run_resp.json()["run_status"] == "completed"


def test_first_login_claims_project_with_chosen_name(tmp_path: Path) -> None:
    client, db, _prov = _make_test_client(tmp_path)
    placeholder = db.create_participant(
        display_name="Platzhalter", project_id=1001, project_name="Mein Projekt"
    )
    db.create_participant(display_name="Andere Person", project_id=1002)

    claim = client.post(
        "/api/v1/client/login",
        json={"display_name": "Eigener Name", "project_id": 1001},
    )
    assert claim.status_code == 200
    assert claim.json()["display_name"] == "Eigener Name"
    assert claim.json()["openproject"]["project_id"] == 1001
    assert db.get_participant_by_id(placeholder.id).display_name == "Eigener Name"  # type: ignore[union-attr]
    assert len(db.list_participants()) == 2
    synced, sync_status = db.upsert_participant(
        display_name="Platzhalter", project_id=1001, project_name="Aktualisiertes Projekt"
    )
    assert sync_status == "updated"
    assert synced.id == placeholder.id
    assert synced.display_name == "Eigener Name"
    assert synced.project_name == "Aktualisiertes Projekt"
    assert len(db.list_participants()) == 2
    assert [p["project_id"] for p in client.get("/api/v1/client/available-projects").json()] == [
        1002
    ]

    duplicate = client.post(
        "/api/v1/client/login",
        json={"display_name": "Noch jemand", "project_id": 1001},
    )
    assert duplicate.status_code == 409
    wrong_project = client.post(
        "/api/v1/client/login",
        json={"display_name": "Eigener Name", "project_id": 1002},
    )
    assert wrong_project.status_code == 409

    assert db.reset_participant_session(placeholder.id)
    assert [p["project_id"] for p in client.get("/api/v1/client/available-projects").json()] == [
        1002
    ]
    again = client.post("/api/v1/client/login", json={"display_name": "eigener name"})
    assert again.status_code == 200
    assert again.json()["participant_id"] == placeholder.id


def test_existing_database_migrates_claim_state(tmp_path: Path) -> None:
    db_path = tmp_path / "server.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE participants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                display_name TEXT NOT NULL,
                display_name_normalized TEXT NOT NULL UNIQUE,
                session_token_hash TEXT UNIQUE,
                project_id INTEGER NOT NULL,
                project_identifier TEXT NOT NULL,
                project_name TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.executemany(
            """
            INSERT INTO participants
            (display_name, display_name_normalized, session_token_hash, project_id,
             project_identifier, project_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("Aktiv", "aktiv", "token-hash", 1, "ws-aktiv", "Aktiv", "2026-01-01"),
                ("Frei", "frei", None, 2, "ws-frei", "Frei", "2026-01-01"),
            ],
        )
    db = ServerDatabase(db_path)
    assert [p.project_id for p in db.list_available_projects()] == [2]
    assert db.reset_participant_session(1)
    assert [p.project_id for p in db.list_available_projects()] == [2]


def test_instructor_participant_crud_session_reset_seed_and_delete(tmp_path: Path) -> None:
    client, db, prov = _make_test_client(tmp_path)

    # Dashboard requires instructor login
    assert client.get("/api/v1/instructor/dashboard").status_code == 401
    assert (
        client.post(
            "/api/v1/instructor/login",
            json={"username": "instructor", "password": "wrong"},
        ).status_code
        == 401
    )

    login = client.post(
        "/api/v1/instructor/login",
        json={"username": "instructor", "password": "super-secret-pw"},
    )
    assert login.status_code == 200
    assert login.json()["authenticated"] is True

    # Create Grace via instructor API
    created = client.post(
        "/api/v1/instructor/participants",
        json={"display_name": "Grace Hopper", "project_id": 42},
    )
    assert created.status_code == 201
    pid = created.json()["id"]
    assert created.json()["project_identifier"] == "project-42"

    # Duplicate display_name -> 409
    dup_create = client.post(
        "/api/v1/instructor/participants",
        json={"display_name": "grace hopper", "project_id": 43},
    )
    assert dup_create.status_code == 409

    # Edit participant project_id and name
    edited = client.patch(
        f"/api/v1/instructor/participants/{pid}",
        json={"project_id": 44, "project_identifier": "ws-grace", "project_name": "Grace Thesis"},
    )
    assert edited.status_code == 200
    assert edited.json()["project_id"] == 44
    assert edited.json()["project_identifier"] == "ws-grace"

    # Grace logs in on device 1
    first_login = client.post("/api/v1/client/login", json={"display_name": "Grace Hopper"})
    assert first_login.status_code == 200
    old_token = first_login.json()["session_token"]

    # Reset session -> old token invalidated -> new login on device 2 succeeds
    reset_resp = client.post(f"/api/v1/instructor/participants/{pid}/reset-session")
    assert reset_resp.status_code == 200
    assert reset_resp.json()["reset"] is True
    assert (
        client.get(
            "/api/v1/client/bootstrap",
            headers={"Authorization": f"Bearer {old_token}"},
        ).status_code
        == 401
    )

    second_login = client.post("/api/v1/client/login", json={"display_name": "Grace Hopper"})
    assert second_login.status_code == 200
    new_token = second_login.json()["session_token"]
    assert new_token != old_token

    # Seed Stage 2
    seed_resp = client.post(
        "/api/v1/instructor/seed",
        json={"action": "stage_2", "participant_ids": [pid]},
    )
    assert seed_resp.status_code == 200
    assert seed_resp.json()["count"] == 1
    assert prov.seed_calls[-1] == (44, "stage_2")

    # Dashboard shows active session & participant
    dash = client.get("/api/v1/instructor/dashboard")
    assert dash.status_code == 200
    dash_data = dash.json()
    assert len(dash_data["participants"]) == 1
    assert dash_data["participants"][0]["has_active_session"] is True

    # Delete participant -> token invalidated
    del_resp = client.delete(f"/api/v1/instructor/participants/{pid}")
    assert del_resp.status_code == 200
    assert db.list_participants() == []
    assert (
        client.get(
            "/api/v1/client/bootstrap",
            headers={"Authorization": f"Bearer {new_token}"},
        ).status_code
        == 401
    )


def test_login_rate_limiter_enforced(tmp_path: Path) -> None:
    client, _db, _prov = _make_test_client(tmp_path, rate_limit=2)
    assert client.post("/api/v1/client/login", json={"display_name": "U1"}).status_code == 404
    assert client.post("/api/v1/client/login", json={"display_name": "U2"}).status_code == 404
    assert client.post("/api/v1/client/login", json={"display_name": "U3"}).status_code == 429
