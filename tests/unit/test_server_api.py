"""Unit tests for the workshop server REST API, auth, registration, reconnect, and seeding."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi.testclient import TestClient

from openproject_chain.clients.seeding import SeedResult
from openproject_chain.config import ServerSettings
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.provisioning import ProvisionedProject
from openproject_chain.server.security import RateLimiter, hash_password, hash_token


class _FakeProvisioner:
    def __init__(self, *, mode: Literal["auto_create", "pool"] = "auto_create") -> None:
        self.mode = mode
        self._next_project_id = 1000
        self.seed_calls: list[tuple[int, str]] = []

    def provision_project(self, display_name: str, db: ServerDatabase) -> ProvisionedProject:
        if self.mode == "pool":
            pooled = db.claim_pool_project()
            if pooled is None:
                raise RuntimeError("Pool exhausted")
            return ProvisionedProject(
                project_id=pooled.project_id,
                project_identifier=pooled.project_identifier,
                project_name=pooled.project_name,
            )
        self._next_project_id += 1
        pid = self._next_project_id
        slug = display_name.lower().replace(" ", "-")
        return ProvisionedProject(
            project_id=pid,
            project_identifier=f"ws-{slug}-{pid}",
            project_name=f"OpenProject-Chain: {display_name}",
        )

    def seed_project(
        self,
        project_id: int,
        action: Literal["stage_1", "stage_2", "reset"],
    ) -> SeedResult:
        self.seed_calls.append((project_id, action))
        return SeedResult(
            project_id=project_id,
            action=action,
            created_work_packages=10 if action == "stage_1" else 0,
            created_comments=4 if action == "stage_1" else (1 if action == "stage_2" else 0),
            deleted_work_packages=10 if action == "reset" else 0,
        )


def _make_test_client(
    tmp_path: Path,
    *,
    mode: Literal["auto_create", "pool"] = "auto_create",
    rate_limit: int = 30,
) -> tuple[TestClient, ServerDatabase, _FakeProvisioner]:
    settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_username="instructor",
        instructor_password_hash=hash_password("super-secret-pw", iterations=1_000),
        session_secret_key="test-session-secret-key",
        openproject_base_url="https://op.example.com",
        openproject_client_api_key="op-client-key",
        project_assignment_mode=mode,
        server_db_path=tmp_path / "server.sqlite",
    )
    db = ServerDatabase(settings.server_db_path)
    prov = _FakeProvisioner(mode=mode)
    app = create_server_app(
        settings,
        database=db,
        provisioner=prov,
        rate_limiter=RateLimiter(max_requests=rate_limit, window_seconds=60.0),
    )
    return TestClient(app), db, prov


def test_self_registration_conflict_bootstrap_and_runs(tmp_path: Path) -> None:
    client, _db, _prov = _make_test_client(tmp_path)

    # 1. Register participant
    reg = client.post("/api/v1/client/register", json={"display_name": "  Ada Lovelace  "})
    assert reg.status_code == 200
    data = reg.json()
    assert data["display_name"] == "Ada Lovelace"
    assert data["session_token"]
    assert data["openproject"]["project_id"] == 1001
    assert data["scenario"]["remaining_workdays"] == 30
    assert data["unlocked_tasks"] == []

    token = data["session_token"]

    # 2. Case-insensitive duplicate display_name -> 409 Conflict
    dup = client.post("/api/v1/client/register", json={"display_name": "ada lovelace"})
    assert dup.status_code == 409

    # 3. Bearer auth required on bootstrap & runs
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


def test_instructor_workflow_reconnect_seed_and_delete(tmp_path: Path) -> None:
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

    # Register Grace
    reg = client.post("/api/v1/client/register", json={"display_name": "Grace Hopper"})
    assert reg.status_code == 200
    pid = reg.json()["participant_id"]
    old_token = reg.json()["session_token"]

    # Unlock 1A and 2B
    t1 = client.patch("/api/v1/instructor/tasks/1A", json={"unlocked": True})
    assert t1.status_code == 200
    assert t1.json()["unlocked_tasks"] == ["1A"]
    t2 = client.patch("/api/v1/instructor/tasks/2B", json={"unlocked": True})
    assert t2.status_code == 200
    assert t2.json()["unlocked_tasks"] == ["1A", "2B"]
    assert client.patch("/api/v1/instructor/tasks/9Z", json={"unlocked": True}).status_code == 404

    # Close registration -> new client gets 403
    settings_resp = client.patch(
        "/api/v1/instructor/settings",
        json={"registration_open": False},
    )
    assert settings_resp.status_code == 200
    assert settings_resp.json()["registration_open"] is False
    closed_reg = client.post("/api/v1/client/register", json={"display_name": "Alan Turing"})
    assert closed_reg.status_code == 403

    # Generate 6-digit reconnect code -> Grace reconnects -> old token invalidated
    code_resp = client.post(f"/api/v1/instructor/participants/{pid}/reconnect-code")
    assert code_resp.status_code == 200
    code = code_resp.json()["reconnect_code"]
    assert len(code) == 6
    assert code.isdigit()

    rec = client.post(
        "/api/v1/client/reconnect",
        json={"display_name": "Grace Hopper", "reconnect_code": code},
    )
    assert rec.status_code == 200
    new_token = rec.json()["session_token"]
    assert new_token != old_token

    # Old token is now rejected; new token works
    assert (
        client.get(
            "/api/v1/client/bootstrap",
            headers={"Authorization": f"Bearer {old_token}"},
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/v1/client/bootstrap",
            headers={"Authorization": f"Bearer {new_token}"},
        ).status_code
        == 200
    )

    # Reusing the one-time reconnect code fails
    assert (
        client.post(
            "/api/v1/client/reconnect",
            json={"display_name": "Grace Hopper", "reconnect_code": code},
        ).status_code
        == 401
    )

    # Expired reconnect code is rejected
    db.create_reconnect_code(pid, hash_token("999999"), datetime.now(UTC) - timedelta(minutes=1))
    assert (
        client.post(
            "/api/v1/client/reconnect",
            json={"display_name": "Grace Hopper", "reconnect_code": "999999"},
        ).status_code
        == 401
    )

    # Trigger Stage 2 seed for Grace
    seed_resp = client.post(
        "/api/v1/instructor/seed",
        json={"action": "stage_2", "participant_ids": [pid]},
    )
    assert seed_resp.status_code == 200
    assert seed_resp.json()["count"] == 1
    assert prov.seed_calls[-1] == (1001, "stage_2")

    # Dashboard shows Grace and unlocked tasks
    dash = client.get("/api/v1/instructor/dashboard")
    assert dash.status_code == 200
    dash_data = dash.json()
    assert dash_data["registration_open"] is False
    assert dash_data["unlocked_tasks"] == ["1A", "2B"]
    assert len(dash_data["participants"]) == 1
    assert dash_data["participants"][0]["task_statuses"]["1A"] == "ready"
    assert dash_data["participants"][0]["task_statuses"]["1B"] == "locked"

    # Delete participant + logout
    del_resp = client.delete(f"/api/v1/instructor/participants/{pid}")
    assert del_resp.status_code == 200
    assert client.delete(f"/api/v1/instructor/participants/{pid}").status_code == 404

    client.post("/api/v1/instructor/logout")
    assert client.get("/api/v1/instructor/dashboard").status_code == 401


def test_rate_limit_and_pool_assignment_mode(tmp_path: Path) -> None:
    client, db, _prov = _make_test_client(tmp_path, mode="pool", rate_limit=2)
    db.add_pool_project(501, "pool-1", "Pool Project 1")

    r1 = client.post("/api/v1/client/register", json={"display_name": "Pool User 1"})
    assert r1.status_code == 200
    assert r1.json()["openproject"]["project_id"] == 501

    # Pool exhausted -> 503
    r2 = client.post("/api/v1/client/register", json={"display_name": "Pool User 2"})
    assert r2.status_code == 503

    # 3rd request hits rate limit -> 429
    r3 = client.post("/api/v1/client/register", json={"display_name": "Pool User 3"})
    assert r3.status_code == 429
