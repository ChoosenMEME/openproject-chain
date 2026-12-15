"""Server-owned hints (1-4) and learning progress remain authenticated."""

from __future__ import annotations

from pathlib import Path

from tests.unit.test_server_api import _make_test_client


def test_task_help_is_sequential_idempotent_and_server_owned(tmp_path: Path) -> None:
    client, db, _ = _make_test_client(tmp_path)
    login = client.post("/api/v1/client/login", json={"display_name": "Ada"}).json()
    auth = {"Authorization": f"Bearer {login['session_token']}"}

    for tid in ("1A", "1B", "2A", "2B", "2C"):
        help_url = f"/api/v1/client/tasks/{tid}/help"
        assert client.get(help_url).status_code == 401
        assert client.get(help_url, headers=auth).status_code == 403
        db.set_task_unlocked(tid, True)
        assert client.get(help_url, headers=auth).json() == {
            "hints": [],
            "solution": None,
            "solution_unlocked_at": None,
            "total_hints": 4,
            "unlocked_count": 0,
        }

    # Sequential enforcement: cannot skip to hint 2, hint 4, or /solution
    assert client.post("/api/v1/client/tasks/1A/hints/2", headers=auth).status_code == 409
    assert client.post("/api/v1/client/tasks/1A/hints/4", headers=auth).status_code == 409
    assert client.post("/api/v1/client/tasks/1A/solution", headers=auth).status_code == 409

    # Unlock hints 1, 2, 3, then 4 (Musterlösung) for 1A and 1B
    for tid, expected_snippet in (("1A", "create_agent"), ("1B", "with_structured_output")):
        assert client.post(f"/api/v1/client/tasks/{tid}/hints/1", headers=auth).status_code == 200
        assert client.post(f"/api/v1/client/tasks/{tid}/hints/1", headers=auth).status_code == 200
        assert client.post(f"/api/v1/client/tasks/{tid}/hints/2", headers=auth).status_code == 200
        assert client.post(f"/api/v1/client/tasks/{tid}/hints/3", headers=auth).status_code == 200
        sol = client.post(f"/api/v1/client/tasks/{tid}/hints/4", headers=auth)
        assert sol.status_code == 200
        payload = sol.json()
        assert len(payload["hints"]) == 3
        assert payload["unlocked_count"] == 4
        assert expected_snippet in payload["solution"]

    progress = db.list_learning_progress()[login["participant_id"]]["1B"]
    assert len(progress["hints"]) == 3
    assert progress["solution_unlocked_at"] is not None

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
