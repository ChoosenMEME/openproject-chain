"""Unit tests for the live poll module: schemas, repository, API, SSE events, anonymisation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from openproject_chain.config import ServerSettings
from openproject_chain.schemas.polls import InvalidAnswerError, PollCreate, validate_answer
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.poll_service import PollService
from openproject_chain.server.polls import (
    PollImportError,
    PollNotOpenError,
    PollRepository,
    parse_import_payload,
)
from openproject_chain.server.security import hash_password
from tests.unit.test_server_api import _FakeProvisioner

SINGLE: dict[str, Any] = {
    "title": "Tools",
    "question": "Lieblingstool?",
    "poll_type": "single_choice",
    "options": ["A", "B", "C"],
}
MULTI: dict[str, Any] = {**SINGLE, "poll_type": "multiple_choice"}
SCALE: dict[str, Any] = {
    "title": "Skala",
    "question": "Wie sicher?",
    "poll_type": "scale",
    "scale": {"min": 1, "max": 5},
}
TEXT: dict[str, Any] = {
    "title": "Text",
    "question": "Erwartungen?",
    "poll_type": "open_text",
    "max_length": 20,
}


class Env:
    """Server app plus helpers (instructor cookie client, participant tokens)."""

    def __init__(self, tmp_path: Path) -> None:
        settings = ServerSettings(
            _env_file=None,  # type: ignore[call-arg]
            instructor_username="instructor",
            instructor_password_hash=hash_password("pw", iterations=1_000),
            session_secret_key="poll-secret",
            data_dir=tmp_path,
        )
        self.db = ServerDatabase(settings.server_db_path)
        self.app = create_server_app(settings, database=self.db, provisioner=_FakeProvisioner())
        self.service: PollService = self.app.state.poll_service
        self.instructor = TestClient(self.app)
        assert (
            self.instructor.post(
                "/api/v1/instructor/login", json={"username": "instructor", "password": "pw"}
            ).status_code
            == 200
        )
        self.anon = TestClient(self.app)

    def participant(self, name: str) -> dict[str, str]:
        """Create + log in a participant and return Bearer headers."""
        self.db.create_participant(display_name=name, project_id=len(name), project_name=name)
        res = self.anon.post("/api/v1/client/login", json={"display_name": name})
        assert res.status_code == 200
        return {"Authorization": f"Bearer {res.json()['session_token']}"}

    def create(self, payload: dict[str, Any], **extra: Any) -> int:
        res = self.instructor.post("/api/v1/instructor/polls", json={**payload, **extra})
        assert res.status_code == 201, res.text
        return int(res.json()["id"])

    def open(self, poll_id: int) -> None:
        assert self.instructor.post(f"/api/v1/instructor/polls/{poll_id}/open").status_code == 200

    def answer(self, headers: dict[str, str], poll_id: int, answer: Any) -> Any:
        return self.anon.put(
            f"/api/v1/client/polls/{poll_id}/answer", json={"answer": answer}, headers=headers
        )


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


# ---- schema validation -----------------------------------------------------------------


def test_schema_rejects_invalid_definitions() -> None:
    with pytest.raises(ValidationError):
        PollCreate.model_validate({**SINGLE, "options": ["nur eine"]})
    with pytest.raises(ValidationError):
        PollCreate.model_validate({**SINGLE, "options": ["A", "a"]})
    with pytest.raises(ValidationError):
        PollCreate.model_validate({**SCALE, "scale": {"min": 5, "max": 1}})
    with pytest.raises(ValidationError):
        PollCreate.model_validate({**SCALE, "scale": {"min": 0, "max": 50}})
    with pytest.raises(ValidationError):
        PollCreate.model_validate({**SINGLE, "poll_type": "ranking"})
    with pytest.raises(ValidationError):
        PollCreate.model_validate({**SINGLE, "title": "   "})


def test_validate_answer_rules() -> None:
    kw: dict[str, Any] = {"options": ["A", "B"], "scale": None, "max_length": 5}
    assert validate_answer("single_choice", 1, **kw) == 1
    assert validate_answer("multiple_choice", [1, 0], **kw) == [0, 1]
    assert validate_answer("open_text", "  hi ", **kw) == "hi"
    for poll_type, raw in [
        ("single_choice", 2),
        ("single_choice", True),
        ("single_choice", "0"),
        ("multiple_choice", []),
        ("multiple_choice", [0, 0]),
        ("multiple_choice", [5]),
        ("open_text", "   "),
        ("open_text", "zu langer text"),
        ("open_text", 5),
    ]:
        with pytest.raises(InvalidAnswerError):
            validate_answer(poll_type, raw, **kw)  # type: ignore[arg-type]


# ---- instructor CRUD -------------------------------------------------------------------


def test_instructor_crud_and_auth(env: Env) -> None:
    assert env.anon.get("/api/v1/instructor/polls").status_code == 401
    assert env.anon.post("/api/v1/instructor/polls", json=SINGLE).status_code == 401

    poll_id = env.create(SINGLE)
    got = env.instructor.get(f"/api/v1/instructor/polls/{poll_id}").json()
    assert got["status"] == "draft"
    assert got["options"] == ["A", "B", "C"]
    assert got["sort_order"] == 1

    second = env.create(TEXT)
    assert env.instructor.get(f"/api/v1/instructor/polls/{second}").json()["sort_order"] == 2
    assert [p["id"] for p in env.instructor.get("/api/v1/instructor/polls").json()] == [
        poll_id,
        second,
    ]

    patched = env.instructor.patch(
        f"/api/v1/instructor/polls/{poll_id}", json={"title": "Neu", "anonymous": True}
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Neu"
    assert patched.json()["anonymous"] is True

    bad = env.instructor.patch(f"/api/v1/instructor/polls/{poll_id}", json={"options": ["x"]})
    assert bad.status_code == 422

    assert env.instructor.delete(f"/api/v1/instructor/polls/{poll_id}").status_code == 200
    assert env.instructor.get(f"/api/v1/instructor/polls/{poll_id}").status_code == 404
    assert env.instructor.delete(f"/api/v1/instructor/polls/{poll_id}").status_code == 404
    assert env.instructor.post("/api/v1/instructor/polls", json={"title": "x"}).status_code == 422


def test_structure_locked_once_answers_exist(env: Env) -> None:
    poll_id = env.create(SINGLE)
    env.open(poll_id)
    headers = env.participant("Ada")
    assert env.answer(headers, poll_id, 0).status_code == 200
    locked = env.instructor.patch(
        f"/api/v1/instructor/polls/{poll_id}", json={"options": ["X", "Y"]}
    )
    assert locked.status_code == 409
    ok = env.instructor.patch(f"/api/v1/instructor/polls/{poll_id}", json={"title": "Okay"})
    assert ok.status_code == 200


# ---- voting rules ----------------------------------------------------------------------


def test_client_requires_token_and_hides_drafts(env: Env) -> None:
    poll_id = env.create(SINGLE)
    assert env.anon.get("/api/v1/client/polls").status_code == 401
    headers = env.participant("Ada")
    assert env.anon.get("/api/v1/client/polls", headers=headers).json() == []
    assert env.answer(headers, poll_id, 0).status_code == 404  # draft is invisible
    env.open(poll_id)
    listed = env.anon.get("/api/v1/client/polls", headers=headers).json()
    assert [p["id"] for p in listed] == [poll_id]
    assert listed[0]["answered"] is False
    assert listed[0]["my_answer"] is None
    assert listed[0]["results"] is None


def test_answer_upsert_prevents_duplicates(env: Env) -> None:
    poll_id = env.create(SINGLE)
    env.open(poll_id)
    headers = env.participant("Ada")
    assert env.answer(headers, poll_id, 0).status_code == 200
    assert env.answer(headers, poll_id, 2).status_code == 200  # update, not duplicate

    results = env.instructor.get(f"/api/v1/instructor/polls/{poll_id}/results").json()
    assert results["answered_count"] == 1
    assert [o["count"] for o in results["options"]] == [0, 0, 1]
    with env.db.open_connection() as conn:
        rows = conn.execute("SELECT COUNT(*) FROM poll_responses").fetchone()[0]
    assert rows == 1
    mine = env.anon.get("/api/v1/client/polls", headers=headers).json()[0]
    assert mine["my_answer"] == 2
    assert mine["answered"] is True


def test_invalid_answers_rejected_for_all_types(env: Env) -> None:
    headers = env.participant("Ada")
    ids = {
        name: env.create(p) for name, p in [("s", SINGLE), ("m", MULTI), ("c", SCALE), ("t", TEXT)]
    }
    for poll_id in ids.values():
        env.open(poll_id)
    assert env.answer(headers, ids["s"], 7).status_code == 422
    assert env.answer(headers, ids["s"], [0]).status_code == 422
    assert env.answer(headers, ids["m"], [0, 9]).status_code == 422
    assert env.answer(headers, ids["m"], 1).status_code == 422
    assert env.answer(headers, ids["c"], 6).status_code == 422
    assert env.answer(headers, ids["c"], 0).status_code == 422
    assert env.answer(headers, ids["t"], "x" * 21).status_code == 422
    assert env.answer(headers, ids["t"], "").status_code == 422
    assert env.answer(headers, 9999, 0).status_code == 404
    # valid ones
    assert env.answer(headers, ids["m"], [0, 2]).status_code == 200
    assert env.answer(headers, ids["c"], 3).status_code == 200
    assert env.answer(headers, ids["t"], "Gut").status_code == 200


def test_closed_and_reset_polls_block_answers(env: Env) -> None:
    poll_id = env.create(SINGLE)
    env.open(poll_id)
    headers = env.participant("Ada")
    assert env.answer(headers, poll_id, 1).status_code == 200

    assert env.instructor.post(f"/api/v1/instructor/polls/{poll_id}/close").status_code == 200
    blocked = env.answer(headers, poll_id, 0)
    assert blocked.status_code == 409
    # closed poll without released results is hidden for clients
    assert env.anon.get("/api/v1/client/polls", headers=headers).json() == []

    # reopening works, reset deletes answers and returns to draft
    env.open(poll_id)
    reset = env.instructor.post(f"/api/v1/instructor/polls/{poll_id}/reset").json()
    assert reset["status"] == "draft"
    assert reset["answered_count"] == 0
    assert env.answer(headers, poll_id, 0).status_code == 404

    with pytest.raises(PollNotOpenError):
        PollRepository(env.db).submit_answer(poll_id, 1, 0)


def test_results_release_for_clients(env: Env) -> None:
    poll_id = env.create(SINGLE)
    env.open(poll_id)
    headers = env.participant("Ada")
    env.answer(headers, poll_id, 1)
    denied = env.anon.get(f"/api/v1/client/polls/{poll_id}/results", headers=headers)
    assert denied.status_code == 403

    env.instructor.patch(
        f"/api/v1/instructor/polls/{poll_id}", json={"show_results_to_clients": True}
    )
    shown = env.anon.get(f"/api/v1/client/polls/{poll_id}/results", headers=headers)
    assert shown.status_code == 200
    assert shown.json()["options"][1]["count"] == 1

    env.instructor.post(f"/api/v1/instructor/polls/{poll_id}/close")
    after_close = env.anon.get("/api/v1/client/polls", headers=headers).json()
    assert after_close[0]["status"] == "closed"
    assert after_close[0]["results"]["answered_count"] == 1
    assert env.anon.get("/api/v1/client/polls/999/results", headers=headers).status_code == 404


# ---- aggregation -----------------------------------------------------------------------


def test_aggregation_choice_scale_and_text(env: Env) -> None:
    users = [env.participant(n) for n in ("Ada", "Bob", "Cy", "Di")]
    single, multi, scale, text = (env.create(p) for p in (SINGLE, MULTI, SCALE, TEXT))
    for poll_id in (single, multi, scale, text):
        env.open(poll_id)

    for headers, choice in zip(users, [0, 0, 1, 0], strict=True):
        env.answer(headers, single, choice)
    env.answer(users[0], multi, [0, 1])
    env.answer(users[1], multi, [1])
    for headers, value in zip(users, [5, 4, 4, 3], strict=True):
        env.answer(headers, scale, value)
    env.answer(users[0], text, "Lernen")

    r_single = env.instructor.get(f"/api/v1/instructor/polls/{single}/results").json()
    assert [(o["count"], o["percent"]) for o in r_single["options"]] == [
        (3, 75.0),
        (1, 25.0),
        (0, 0.0),
    ]
    assert r_single["answered_count"] == 4
    assert r_single["participant_count"] == 4

    r_multi = env.instructor.get(f"/api/v1/instructor/polls/{multi}/results").json()
    assert [o["count"] for o in r_multi["options"]] == [1, 2, 0]
    assert [o["percent"] for o in r_multi["options"]] == [50.0, 100.0, 0.0]

    r_scale = env.instructor.get(f"/api/v1/instructor/polls/{scale}/results").json()
    assert r_scale["average"] == 4.0
    assert [o["count"] for o in r_scale["options"]] == [0, 0, 1, 2, 1]

    r_empty = env.instructor.get(f"/api/v1/instructor/polls/{text}/results").json()
    assert r_empty["texts"] == [{"text": "Lernen", "author": "Ada"}]


def test_aggregate_without_answers_has_zero_percent_and_no_average(env: Env) -> None:
    poll_id = env.create(SCALE)
    results = env.instructor.get(f"/api/v1/instructor/polls/{poll_id}/results").json()
    assert results["average"] is None
    assert all(o["percent"] == 0.0 for o in results["options"])


# ---- anonymisation ---------------------------------------------------------------------


def test_anonymous_polls_never_expose_names(env: Env) -> None:
    poll_id = env.create(TEXT, anonymous=True, show_results_to_clients=True)
    env.open(poll_id)
    headers = env.participant("Ada Lovelace")
    env.answer(headers, poll_id, "Hallo")

    results = env.instructor.get(f"/api/v1/instructor/polls/{poll_id}/results").json()
    assert results["texts"] == [{"text": "Hallo", "author": None}]
    client_view = env.anon.get("/api/v1/client/polls", headers=headers)
    assert "Ada Lovelace" not in client_view.text

    export_json = env.instructor.get(f"/api/v1/instructor/polls/{poll_id}/export?format=json")
    assert "Ada Lovelace" not in export_json.text
    export_csv = env.instructor.get(f"/api/v1/instructor/polls/{poll_id}/export?format=csv")
    assert "Ada Lovelace" not in export_csv.text

    named = env.create(TEXT, anonymous=False)
    env.open(named)
    env.answer(headers, named, "Mit Namen")
    named_results = env.instructor.get(f"/api/v1/instructor/polls/{named}/results").json()
    assert named_results["texts"][0]["author"] == "Ada Lovelace"


# ---- export / import -------------------------------------------------------------------


def test_export_json_and_csv_with_formula_protection(env: Env) -> None:
    poll_id = env.create(TEXT, max_length=50)
    env.open(poll_id)
    headers = env.participant("Ada")
    env.answer(headers, poll_id, "=SUM(1+1)")

    exported = env.instructor.get(f"/api/v1/instructor/polls/{poll_id}/export")
    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    data = exported.json()
    assert data["poll"]["id"] == poll_id
    assert data["responses"] == [{"participant": "Ada", "answer": "=SUM(1+1)"}]

    csv_res = env.instructor.get(f"/api/v1/instructor/polls/{poll_id}/export?format=csv")
    assert csv_res.headers["content-type"].startswith("text/csv")
    lines = csv_res.text.strip().splitlines()
    assert lines[0] == "poll_id,title,question,poll_type,participant,answer"
    assert "'=SUM(1+1)" in lines[1]
    assert env.instructor.get("/api/v1/instructor/polls/99/export").status_code == 404
    assert env.anon.get(f"/api/v1/instructor/polls/{poll_id}/export").status_code == 401


def test_import_endpoint_and_example_file(env: Env) -> None:
    example = Path(__file__).resolve().parents[2] / "scripts" / "examples" / "polls.example.json"
    body = json.loads(example.read_text(encoding="utf-8"))
    res = env.instructor.post("/api/v1/instructor/polls/import", json=body)
    assert res.status_code == 201
    created = res.json()
    assert {p["poll_type"] for p in created} == {
        "single_choice",
        "multiple_choice",
        "scale",
        "open_text",
    }
    assert all(p["status"] == "draft" for p in created)
    assert [p["sort_order"] for p in created] == [1, 2, 3, 4]
    invalid = env.instructor.post(
        "/api/v1/instructor/polls/import", json={"polls": [{**SINGLE, "options": []}]}
    )
    assert invalid.status_code == 422


def test_parse_import_payload_errors() -> None:
    assert len(parse_import_payload(json.dumps([SINGLE]))) == 1
    assert len(parse_import_payload(json.dumps({"polls": [SINGLE, TEXT]}).encode("utf-8"))) == 2
    for bad in ("not json", "[]", '{"polls": 3}', json.dumps([{**SINGLE, "options": ["x"]}])):
        with pytest.raises(PollImportError):
            parse_import_payload(bad)
    with pytest.raises(PollImportError, match="Frage 2"):
        parse_import_payload(json.dumps([SINGLE, {"title": "x"}]))


# ---- SSE events ------------------------------------------------------------------------


async def test_poll_events_reach_client_and_instructor_streams(env: Env) -> None:
    headers = env.participant("Ada")
    poll_id = env.create(SINGLE, show_results_to_clients=False)

    async with (
        env.service.client_bus.subscribe() as client_q,
        env.service.instructor_bus.subscribe() as instr_q,
    ):
        env.open(poll_id)
        opened = client_q.get_nowait()
        assert (opened.event, opened.poll_id) == ("poll_opened", poll_id)
        assert opened.message == "Neue Umfrage: Tools"
        assert instr_q.get_nowait().event == "poll_opened"

        # results not released -> instructor only
        env.answer(headers, poll_id, 1)
        updated = instr_q.get_nowait()
        assert updated.event == "poll_results_updated"
        assert (updated.answered_count, updated.participant_count) == (1, 1)
        assert client_q.empty()

        # releasing results notifies both sides
        env.instructor.patch(
            f"/api/v1/instructor/polls/{poll_id}", json={"show_results_to_clients": True}
        )
        assert client_q.get_nowait().event == "poll_results_updated"
        assert instr_q.get_nowait().event == "poll_results_updated"

        env.answer(headers, poll_id, 0)
        assert client_q.get_nowait().event == "poll_results_updated"
        instr_q.get_nowait()

        env.instructor.post(f"/api/v1/instructor/polls/{poll_id}/close")
        assert client_q.get_nowait().event == "poll_closed"
        assert instr_q.get_nowait().event == "poll_closed"

        env.instructor.post(f"/api/v1/instructor/polls/{poll_id}/reset")
        assert client_q.get_nowait().event == "poll_closed"
        env.instructor.delete(f"/api/v1/instructor/polls/{poll_id}")
        assert client_q.get_nowait().event == "poll_closed"


def test_instructor_event_stream_requires_auth(env: Env) -> None:
    assert env.anon.get("/api/v1/instructor/polls/events").status_code == 401
    assert env.anon.get("/api/v1/client/events").status_code == 401
