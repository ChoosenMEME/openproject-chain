"""Unit tests for OpenProjectMCPClient (auth, pagination, retries, tenant scope)."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest

from openproject_chain.clients.openproject_mcp import (
    OpenProjectMCPClient,
    build_openproject_auth_headers,
)


@dataclass
class _FakeTool:
    name: str
    description: str
    inputSchema: dict[str, Any]


@dataclass
class _FakeListToolsResult:
    tools: list[_FakeTool]


@dataclass
class _FakeTextContent:
    text: str


@dataclass
class _FakeCallToolResult:
    content: list[_FakeTextContent]
    isError: bool = False
    structuredContent: Any = None


class _FakeSession:
    def __init__(
        self,
        handler: Any,
        tools: list[_FakeTool] | None = None,
    ) -> None:
        self._handler = handler
        self._tools = tools or []
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> _FakeListToolsResult:
        return _FakeListToolsResult(tools=self._tools)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> _FakeCallToolResult:
        self.calls.append((name, arguments))
        payload = self._handler(name, arguments)
        if isinstance(payload, _FakeCallToolResult):
            return payload
        return _FakeCallToolResult(content=[_FakeTextContent(text=json.dumps(payload))])


def test_build_openproject_auth_headers() -> None:
    assert build_openproject_auth_headers("tok-123") == {"Authorization": "Bearer tok-123"}
    assert build_openproject_auth_headers("tok-123", "bearer") == {
        "Authorization": "Bearer tok-123"
    }

    expected_basic = base64.b64encode(b"apikey:tok-123").decode("ascii")
    assert build_openproject_auth_headers("tok-123", "basic") == {
        "Authorization": f"Basic {expected_basic}"
    }

    with pytest.raises(ValueError):
        build_openproject_auth_headers("   ")


async def test_mcp_tools_as_openai_functions() -> None:
    tools = [
        _FakeTool(
            name="search_work_packages",
            description="Search WPs",
            inputSchema={"type": "object", "properties": {"project_id": {"type": "integer"}}},
        )
    ]
    fake_session = _FakeSession(handler=lambda _n, _a: {}, tools=tools)

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_FakeSession]:
        yield fake_session

    client = OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "key",
        session_factory=_factory,
    )
    fn_tools = await client.tools_as_openai_functions()
    assert fn_tools == [
        {
            "type": "function",
            "function": {
                "name": "search_work_packages",
                "description": "Search WPs",
                "parameters": {"type": "object", "properties": {"project_id": {"type": "integer"}}},
            },
        }
    ]


async def test_mcp_pagination_and_load_project_context() -> None:
    def _handler(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "list_statuses":
            return {
                "_embedded": {
                    "elements": [
                        {"id": 1, "name": "New", "isClosed": False},
                        {"id": 7, "name": "Closed", "isClosed": True},
                    ]
                }
            }
        if name == "search_work_packages":
            assert args == {"project_id": 42, "page": args["page"], "level_of_detail": "full"}
            if args["page"] == 1:
                return {
                    "total": 2,
                    "items": [
                        {
                            "id": 103,
                            "subject": "[WP-03] Exposé erstellen",
                            "estimatedTime": "PT40H",
                            "startDate": "2026-10-26",
                            "dueDate": "2026-10-30",
                            "_embedded": {
                                "status": {"name": "Closed", "isClosed": True},
                                "type": {"name": "Task"},
                            },
                        }
                    ],
                }
            return {
                "total": 2,
                "items": [
                    {
                        "id": 104,
                        "subject": "[WP-04] Literaturanalyse",
                        "estimatedTime": "PT40H",
                        "startDate": "2026-11-02",
                        "dueDate": "2026-11-06",
                        "_links": {
                            "status": {"title": "In progress"},
                            "type": {"title": "Task"},
                        },
                    }
                ],
            }
        if name == "list_work_package_relations":
            if args["work_package_id"] == 104:
                return {
                    "_embedded": {
                        "elements": [
                            {
                                "id": 1,
                                "type": "follows",
                                "from_id": 104,
                                "to_id": 103,
                            }
                        ]
                    }
                }
            return {"_embedded": {"elements": []}}
        if name == "list_work_package_comments":
            if args["work_package_id"] == 103:
                return {
                    "_embedded": {
                        "elements": [
                            {
                                "id": 501,
                                "comment": {"raw": "Forschungsfrage eingrenzen"},
                                "_links": {"user": {"title": "Prof. Dr. Mueller"}},
                            }
                        ]
                    }
                }
            return {"_embedded": {"elements": []}}
        return {}

    fake_session = _FakeSession(handler=_handler)

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_FakeSession]:
        yield fake_session

    async with OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "key",
        assigned_project_id=42,
        session_factory=_factory,
    ) as client:
        raw_wps = await client.search_work_packages(42)
        assert len(raw_wps) == 2
        assert [
            args["page"] for name, args in fake_session.calls if name == "search_work_packages"
        ] == [1, 2]

        ctx = await client.load_project_context(42, project_name="Thesis")
        assert ctx.project_id == 42
        assert len(ctx.work_packages) == 2
        assert ctx.work_packages[0].ref_id == "WP-03"
        assert ctx.work_packages[0].is_closed is True
        assert ctx.work_packages[0].estimated_hours == 40.0
        assert ctx.work_packages[1].depends_on_ids == [103]
        assert ctx.work_packages[1].start_date == date(2026, 11, 2)
        assert len(ctx.comments) == 1
        assert ctx.comments[0].author == "Prof. Dr. Mueller"


async def test_mcp_read_retries_and_no_write_retries() -> None:
    attempts = {"read": 0, "write": 0}
    sleeps: list[float] = []

    def _handler(name: str, _args: dict[str, Any]) -> Any:
        if name == "list_types":
            return {"_embedded": {"elements": [{"id": 1, "name": "Task"}]}}
        if name == "list_statuses":
            attempts["read"] += 1
            if attempts["read"] < 3:
                raise ConnectionError("transient read error")
            return {"_embedded": {"elements": [{"id": 1, "name": "New", "isClosed": False}]}}
        if name == "create_work_package":
            attempts["write"] += 1
            raise ConnectionError("write must not retry")
        return {}

    fake_session = _FakeSession(handler=_handler)

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_FakeSession]:
        yield fake_session

    async def _fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    client = OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "key",
        assigned_project_id=42,
        max_read_retries=3,
        retry_base_delay=0.25,
        session_factory=_factory,
        sleep_fn=_fake_sleep,
    )

    statuses = await client.list_statuses()
    assert len(statuses) == 1
    assert attempts["read"] == 3
    assert sleeps == [0.25, 0.5]

    with pytest.raises(ConnectionError, match="write must not retry"):
        await client.create_work_package(42, "New WP")
    assert attempts["write"] == 1


async def test_mcp_tenant_isolation_and_delete_relation() -> None:
    tools = [_FakeTool(name="remove_work_package_relation", description="Del", inputSchema={})]
    fake_session = _FakeSession(handler=lambda _n, _a: {"ok": True}, tools=tools)

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_FakeSession]:
        yield fake_session

    client = OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "key",
        assigned_project_id=42,
        session_factory=_factory,
    )

    with pytest.raises(PermissionError):
        await client.create_work_package(99, "Foreign WP")

    with pytest.raises(PermissionError):
        await client.update_work_package(999, subject="Unknown ownership")

    await client.delete_work_package_relation(12, project_id=42)
    assert fake_session.calls[-1] == ("remove_work_package_relation", {"id": 12})


async def test_mcp_write_arguments_match_openproject_tool_schema() -> None:
    def handler(name: str, _args: dict[str, Any]) -> Any:
        if name == "list_types":
            return {"_embedded": {"elements": [{"id": 1, "name": "Task"}]}}
        if name == "list_statuses":
            return {"_embedded": {"elements": [{"id": 14, "name": "Rejected"}]}}
        if name == "create_work_package":
            return {"id": 501}
        return {"ok": True}

    session = _FakeSession(handler=handler)

    @asynccontextmanager
    async def factory() -> AsyncIterator[_FakeSession]:
        yield session

    client = OpenProjectMCPClient(
        "https://op.example.com/mcp", "key", assigned_project_id=42, session_factory=factory
    )
    await client.create_work_package(42, "New WP", description="Text", estimated_hours=8)
    await client.update_work_package(501, project_id=42, status="Rejected", lock_version=3)
    await client.update_work_package(
        501,
        project_id=42,
        subject="Revised WP",
        start_date=date(2026, 12, 15),
        due_date=date(2026, 12, 18),
        lock_version=4,
    )
    await client.create_work_package_relation(501, 502, project_id=42)
    await client.delete_work_package_relation(9, project_id=42)

    calls = dict(session.calls)
    assert calls["create_work_package"] == {
        "data": {
            "subject": "New WP",
            "description": {"format": "markdown", "raw": "Text"},
            "_links": {
                "project": {"href": "/api/v3/projects/42"},
                "type": {"href": "/api/v3/types/1"},
            },
            "estimatedTime": "PT8H",
        }
    }
    update_calls = [args for name, args in session.calls if name == "update_work_package"]
    assert update_calls[0] == {
        "id": 501,
        "data": {"lockVersion": 3, "_links": {"status": {"href": "/api/v3/statuses/14"}}},
    }
    assert update_calls[1] == {
        "id": 501,
        "data": {
            "lockVersion": 4,
            "subject": "Revised WP",
            "startDate": "2026-12-15",
            "dueDate": "2026-12-18",
        },
    }
    assert calls["create_work_package_relation"] == {
        "from_work_package_id": 501,
        "to_work_package_id": 502,
        "type": "follows",
    }
    assert calls["delete_work_package_relation"] == {"id": 9}
