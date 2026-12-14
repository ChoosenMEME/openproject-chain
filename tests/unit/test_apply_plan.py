"""Approved writes stay inside the assigned project and are idempotent."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from openproject_chain.client_web import apply_plan
from tests.unit.test_plan_validator import _scenario_context, _valid_plan


@pytest.mark.asyncio
async def test_approved_plan_checks_scope_and_does_not_repeat_writes(
    monkeypatch: Any, tmp_path: Path
) -> None:
    context = _scenario_context()
    plan = _valid_plan()
    writes: list[int] = []
    scope = {"project_id": 1}

    class FakeMCP:
        def __init__(self, **kwargs: Any) -> None:
            assert kwargs["assigned_project_id"] == 1

        async def __aenter__(self) -> FakeMCP:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def load_project_context(self, project_id: int) -> Any:
            assert project_id == 1
            return context

        async def update_work_package(self, wp_id: int, **kwargs: Any) -> None:
            assert kwargs["project_id"] == 1
            writes.append(wp_id)

    class FakeREST:
        def __init__(self, *_args: Any) -> None:
            pass

        def __enter__(self) -> FakeREST:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def get_work_package(self, _wp_id: int) -> dict[str, Any]:
            return {"_links": {"project": {"href": f"/api/v3/projects/{scope['project_id']}"}}}

    monkeypatch.setattr(apply_plan, "OpenProjectMCPClient", FakeMCP)
    monkeypatch.setattr(apply_plan, "OpenProjectRESTClient", FakeREST)
    arguments: dict[str, Any] = dict(
        base_url="https://op.example.com",
        mcp_url="https://op.example.com/mcp",
        mcp_transport="streamable_http",
        api_key="personal-key",
        project_id=1,
        original_context=context.model_dump(mode="json"),
        plan_data=plan.model_dump(mode="json"),
        current_date=date(2026, 12, 14),
        remaining_workdays=30,
        hours_per_workday=8,
        thread_id="approved-thread",
        audit_path=tmp_path / "writes.sqlite",
    )
    scope["project_id"] = 2
    with pytest.raises(PermissionError, match="zugewiesenen Projekt"):
        await apply_plan.apply_approved_plan(**arguments)
    assert writes == []

    scope["project_id"] = 1
    first = await apply_plan.apply_approved_plan(**arguments)
    assert first["updated"] == 3
    assert first["canceled"] == 1
    assert len(writes) == 4
    second = await apply_plan.apply_approved_plan(**arguments)
    assert second["skipped"] == 4
    assert len(writes) == 4
