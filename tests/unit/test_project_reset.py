"""Unit tests for the OpenProject project reset request and instructor execution flow."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from openproject_chain.client_web.app import create_client_app
from openproject_chain.client_web.session_store import (
    OpenProjectAccessStatus,
    WorkshopServerClient,
)
from openproject_chain.config import ClientSettings, ServerSettings
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.security import hash_password
from openproject_chain.server.sse import SSEBroadcaster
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
        project_name=f"Workshop {project_id}",
    )


async def test_project_reset_request_execute_reject_and_stale_2c_checkpoint(
    tmp_path: Path,
) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_username="instructor",
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        openproject_api_key="server-admin-secret",
        data_dir=tmp_path,
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    prov = _FakeProvisioner()
    bus = SSEBroadcaster()
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=prov,
        broadcaster=bus,
    )
    srv_tc = TestClient(server_app)

    # Create two participants with distinct projects (42 and 43)
    ada_login = srv_tc.post("/api/v1/client/login", json={"display_name": "Ada"}).json()
    grace_login = srv_tc.post("/api/v1/client/login", json={"display_name": "Grace"}).json()
    server_db.update_participant(
        ada_login["participant_id"],
        project_id=42,
        project_identifier="ws-42",
        project_name="Workshop 42",
    )
    server_db.update_participant(
        grace_login["participant_id"],
        project_id=43,
        project_identifier="ws-43",
        project_name="Workshop 43",
    )
    server_db.set_task_unlocked("2C", True)

    ada_auth = {"Authorization": f"Bearer {ada_login['session_token']}"}
    grace_auth = {"Authorization": f"Bearer {grace_login['session_token']}"}

    # Authenticate instructor
    assert (
        srv_tc.post(
            "/api/v1/instructor/login",
            data=None,
            json={"username": "instructor", "password": "pw"},
        ).status_code
        == 200
    )

    # 1. Client requests project reset -> idempotent & emits SSE
    async with bus.subscribe() as queue:
        req1 = srv_tc.post(
            "/api/v1/client/project-reset",
            json={"reason": "Arbeitspaket versehentlich gelöscht"},
            headers=ada_auth,
        )
        assert req1.status_code == 200
        req1_data = req1.json()
        assert req1_data["status"] == "requested"
        assert req1_data["project_id"] == 42
        event = await queue.get()
        assert event.event == "project_reset_requested"
        assert event.project_id == 42

    # Second request while open returns the same request idempotently
    req2 = srv_tc.post(
        "/api/v1/client/project-reset",
        json={"reason": "Nochmal"},
        headers=ada_auth,
    )
    assert req2.status_code == 200
    assert req2.json()["id"] == req1_data["id"]

    # 2. Instructor executes reset -> resets ONLY project 42 with stage_1 and broadcasts SSE
    async with bus.subscribe() as queue:
        exec_resp = srv_tc.post(f"/api/v1/instructor/reset-requests/{req1_data['id']}/execute")
        assert exec_resp.status_code == 200
        assert exec_resp.json()["status"] == "completed"
        ev1 = await queue.get()
        ev2 = await queue.get()
        assert ev1.event == "project_reset_updated"
        assert ev1.reset_status == "resetting"
        assert ev2.event == "project_reset_completed"
        assert ev2.reset_status == "completed"
        assert ev2.project_id == 42
    assert prov.seed_calls == [(42, "stage_1"), (42, "stage_2")]

    # 3. Grace requests reset -> Instructor rejects it
    grace_req = srv_tc.post(
        "/api/v1/client/project-reset",
        json={"reason": "Nur zum Test"},
        headers=grace_auth,
    ).json()
    rej_resp = srv_tc.post(f"/api/v1/instructor/reset-requests/{grace_req['id']}/reject")
    assert rej_resp.status_code == 200
    assert rej_resp.json()["status"] == "rejected"
    assert prov.seed_calls == [(42, "stage_1"), (42, "stage_2")]  # untouched

    # 4. Client web dashboard & stale 2C checkpoint invalidation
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
    client_tc = TestClient(client_app)
    assert (
        client_tc.post(
            "/login",
            data={"display_name": "Tim"},
            follow_redirects=True,
        ).status_code
        == 200
    )
    tim = server_db.get_participant_by_display_name("Tim")
    assert tim is not None
    server_db.update_participant(
        tim.id, project_id=44, project_identifier="ws-44", project_name="Workshop 44"
    )
    dash = client_tc.get("/dashboard")
    assert dash.status_code == 200
    assert "OpenProject-Projekt-Reset anfragen" in dash.text

    # Submit reset request via client UI
    req_ui = client_tc.post(
        "/project/reset-request",
        data={"reason": "Fehlbedienung"},
        follow_redirects=True,
    )
    assert req_ui.status_code == 200
    assert "Reset: Angefragt" in req_ui.text

    # Simulate an older pending 2C checkpoint, then instructor completes reset for Tim
    tim_req = server_db.get_latest_reset_request(tim.id)
    assert tim_req is not None
    pending_file = client_settings.data_dir / f"task_2c_pending_{tim.id}.json"
    old_ts = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    code_hash = client_app.state.workspace.read("2C")[1]
    pending_file.write_text(
        json.dumps(
            {
                "thread_id": "t-2c-1",
                "code_hash": code_hash,
                "checkpoint_id": "cp-1",
                "values": {"valid": True, "plan": {"work_packages": []}},
                "approved": False,
                "run_id": "run-2c-1",
                "created_at": old_ts,
            }
        ),
        encoding="utf-8",
    )
    assert srv_tc.post(f"/api/v1/instructor/reset-requests/{tim_req.id}/execute").status_code == 200

    # Visiting /tasks/2c or posting /tasks/2c/decision blocks stale checkpoint
    task_2c = client_tc.get("/tasks/2c")
    assert task_2c.status_code == 200
    assert "Checkpoint ist veraltet" in task_2c.text
    assert "Freigeben und übernehmen" not in task_2c.text
    decide_resp = client_tc.post("/tasks/2c/decision", data={"decision": "approve"})
    assert decide_resp.status_code == 409
    assert "Checkpoint ist veraltet" in decide_resp.text


def test_unlocking_2a_auto_seeds_stage_2_and_reset_reapplies_stage_2(tmp_path: Path) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_username="instructor",
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        openproject_api_key="server-admin-secret",
        data_dir=tmp_path,
    )
    server_db = ServerDatabase(server_settings.server_db_path)
    prov = _FakeProvisioner()
    server_app = create_server_app(
        server_settings,
        database=server_db,
        provisioner=prov,
    )
    srv_tc = TestClient(server_app)
    assert (
        srv_tc.post(
            "/api/v1/instructor/login",
            json={"username": "instructor", "password": "pw"},
        ).status_code
        == 200
    )

    p1 = srv_tc.post("/api/v1/client/login", json={"display_name": "Ada"}).json()
    p2 = srv_tc.post("/api/v1/client/login", json={"display_name": "Grace"}).json()
    server_db.update_participant(p1["participant_id"], project_id=42)
    server_db.update_participant(p2["participant_id"], project_id=43)

    # Unlocking 2A automatically triggers Stage 2 seeding for all participant projects
    toggle = srv_tc.patch("/api/v1/instructor/tasks/2A", json={"unlocked": True})
    assert toggle.status_code == 200
    assert toggle.json()["stage_2_seeding"] == {"created": 2, "skipped": 0, "failed": 0}
    assert prov.seed_calls == [(42, "stage_2"), (43, "stage_2")]

    # Request and execute reset for Ada -> re-runs stage_1 AND stage_2 because 2A is unlocked
    prov.seed_calls.clear()
    req = srv_tc.post(
        "/api/v1/client/project-reset",
        json={"reason": "Reset"},
        headers={"Authorization": f"Bearer {p1['session_token']}"},
    ).json()
    exec_resp = srv_tc.post(f"/api/v1/instructor/reset-requests/{req['id']}/execute")
    assert exec_resp.status_code == 200
    assert prov.seed_calls == [(42, "stage_1"), (42, "stage_2")]


def test_seed_project_from_csv_restores_personalized_project(tmp_path: Path) -> None:
    from openproject_chain.clients.csv_provisioning import seed_project_from_csv

    projects_csv = tmp_path / "projects.csv"
    projects_csv.write_text(
        "project_identifier,project_name,project_description,member_login,application_submitted_date\n"
        "ws-ada,Ada: KI-Agenten,Beschreibung,ada,2026-12-07\n",
        encoding="utf-8",
    )
    wps_csv = tmp_path / "work_packages.csv"
    wps_csv.write_text(
        "project_identifier,wp_ref,wp_title,wp_type,wp_status,effort_days,wp_description,depends_on,comment\n"
        "ws-ada,WP-01,Thema,Task,Closed,5,Desc,,\n"
        "ws-ada,WP-08,Diskussion,Task,New,4,Desc,WP-01,Personalisierter Kommentar\n",
        encoding="utf-8",
    )

    created_wps: list[dict[str, Any]] = []
    created_rels: list[tuple[int, int, str]] = []
    created_comments: list[tuple[int, str]] = []

    class _FakeRest:
        def list_work_packages(self, _pid: int | str) -> list[dict[str, Any]]:
            return []

        def list_statuses(self) -> list[dict[str, Any]]:
            return [
                {"name": "Closed", "_links": {"self": {"href": "/api/v3/statuses/1"}}},
                {"name": "New", "_links": {"self": {"href": "/api/v3/statuses/2"}}},
            ]

        def list_types(self, _pid: int | str) -> list[dict[str, Any]]:
            return [{"name": "Task", "_links": {"self": {"href": "/api/v3/types/1"}}}]

        def create_work_package(self, _pid: int | str, payload: dict[str, Any]) -> dict[str, Any]:
            created_wps.append(payload)
            return {"id": 100 + len(created_wps)}

        def create_relation(
            self, from_id: int, to_id: int, relation_type: str, *, project_id: int | str
        ) -> None:
            created_rels.append((from_id, to_id, relation_type))

        def create_comment(self, wp_id: int, body: str, *, project_id: int | str) -> None:
            created_comments.append((wp_id, body))

    res = seed_project_from_csv(
        _FakeRest(),  # type: ignore[arg-type]
        42,
        "ws-ada",
        projects_csv=projects_csv,
        work_packages_csv=wps_csv,
    )
    assert res is not None
    assert res.created_work_packages == 2
    assert res.created_relations == 1
    assert res.created_comments == 1
    assert created_comments == [(102, "Personalisierter Kommentar")]
