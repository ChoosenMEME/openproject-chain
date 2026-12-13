"""Unit tests for OpenProjectRESTClient (auth, retries, pagination, tenant scope)."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from openproject_chain.clients.openproject_rest import OpenProjectRESTClient


def test_rest_auth_headers_bearer_default_and_basic_fallback() -> None:
    seen_auth: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers["Authorization"])
        return httpx.Response(200, json={"id": 1, "login": "admin"})

    with OpenProjectRESTClient(
        "https://op.example.com",
        "secret-token",
        transport=httpx.MockTransport(_handler),
    ) as client:
        user = client.get_current_user()
        assert user["login"] == "admin"

    with OpenProjectRESTClient(
        "https://op.example.com",
        "secret-token",
        auth_scheme="basic",
        transport=httpx.MockTransport(_handler),
    ) as basic_client:
        basic_client.get_root()

    expected_basic = base64.b64encode(b"apikey:secret-token").decode("ascii")
    assert seen_auth == [
        "Bearer secret-token",
        f"Basic {expected_basic}",
    ]


def test_rest_get_retries_and_no_write_retries() -> None:
    calls = {"get": 0, "post": 0}
    sleeps: list[float] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            calls["get"] += 1
            if calls["get"] < 3:
                return httpx.Response(503, json={"message": "busy"})
            return httpx.Response(200, json={"_type": "Root"})
        calls["post"] += 1
        return httpx.Response(503, json={"message": "fail write"})

    with OpenProjectRESTClient(
        "https://op.example.com",
        "tok",
        max_get_retries=3,
        retry_base_delay=0.1,
        transport=httpx.MockTransport(_handler),
        sleep_fn=sleeps.append,
    ) as client:
        root = client.get_root()
        assert root["_type"] == "Root"
        assert calls["get"] == 3
        assert sleeps == [0.1, 0.2]

        with pytest.raises(httpx.HTTPStatusError):
            client.create_project("Demo", "demo")
        assert calls["post"] == 1


def test_rest_pagination_and_tenant_scope() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v3/projects/42/work_packages":
            assert request.url.params["filters"] == "[]"
            offset = int(request.url.params["offset"])
            if offset == 1:
                return httpx.Response(
                    200,
                    json={
                        "total": 2,
                        "_embedded": {"elements": [{"id": 1, "subject": "WP-01"}]},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "_embedded": {"elements": [{"id": 2, "subject": "WP-02"}]},
                },
            )
        if request.url.path == "/api/v3/work_packages/1/activities":
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "_embedded": {
                        "elements": [
                            {"id": 10, "comment": {"raw": ""}},
                            {"id": 11, "comment": {"raw": "Bitte pruefen"}},
                        ]
                    },
                },
            )
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"ok": True, "body": json.loads(request.content or b"{}")})

    with OpenProjectRESTClient(
        "https://op.example.com",
        "tok",
        assigned_project_id=42,
        transport=httpx.MockTransport(_handler),
    ) as client:
        wps = client.list_work_packages(42, page_size=1)
        assert [wp["id"] for wp in wps] == [1, 2]

        comments = client.list_comments(1)
        assert len(comments) == 1
        assert comments[0]["id"] == 11

        client.delete_work_package(1, project_id=42)

        with pytest.raises(PermissionError):
            client.create_work_package(99, {"subject": "Forbidden"})
        with pytest.raises(PermissionError):
            client.create_project("New", "new")
        with pytest.raises(PermissionError):
            client.delete_work_package(1)
