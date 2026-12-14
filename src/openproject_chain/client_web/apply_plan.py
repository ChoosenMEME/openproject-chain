"""Apply an explicitly approved local plan to one assigned OpenProject project."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.domain.plan_validator import validate_project_plan
from openproject_chain.domain.side_effect_guard import (
    SideEffectGuard,
    append_marker_to_description,
    build_idempotency_key,
    compute_plan_hash,
    extract_marker,
    short_plan_hash,
)
from openproject_chain.schemas.planning import ProjectPlan


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


async def apply_approved_plan(
    *,
    base_url: str,
    mcp_url: str,
    mcp_transport: str,
    api_key: str,
    project_id: int,
    original_context: dict[str, Any],
    plan_data: dict[str, Any],
    current_date: date,
    remaining_workdays: int,
    hours_per_workday: float,
    thread_id: str,
    audit_path: Path,
) -> dict[str, int]:
    """Recheck project, plan and target ownership before the first write."""
    plan = ProjectPlan.model_validate(plan_data)
    async with OpenProjectMCPClient(
        mcp_url=mcp_url,
        api_key=api_key,
        transport=mcp_transport,  # type: ignore[arg-type]
        assigned_project_id=project_id,
    ) as mcp:
        fresh = await mcp.load_project_context(project_id)
        if _digest(fresh.model_dump(mode="json")) != _digest(original_context):
            raise RuntimeError(
                "Das OpenProject-Projekt hat sich geändert. Bitte Planung neu starten."
            )
        report = validate_project_plan(plan, fresh, current_date, remaining_workdays)
        if not report.is_valid:
            raise RuntimeError("Der Projektplan ist nicht mehr gültig.")
        known = {wp.id: wp for wp in fresh.work_packages}
        with OpenProjectRESTClient(base_url, api_key) as rest:
            for item in plan.work_packages:
                if item.action not in {"update", "cancel"}:
                    continue
                if item.openproject_id is None or item.openproject_id not in known:
                    raise PermissionError("Ein Arbeitspaket gehört nicht zum zugewiesenen Projekt.")
                current = rest.get_work_package(item.openproject_id)
                links = current.get("_links", {})
                project_link = links.get("project", {}) if isinstance(links, dict) else {}
                href = project_link.get("href") if isinstance(project_link, dict) else None
                if href != f"/api/v3/projects/{project_id}":
                    raise PermissionError("Arbeitspaket gehört nicht zum zugewiesenen Projekt.")

        guard = SideEffectGuard(audit_path)
        plan_hash = compute_plan_hash(plan)
        markers = {
            marker
            for wp in fresh.work_packages
            if (marker := extract_marker(wp.description)) is not None
        }
        counts = {"created": 0, "updated": 0, "canceled": 0, "skipped": 0}
        for item in plan.work_packages:
            if item.action == "keep":
                continue
            key = build_idempotency_key(thread_id, plan_hash, item.action, item.ref_id)
            if guard.is_mutation_applied(key):
                counts["skipped"] += 1
                continue
            schedule = report.calculated_schedule.get(item.ref_id)
            effort_hours = round(item.effort_days * hours_per_workday, 2)
            if item.action == "create":
                if (item.ref_id, short_plan_hash(plan_hash)) in markers:
                    counts["skipped"] += 1
                    continue
                created = await mcp.create_work_package(
                    project_id,
                    item.title,
                    description=append_marker_to_description(
                        item.description, item.ref_id, plan_hash
                    ),
                    work_package_type=item.work_package_type,
                    estimated_hours=effort_hours,
                    start_date=schedule.start_date if schedule else None,
                    due_date=schedule.due_date if schedule else None,
                )
                op_id = created.get("id")
                guard.record_mutation(
                    thread_id,
                    plan_hash,
                    "create",
                    item.ref_id,
                    openproject_id=op_id if isinstance(op_id, int) else None,
                    idempotency_key=key,
                )
                counts["created"] += 1
            elif item.action == "update":
                assert item.openproject_id is not None
                await mcp.update_work_package(
                    item.openproject_id,
                    project_id=project_id,
                    subject=item.title,
                    description=item.description,
                    estimated_hours=effort_hours,
                    start_date=schedule.start_date if schedule else None,
                    due_date=schedule.due_date if schedule else None,
                )
                guard.record_mutation(
                    thread_id,
                    plan_hash,
                    "update",
                    item.ref_id,
                    openproject_id=item.openproject_id,
                    idempotency_key=key,
                )
                counts["updated"] += 1
            elif item.action == "cancel":
                assert item.openproject_id is not None
                await mcp.update_work_package(
                    item.openproject_id, project_id=project_id, status="Rejected"
                )
                guard.record_mutation(
                    thread_id,
                    plan_hash,
                    "cancel",
                    item.ref_id,
                    openproject_id=item.openproject_id,
                    idempotency_key=key,
                )
                counts["canceled"] += 1
        return counts
