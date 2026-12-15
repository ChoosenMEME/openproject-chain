"""Apply an explicitly approved local plan to one assigned OpenProject project."""

from __future__ import annotations

import asyncio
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
from openproject_chain.domain.work_package_refs import add_ref_marker
from openproject_chain.schemas.planning import ProjectPlan


def _canonical_context(value: dict[str, Any]) -> dict[str, Any]:
    """Normalize ordering of work packages and relation IDs for stable context comparison."""
    normalized: dict[str, Any] = json.loads(json.dumps(value, ensure_ascii=False))
    wps = normalized.get("work_packages")
    if isinstance(wps, list):
        for wp in wps:
            if isinstance(wp, dict):
                for key in ("depends_on_ids", "dependents_ids"):
                    if isinstance(wp.get(key), list):
                        wp[key] = sorted(wp[key])
        wps.sort(
            key=lambda item: (
                item.get("id") or 0,
                str(item.get("title") or item.get("subject") or ""),
            )
        )
    comments = normalized.get("comments")
    if isinstance(comments, list):
        comments.sort(key=lambda c: (c.get("id") or 0, c.get("work_package_id") or 0))
    return normalized


def _digest(value: Any) -> str:
    payload = _canonical_context(value) if isinstance(value, dict) else value
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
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
        lock_versions: dict[int, int] = {}
        with OpenProjectRESTClient(base_url, api_key) as rest:
            for item in plan.work_packages:
                if item.action not in {"update", "cancel"}:
                    continue
                if item.openproject_id is None or item.openproject_id not in known:
                    raise PermissionError("Ein Arbeitspaket gehört nicht zum zugewiesenen Projekt.")
                current = await asyncio.to_thread(rest.get_work_package, item.openproject_id)
                links = current.get("_links", {})
                project_link = links.get("project", {}) if isinstance(links, dict) else {}
                href = project_link.get("href") if isinstance(project_link, dict) else None
                if href != f"/api/v3/projects/{project_id}":
                    raise PermissionError("Arbeitspaket gehört nicht zum zugewiesenen Projekt.")
                lock_version = current.get("lockVersion")
                if not isinstance(lock_version, int):
                    raise RuntimeError(f"Arbeitspaket {item.openproject_id}: lockVersion fehlt.")
                lock_versions[item.openproject_id] = lock_version

        guard = SideEffectGuard(audit_path)
        plan_hash = compute_plan_hash(plan)
        markers = {
            marker
            for wp in fresh.work_packages
            if (marker := extract_marker(wp.description)) is not None
        }
        counts = {"created": 0, "updated": 0, "canceled": 0, "skipped": 0}
        ref_to_op_id: dict[str, int] = {
            wp.ref_id: wp.id for wp in fresh.work_packages if wp.ref_id is not None
        }
        for mut in guard.list_mutations(thread_id):
            if mut.action == "create" and mut.openproject_id is not None:
                ref_to_op_id.setdefault(mut.ref_id, mut.openproject_id)

        for item in plan.work_packages:
            if item.action == "keep":
                continue
            key = build_idempotency_key(thread_id, plan_hash, item.action, item.ref_id)
            if guard.is_mutation_applied(key):
                counts["skipped"] += 1
                continue
            schedule = report.calculated_schedule.get(item.ref_id)
            effort_hours = round(item.effort_days * hours_per_workday, 2)
            is_milestone = item.work_package_type.strip().lower() == "milestone"
            wp_start_date = None if is_milestone else (schedule.start_date if schedule else None)
            wp_due_date = schedule.due_date if schedule else None
            if item.action == "create":
                if (item.ref_id, short_plan_hash(plan_hash)) in markers:
                    counts["skipped"] += 1
                    continue
                created = await mcp.create_work_package(
                    project_id,
                    item.title,
                    description=add_ref_marker(
                        append_marker_to_description(item.description, item.ref_id, plan_hash),
                        item.ref_id,
                    ),
                    work_package_type=item.work_package_type,
                    estimated_hours=effort_hours,
                    start_date=wp_start_date,
                    due_date=wp_due_date,
                )
                op_id = created.get("id") if isinstance(created, dict) else None
                if isinstance(op_id, int):
                    ref_to_op_id[item.ref_id] = op_id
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
                ref_to_op_id[item.ref_id] = item.openproject_id
                await mcp.update_work_package(
                    item.openproject_id,
                    project_id=project_id,
                    subject=item.title,
                    description=add_ref_marker(
                        item.description or known[item.openproject_id].description,
                        item.ref_id,
                    ),
                    estimated_hours=effort_hours,
                    start_date=wp_start_date,
                    due_date=wp_due_date,
                    lock_version=lock_versions[item.openproject_id],
                    work_package_type=item.work_package_type,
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
                    item.openproject_id,
                    project_id=project_id,
                    status="Rejected",
                    lock_version=lock_versions[item.openproject_id],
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

        for item in plan.work_packages:
            if item.action not in {"create", "update"}:
                continue
            from_id = ref_to_op_id.get(item.ref_id)
            if from_id is None:
                continue
            desired_preds = {
                ref_to_op_id[dep]
                for dep in item.depends_on
                if dep in ref_to_op_id and ref_to_op_id[dep] != from_id
            }
            existing_preds = set(known[from_id].depends_on_ids) if from_id in known else set()
            for to_id in sorted(desired_preds - existing_preds):
                rel_key = build_idempotency_key(
                    thread_id, plan_hash, "create_relation", f"{item.ref_id}->{to_id}"
                )
                if guard.is_mutation_applied(rel_key):
                    continue
                created_via_mcp = False
                if hasattr(mcp, "create_work_package_relation"):
                    try:
                        await mcp.create_work_package_relation(
                            from_id, to_id, relation_type="follows", project_id=project_id
                        )
                        created_via_mcp = True
                    except Exception:
                        created_via_mcp = False
                created_via_rest = False
                if not created_via_mcp:
                    with OpenProjectRESTClient(base_url, api_key) as rest:
                        if hasattr(rest, "create_relation"):
                            await asyncio.to_thread(
                                rest.create_relation,
                                from_id,
                                to_id,
                                "follows",
                                project_id=project_id,
                            )
                            created_via_rest = True
                if created_via_mcp or created_via_rest:
                    guard.record_mutation(
                        thread_id,
                        plan_hash,
                        "create_relation",
                        f"{item.ref_id}->{to_id}",
                        openproject_id=from_id,
                        idempotency_key=rel_key,
                    )
            removed_preds = existing_preds - desired_preds
            if removed_preds and hasattr(mcp, "list_work_package_relations"):
                rels = await mcp.list_work_package_relations(from_id)
                for rel in rels:
                    if str(rel.get("type") or "").strip().lower() != "follows":
                        continue
                    rel_links = rel.get("_links")
                    to_href = (
                        rel_links.get("to", {}).get("href")
                        if isinstance(rel_links, dict) and isinstance(rel_links.get("to"), dict)
                        else None
                    )
                    tail = (
                        str(to_href).rstrip("/").rsplit("/", 1)[-1]
                        if isinstance(to_href, str)
                        else ""
                    )
                    to_id_val = rel.get("to_id") or (int(tail) if tail.isdigit() else None)
                    rel_id = rel.get("id")
                    if (
                        isinstance(to_id_val, int)
                        and to_id_val in removed_preds
                        and isinstance(rel_id, int)
                    ):
                        del_key = build_idempotency_key(
                            thread_id, plan_hash, "delete_relation", f"{item.ref_id}->{to_id_val}"
                        )
                        if guard.is_mutation_applied(del_key):
                            continue
                        deleted_via_mcp = False
                        if hasattr(mcp, "delete_work_package_relation"):
                            try:
                                await mcp.delete_work_package_relation(
                                    rel_id, project_id=project_id
                                )
                                deleted_via_mcp = True
                            except Exception:
                                deleted_via_mcp = False
                        deleted_via_rest = False
                        if not deleted_via_mcp:
                            with OpenProjectRESTClient(base_url, api_key) as rest:
                                if hasattr(rest, "delete_relation"):
                                    await asyncio.to_thread(
                                        rest.delete_relation,
                                        rel_id,
                                        project_id=project_id,
                                    )
                                    deleted_via_rest = True
                        if deleted_via_mcp or deleted_via_rest:
                            guard.record_mutation(
                                thread_id,
                                plan_hash,
                                "delete_relation",
                                f"{item.ref_id}->{to_id_val}",
                                openproject_id=from_id,
                                idempotency_key=del_key,
                            )
        return counts
