"""Server-owned hints, solutions and learning progress remain authenticated."""

from __future__ import annotations

from pathlib import Path

from tests.unit.test_server_api import _make_test_client


def test_task_help_is_sequential_idempotent_and_server_owned(tmp_path: Path) -> None:
    client, db, _ = _make_test_client(tmp_path)
    login = client.post("/api/v1/client/login", json={"display_name": "Ada"}).json()
    auth = {"Authorization": f"Bearer {login['session_token']}"}
    help_url = "/api/v1/client/tasks/1B/help"
    assert client.get(help_url).status_code == 401
    assert client.get(help_url, headers=auth).status_code == 403
    db.set_task_unlocked("1B", True)
    assert client.get(help_url, headers=auth).json() == {
        "hints": [],
        "solution": None,
        "solution_unlocked_at": None,
    }
    assert client.post("/api/v1/client/tasks/1B/hints/2", headers=auth).status_code == 409
    first = client.post("/api/v1/client/tasks/1B/hints/1", headers=auth)
    assert first.status_code == 200
    assert len(first.json()["hints"]) == 1
    assert client.post("/api/v1/client/tasks/1B/hints/1", headers=auth).status_code == 200
    solution = client.post("/api/v1/client/tasks/1B/solution", headers=auth)
    assert solution.status_code == 200
    assert "with_structured_output" in solution.json()["solution"]
    assert client.post("/api/v1/client/tasks/1B/solution", headers=auth).status_code == 200
    assert len(db.get_task_help(login["participant_id"], "1B")["hints"]) == 1
    progress = db.list_learning_progress()[login["participant_id"]]["1B"]
    assert len(progress["hints"]) == 1
    assert progress["solution_unlocked_at"] is not None
    assert client.get("/api/v1/client/tasks/1A/help", headers=auth).status_code == 404

    report = {"task_id": "1B", "run_id": "run-12345678", "status": "completed"}
    assert client.post("/api/v1/client/runs", json=report, headers=auth).status_code == 200
    assert client.post("/api/v1/client/runs", json=report, headers=auth).status_code == 200
    progress = db.list_learning_progress()[login["participant_id"]]["1B"]
    assert progress["run_count"] == 1
    assert progress["successful_run_count"] == 1


def test_hitl_wait_and_completion_count_as_one_run(tmp_path: Path) -> None:
    client, db, _ = _make_test_client(tmp_path)
    login = client.post("/api/v1/client/login", json={"display_name": "Ada"}).json()
    auth = {"Authorization": f"Bearer {login['session_token']}"}
    db.set_task_unlocked("2C", True)
    base = {"task_id": "2C", "run_id": "hitl-12345678"}
    for status in ("running", "waiting_hitl", "completed", "completed"):
        response = client.post("/api/v1/client/runs", json={**base, "status": status}, headers=auth)
        assert response.status_code == 200
    progress = db.list_learning_progress()[login["participant_id"]]["2C"]
    assert progress["run_count"] == 1
    assert progress["successful_run_count"] == 1
    assert progress["completed_at"] is not None
