"""Unit tests for the workshop server REST API, manual participants, login, and seeding."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

import pytest
from fastapi.testclient import TestClient

from openproject_chain.clients.seeding import SeedResult
from openproject_chain.config import ServerSettings
from openproject_chain.schemas.api import CourseProject
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import DuplicateDisplayNameError, ServerDatabase
from openproject_chain.server.security import RateLimiter, hash_password


class _FakeProvisioner:
    def __init__(self) -> None:
        self.seed_calls: list[tuple[int, str]] = []

    def list_projects(self) -> list[CourseProject]:
        return [
            CourseProject(
                project_id=project_id,
                project_identifier=f"ws-{project_id}",
                project_name=f"Workshop {project_id}",
            )
            for project_id in (42, 43, 44)
        ]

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


def test_health_reports_database_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db, _prov = _make_test_client(tmp_path)
    assert client.get("/health").status_code == 200

    def deny_write() -> None:
        raise sqlite3.OperationalError("attempt to write a readonly database")

    monkeypatch.setattr(db, "check_writable", deny_write)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["detail"] == "Server database is not writable."


def test_login_creates_private_profile_and_never_leaks_api_key(tmp_path: Path) -> None:
    client, db, _prov = _make_test_client(tmp_path)
    assert client.post("/api/v1/client/register", json={"display_name": "Ada"}).status_code == 404
    assert client.get("/api/v1/client/available-projects").status_code == 404

    login = client.post("/api/v1/client/login", json={"display_name": "  Ada Lovelace  "})
    assert login.status_code == 200
    data = login.json()
    assert data["display_name"] == "Ada Lovelace"
    assert data["session_token"]
    assert data["openproject"]["project_id"] == 0
    assert "api_key" not in data["openproject"]
    assert "server-admin-secret-key" not in login.text
    assert data["scenario"]["remaining_workdays"] == 30
    assert data["unlocked_tasks"] == []

    token = data["session_token"]
    dup_login = client.post("/api/v1/client/login", json={"display_name": "ada lovelace"})
    assert dup_login.status_code == 409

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
    assert boot.json()["openproject"]["project_id"] == 0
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


def test_name_cannot_claim_existing_profile_or_project(tmp_path: Path) -> None:
    client, db, _prov = _make_test_client(tmp_path)
    placeholder = db.create_participant(
        display_name="Platzhalter", project_id=1001, project_name="Mein Projekt"
    )
    assert (
        client.post("/api/v1/client/login", json={"display_name": "Platzhalter"}).status_code == 409
    )
    claim = client.post("/api/v1/client/login", json={"display_name": "Eigener Name"})
    assert claim.status_code == 200
    assert claim.json()["openproject"]["project_id"] == 0
    assert db.get_participant_by_id(placeholder.id).display_name == "Platzhalter"  # type: ignore[union-attr]
    assert len(db.list_participants()) == 2
    other = client.post(
        "/api/v1/client/login", json={"display_name": "Noch jemand", "project_id": 1001}
    )
    assert other.status_code == 422
    assert (
        client.post("/api/v1/client/login", json={"display_name": "Eigener Name"}).status_code
        == 409
    )
    with pytest.raises(DuplicateDisplayNameError):
        db.upsert_participant("Eigener Name", project_id=1002)
    assert db.get_participant_by_id(claim.json()["participant_id"]).project_id == 0  # type: ignore[union-attr]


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
    assert len(db.list_participants()) == 2
    assert db.reset_participant_session(1)
    assert db.get_participant_by_id(1).has_active_session is False  # type: ignore[union-attr]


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
    first_login = client.post("/api/v1/client/login", json={"display_name": "Grace Hopper"})
    assert first_login.status_code == 200
    old_token = first_login.json()["session_token"]
    pid = first_login.json()["participant_id"]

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

    # A project may belong to only one participant, including through the API.
    duplicate_project = client.post(
        "/api/v1/instructor/participants",
        json={"display_name": "Ada Lovelace", "project_id": 44},
    )
    assert duplicate_project.status_code == 409
    assert "bereits zugewiesen" in duplicate_project.json()["detail"]
    second = client.post(
        "/api/v1/instructor/participants",
        json={"display_name": "Ada Lovelace", "project_id": 43},
    )
    assert second.status_code == 201
    reassignment = client.patch(
        f"/api/v1/instructor/participants/{second.json()['id']}",
        json={"project_id": 44},
    )
    assert reassignment.status_code == 409
    assert db.get_participant_by_id(second.json()["id"]).project_id == 43  # type: ignore[union-attr]
    assert (
        client.delete(f"/api/v1/instructor/participants/{second.json()['id']}").status_code == 200
    )

    # Reset session revokes the token; the name alone never restores the profile.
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
    assert second_login.status_code == 409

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
    assert dash_data["participants"][0]["has_active_session"] is False

    # Delete participant -> token invalidated
    del_resp = client.delete(f"/api/v1/instructor/participants/{pid}")
    assert del_resp.status_code == 200
    assert db.list_participants() == []
    assert (
        client.get(
            "/api/v1/client/bootstrap",
            headers={"Authorization": f"Bearer {old_token}"},
        ).status_code
        == 401
    )


def test_login_rate_limiter_enforced(tmp_path: Path) -> None:
    client, _db, _prov = _make_test_client(tmp_path, rate_limit=2)
    assert client.post("/api/v1/client/login", json={"display_name": "U1"}).status_code == 200
    assert client.post("/api/v1/client/login", json={"display_name": "U2"}).status_code == 200
    assert client.post("/api/v1/client/login", json={"display_name": "U3"}).status_code == 429

    # Reverse-proxy IP header separates clients; instructor login is also rate-limited
    assert (
        client.post(
            "/api/v1/client/login",
            json={"display_name": "U4"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/instructor/login",
            json={"username": "instructor", "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.20"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/instructor/login",
            json={"username": "instructor", "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.20"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/instructor/login",
            json={"username": "instructor", "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.20"},
        ).status_code
        == 429
    )


def test_instructor_login_sets_secure_cookie_on_https_and_seed_skips_unassigned(
    tmp_path: Path,
) -> None:
    client, db, prov = _make_test_client(tmp_path)
    login_resp = client.post(
        "/api/v1/instructor/login",
        json={"username": "instructor", "password": "super-secret-pw"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert login_resp.status_code == 200
    assert "secure" in login_resp.headers.get("set-cookie", "").lower()

    # Re-login over plain http TestClient so cookie is sent on subsequent http requests
    assert (
        client.post(
            "/api/v1/instructor/login",
            json={"username": "instructor", "password": "super-secret-pw"},
        ).status_code
        == 200
    )

    # Unassigned participant (project_id=0) must be skipped by bulk seeding
    client.post("/api/v1/client/login", json={"display_name": "NoProject"})
    assigned = client.post("/api/v1/client/login", json={"display_name": "WithProject"}).json()
    db.update_participant(assigned["participant_id"], project_id=77)
    seed_resp = client.post("/api/v1/instructor/seed", json={"action": "stage_1"})
    assert seed_resp.status_code == 200
    assert seed_resp.json()["count"] == 1
    assert prov.seed_calls == [(77, "stage_1")]


def test_openproject_identity_is_bound_to_session_and_can_be_replaced(tmp_path: Path) -> None:
    client, db, _ = _make_test_client(tmp_path)
    alice = client.post("/api/v1/client/login", json={"display_name": "Alice"}).json()
    bob = client.post("/api/v1/client/login", json={"display_name": "Bob"}).json()
    url = "/api/v1/client/openproject-identity"
    alice_auth = {"Authorization": f"Bearer {alice['session_token']}"}
    bob_auth = {"Authorization": f"Bearer {bob['session_token']}"}
    assert client.put(url, json={"user_id": 12, "login": "alice.op"}).status_code == 401
    assert client.put(url, headers=alice_auth, json={"user_id": 12}).status_code == 422
    assert (
        client.put(
            url,
            headers=alice_auth,
            json={"user_id": 12, "login": "alice.op", "api_key": "must-not-send"},
        ).status_code
        == 422
    )
    assert (
        client.put(url, headers=alice_auth, json={"user_id": 12, "login": "alice.op"}).status_code
        == 200
    )
    assert (
        client.put(url, headers=bob_auth, json={"user_id": 12, "login": "fake"}).status_code == 409
    )
    assert db.get_participant_by_id(bob["participant_id"]).openproject_login is None  # type: ignore[union-attr]
    changed = client.put(url, headers=alice_auth, json={"user_id": 13, "login": "alice.new"})
    assert changed.status_code == 200
    assert changed.json()["openproject_user_id"] == 13
    assert (
        client.put(url, headers=alice_auth, json={"user_id": None, "login": None}).status_code
        == 200
    )
    assert db.get_participant_by_id(alice["participant_id"]).openproject_login is None  # type: ignore[union-attr]

    client.post(
        "/api/v1/instructor/login", json={"username": "instructor", "password": "super-secret-pw"}
    )
    assert (
        client.get("/api/v1/instructor/dashboard").json()["participants"][0]["openproject_login"]
        is None
    )


def test_recovery_code_is_one_time_and_preserves_profile(tmp_path: Path) -> None:
    client, db, _ = _make_test_client(tmp_path)
    first = client.post("/api/v1/client/login", json={"display_name": "Alice"}).json()
    pid = first["participant_id"]
    auth = {"Authorization": f"Bearer {first['session_token']}"}
    assert client.post(f"/api/v1/instructor/participants/{pid}/reset-session").status_code == 401
    client.post(
        "/api/v1/instructor/login", json={"username": "instructor", "password": "super-secret-pw"}
    )
    reset = client.post(f"/api/v1/instructor/participants/{pid}/reset-session")
    code = reset.json()["recovery_code"]
    assert code not in db.db_path.read_bytes().decode("utf-8", errors="ignore")
    assert client.get("/api/v1/client/bootstrap", headers=auth).status_code == 401
    assert client.post("/api/v1/client/login", json={"display_name": "Alice"}).status_code == 409
    recovered = client.post("/api/v1/client/recover", json={"recovery_code": code})
    assert recovered.status_code == 200
    assert recovered.json()["participant_id"] == pid
    assert recovered.json()["session_token"] != first["session_token"]
    assert client.post("/api/v1/client/recover", json={"recovery_code": code}).status_code == 401
    assert db.get_participant_by_id(pid).has_active_session is True  # type: ignore[union-attr]
