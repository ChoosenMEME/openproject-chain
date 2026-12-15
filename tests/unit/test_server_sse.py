"""Unit tests for the workshop server SSE broadcaster and task unlock push events."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from openproject_chain.config import ServerSettings
from openproject_chain.schemas.api import SSEEventPayload
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.security import hash_password
from openproject_chain.server.sse import SSEBroadcaster
from tests.unit.test_server_api import _FakeProvisioner


async def test_sse_broadcaster_pub_sub_and_overflow() -> None:
    bus = SSEBroadcaster(max_queue_size=2)

    async with bus.subscribe() as q1:
        assert bus.subscriber_count == 1
        ev1 = SSEEventPayload(
            event="task_unlocked",
            task_id="1A",
            unlocked_tasks=["1A"],
            timestamp=datetime.now(UTC),
        )
        ev2 = SSEEventPayload(
            event="task_unlocked",
            task_id="1B",
            unlocked_tasks=["1A", "1B"],
            timestamp=datetime.now(UTC),
        )
        ev3 = SSEEventPayload(
            event="announcement",
            message="Pause vorbei",
            unlocked_tasks=["1A", "1B"],
            timestamp=datetime.now(UTC),
        )

        assert await bus.broadcast(ev1) == 1
        assert await bus.broadcast(ev2) == 1
        # Overflowing queue drops oldest (ev1) and keeps ev2 + ev3
        assert await bus.broadcast(ev3) == 1

        received_1 = q1.get_nowait()
        received_2 = q1.get_nowait()
        assert received_1.task_id == "1B"
        assert received_2.message == "Pause vorbei"

    assert bus.subscriber_count == 0


async def test_instructor_task_toggle_broadcasts_sse_event(tmp_path: Path) -> None:
    settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_username="instructor",
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sse-secret",
        data_dir=tmp_path,
    )
    bus = SSEBroadcaster()
    app = create_server_app(
        settings,
        database=ServerDatabase(settings.server_db_path),
        provisioner=_FakeProvisioner(),
        broadcaster=bus,
    )
    client = TestClient(app)

    # Unauthenticated SSE stream is rejected
    assert client.get("/api/v1/client/events").status_code == 401

    login = client.post(
        "/api/v1/instructor/login",
        json={"username": "instructor", "password": "pw"},
    )
    assert login.status_code == 200

    async with bus.subscribe() as queue:
        res_unlock = client.patch("/api/v1/instructor/tasks/2A", json={"unlocked": True})
        assert res_unlock.status_code == 200
        assert res_unlock.json()["notified_clients"] == 1

        ev_unlock = queue.get_nowait()
        assert ev_unlock.event == "task_unlocked"
        assert ev_unlock.task_id == "2A"
        assert ev_unlock.unlocked_tasks == ["2A"]

        res_lock = client.patch("/api/v1/instructor/tasks/2A", json={"unlocked": False})
        assert res_lock.status_code == 200
        ev_lock = queue.get_nowait()
        assert ev_lock.event == "task_locked"
        assert ev_lock.unlocked_tasks == []


async def test_client_sse_filters_instructor_and_other_participant_events(tmp_path: Path) -> None:
    import asyncio
    import json

    settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_username="instructor",
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sse-secret",
        data_dir=tmp_path,
    )
    bus = SSEBroadcaster()
    app = create_server_app(
        settings,
        database=ServerDatabase(settings.server_db_path),
        provisioner=_FakeProvisioner(),
        broadcaster=bus,
    )
    client = TestClient(app)
    p1 = client.post("/api/v1/client/login", json={"display_name": "Alice"}).json()
    p2 = client.post("/api/v1/client/login", json={"display_name": "Bob"}).json()

    route = next(r for r in app.routes if getattr(r, "path", None) == "/api/v1/client/events")
    assert isinstance(route, APIRoute)
    endpoint = route.endpoint

    class _FakeRequest:
        def __init__(self) -> None:
            self.calls = 0

        async def is_disconnected(self) -> bool:
            self.calls += 1
            return self.calls > 6

    db = app.state.database
    p1_record = db.get_participant_by_id(p1["participant_id"])
    assert p1_record is not None
    req = _FakeRequest()
    sse_response = await endpoint(req, p1_record)

    received: list[dict[str, str]] = []

    async def _consume() -> None:
        async for chunk in sse_response.body_iterator:
            if isinstance(chunk, dict) and chunk.get("event"):
                received.append(chunk)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0.02)
    await bus.broadcast(
        SSEEventPayload(
            event="progress_updated",
            task_id="1A",
            unlocked_tasks=[],
            timestamp=datetime.now(UTC),
        )
    )
    await bus.broadcast(
        SSEEventPayload(
            event="project_reset_requested",
            participant_id=p2["participant_id"],
            project_id=99,
            unlocked_tasks=[],
            message="Bob hat Reset angefragt",
            timestamp=datetime.now(UTC),
        )
    )
    await bus.broadcast(
        SSEEventPayload(
            event="project_reset_completed",
            participant_id=p2["participant_id"],
            project_id=99,
            unlocked_tasks=[],
            timestamp=datetime.now(UTC),
        )
    )
    await bus.broadcast(
        SSEEventPayload(
            event="project_reset_completed",
            participant_id=p1["participant_id"],
            project_id=42,
            unlocked_tasks=[],
            timestamp=datetime.now(UTC),
        )
    )
    await asyncio.sleep(0.05)
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await consumer

    assert len(received) == 1
    assert received[0]["event"] == "project_reset_completed"
    assert json.loads(received[0]["data"])["participant_id"] == p1["participant_id"]
