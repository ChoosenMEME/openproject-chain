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


@pytest.mark.asyncio
async def test_approved_plan_syncs_depends_on_relations(monkeypatch: Any, tmp_path: Path) -> None:
    context = _scenario_context()
    # Align existing context relations with _valid_plan(), then change WP-05 from WP-01 -> WP-04
    context.work_packages[1].depends_on_ids = [101]
    context.work_packages[2].depends_on_ids = [102]
    context.work_packages[4].depends_on_ids = [101]
    context.work_packages[7].depends_on_ids = [107]
    context.work_packages[8].depends_on_ids = [108]
    context.work_packages[9].depends_on_ids = [109]
    plan = _valid_plan()
    created_rels: list[tuple[int, int, str]] = []
    deleted_rels: list[int] = []

    class FakeMCP:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> FakeMCP:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def load_project_context(self, _project_id: int) -> Any:
            return context

        async def update_work_package(self, _wp_id: int, **_kwargs: Any) -> None:
            return None

        async def list_work_package_relations(self, wp_id: int) -> list[dict[str, Any]]:
            if wp_id == 105:
                return [{"id": 9001, "type": "follows", "from_id": 105, "to_id": 101}]
            return []

        async def create_work_package_relation(
            self, from_id: int, to_id: int, *, relation_type: str = "follows", **_kwargs: Any
        ) -> dict[str, Any]:
            created_rels.append((from_id, to_id, relation_type))
            return {"id": 9002}

        async def delete_work_package_relation(self, rel_id: int, **_kwargs: Any) -> None:
            deleted_rels.append(rel_id)

    class FakeREST:
        def __init__(self, *_args: Any) -> None:
            pass

        def __enter__(self) -> FakeREST:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def get_work_package(self, _wp_id: int) -> dict[str, Any]:
            return {"_links": {"project": {"href": "/api/v3/projects/1"}}}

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
        thread_id="rel-thread",
        audit_path=tmp_path / "rel_writes.sqlite",
    )
    await apply_plan.apply_approved_plan(**arguments)
    assert (105, 104, "follows") in created_rels
    assert deleted_rels == [9001]

    # Idempotent re-run must not recreate or re-delete relations
    created_count = len(created_rels)
    await apply_plan.apply_approved_plan(**arguments)
    assert len(created_rels) == created_count
    assert deleted_rels == [9001]
