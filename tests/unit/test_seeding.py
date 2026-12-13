"""Unit tests for CLI-free scenario seeding and reset service."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import httpx
import pytest

from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.clients.seeding import (
    STAGE_1_COMMENTS,
    STAGE_1_WORK_PACKAGES,
    STAGE_2_ESCALATION_COMMENT,
    SeedResult,
    build_work_package_schedule,
    reset_project,
    seed_stage_1,
    seed_stage_2,
)


def test_canonical_stage_1_specification() -> None:
    assert len(STAGE_1_WORK_PACKAGES) == 16
    assert len(STAGE_1_COMMENTS) == 4

    closed_days = sum(wp.effort_days for wp in STAGE_1_WORK_PACKAGES if wp.status_name == "Closed")
    open_days = sum(wp.effort_days for wp in STAGE_1_WORK_PACKAGES if wp.status_name != "Closed")
    assert closed_days == 15.0
    assert open_days == 30.0

    schedule = build_work_package_schedule(date(2026, 12, 15))
    assert schedule["WP-04"][0] == date(2026, 12, 15)
    assert schedule["WP-11"] == (date(2026, 12, 7), date(2026, 12, 7))
    assert schedule["WP-12"] == (date(2026, 12, 8), date(2026, 12, 14))
    assert schedule["WP-10"] == (date(2027, 2, 8), date(2027, 2, 8))


def test_seed_stage_1_stage_2_idempotent_and_reset(
    capsys: pytest.CaptureFixture[str],
) -> None:
    state: dict[str, Any] = {
        "next_wp_id": 100,
        "next_rel_id": 200,
        "next_act_id": 300,
        "wps": {99: {"id": 99, "subject": "[OLD] Altlast"}},
        "relations": [],
        "comments": {},
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v3/statuses":
            return httpx.Response(
                200,
                json={
                    "total": 3,
                    "_embedded": {
                        "elements": [
                            {"id": 1, "name": "New"},
                            {"id": 2, "name": "In progress"},
                            {"id": 3, "name": "Closed"},
                        ]
                    },
                },
            )
        if path == "/api/v3/projects/42/types":
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "_embedded": {
                        "elements": [
                            {"id": 10, "name": "Task"},
                            {"id": 11, "name": "Milestone"},
                        ]
                    },
                },
            )
        if path == "/api/v3/projects/42/work_packages" and request.method == "GET":
            items = list(state["wps"].values())
            return httpx.Response(
                200,
                json={"total": len(items), "_embedded": {"elements": items}},
            )
        if path == "/api/v3/projects/42/work_packages" and request.method == "POST":
            body = json.loads(request.content)
            state["next_wp_id"] += 1
            wp_id = state["next_wp_id"]
            wp = {"id": wp_id, **body}
            state["wps"][wp_id] = wp
            return httpx.Response(201, json=wp)
        if path.startswith("/api/v3/work_packages/") and request.method == "DELETE":
            wp_id = int(path.rsplit("/", 1)[-1])
            state["wps"].pop(wp_id, None)
            return httpx.Response(204)
        if path.endswith("/relations") and request.method == "POST":
            state["next_rel_id"] += 1
            rel = {"id": state["next_rel_id"], **json.loads(request.content)}
            state["relations"].append(rel)
            return httpx.Response(201, json=rel)
        if path.endswith("/activities") and request.method == "GET":
            wp_id = int(path.split("/")[4])
            items = state["comments"].get(wp_id, [])
            return httpx.Response(
                200,
                json={"total": len(items), "_embedded": {"elements": items}},
            )
        if path.endswith("/activities") and request.method == "POST":
            wp_id = int(path.split("/")[4])
            state["next_act_id"] += 1
            act = {"id": state["next_act_id"], **json.loads(request.content)}
            state["comments"].setdefault(wp_id, []).append(act)
            return httpx.Response(201, json=act)
        return httpx.Response(404)

    with OpenProjectRESTClient(
        "https://op.example.com",
        "tok",
        transport=httpx.MockTransport(_handler),
    ) as client:
        res1 = seed_stage_1(client, 42)
        assert isinstance(res1, SeedResult)
        assert res1.action == "stage_1"
        assert res1.deleted_work_packages == 1
        assert res1.created_work_packages == 16
        assert res1.created_relations == 15
        assert res1.created_comments == 4
        assert res1.deadline_date == date(2027, 2, 8)
        assert len(res1.work_package_ids) == 16
        assert state["wps"][res1.work_package_ids["WP-10"]]["scheduleManually"] is True

        res2_first = seed_stage_2(client, 42)
        assert res2_first.action == "stage_2"
        assert res2_first.created_comments == 1
        assert res2_first.skipped_comments == 0

        res2_second = seed_stage_2(client, 42)
        assert res2_second.created_comments == 0
        assert res2_second.skipped_comments == 1

        wp06_id = res1.work_package_ids["WP-06"]
        assert any(
            item["comment"]["raw"] == STAGE_2_ESCALATION_COMMENT.body
            for item in state["comments"][wp06_id]
        )

        reset_res = reset_project(client, 42)
        assert reset_res.action == "reset"
        assert reset_res.deleted_work_packages == 16
        assert state["wps"] == {}

    # seeding.py must remain completely free of CLI/stdout output
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
