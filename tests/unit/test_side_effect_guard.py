"""Unit tests for the 4-level side-effect guard and tenant isolation."""

from __future__ import annotations

from pathlib import Path

import pytest

from openproject_chain.domain.side_effect_guard import (
    SideEffectBlockedError,
    SideEffectGuard,
    append_marker_to_description,
    assert_project_scope,
    assert_write_allowed,
    build_idempotency_key,
    build_idempotency_marker,
    compute_plan_hash,
    extract_marker,
    short_plan_hash,
)
from openproject_chain.schemas.planning import (
    AlternativeMethodChoice,
    PlannedWorkPackage,
    ProjectPlan,
)


def _sample_plan() -> ProjectPlan:
    return ProjectPlan(
        selected_method=AlternativeMethodChoice(
            method_name="Dokumentenanalyse",
            rationale="Kein Interviewbedarf",
            data_source="Satzungen",
        ),
        adjusted_research_question="Wie wirkt KI in Kommunen?",
        work_packages=[
            PlannedWorkPackage(
                ref_id="WP-08",
                title="Diskussion",
                action="keep",
                effort_days=5.0,
                depends_on=["WP-07"],
                phase="discussion",
            ),
            PlannedWorkPackage(
                ref_id="WP-07",
                title="Dokumentenanalyse",
                action="update",
                effort_days=8.0,
                depends_on=["WP-04", "WP-05"],
                phase="data_collection_analysis",
            ),
        ],
    )


def test_compute_plan_hash_is_order_independent() -> None:
    plan_a = _sample_plan()
    plan_b = _sample_plan()
    plan_b.work_packages.reverse()
    plan_b.work_packages[0].depends_on.reverse()

    hash_a = compute_plan_hash(plan_a)
    hash_b = compute_plan_hash(plan_b)
    assert hash_a == hash_b
    assert len(short_plan_hash(hash_a)) == 12


def test_idempotency_marker_roundtrip_and_idempotency() -> None:
    plan_hash = compute_plan_hash(_sample_plan())
    marker = build_idempotency_marker("WP-07", plan_hash)
    assert marker.startswith("[openproject-chain:ref=WP-07;hash=")

    desc1 = append_marker_to_description("", "WP-07", plan_hash)
    assert desc1 == marker

    desc2 = append_marker_to_description("Bestehende Beschreibung  ", "WP-07", plan_hash)
    assert desc2 == f"Bestehende Beschreibung\n\n{marker}"

    # Appending again is a no-op
    assert append_marker_to_description(desc2, "WP-07", plan_hash) == desc2

    extracted = extract_marker(desc2)
    assert extracted == ("WP-07", short_plan_hash(plan_hash))
    assert extract_marker("Ohne Marker") is None


def test_write_gate_and_tenant_scope() -> None:
    assert_write_allowed("live_write", "approve")
    assert_project_scope(42, "42")

    with pytest.raises(SideEffectBlockedError):
        assert_write_allowed("dry_run", "approve")
    with pytest.raises(SideEffectBlockedError):
        assert_write_allowed("live_write", "request_changes")
    with pytest.raises(PermissionError):
        assert_project_scope(99, 42)


def test_side_effect_guard_sqlite_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "side_effects.sqlite"
    guard = SideEffectGuard(db_path=db_path)

    plan_hash = compute_plan_hash(_sample_plan())
    key = build_idempotency_key("thread-1", plan_hash, "create", "WP-07")

    assert guard.is_mutation_applied(key) is False
    assert guard.has_applied_plan("thread-1", plan_hash) is False

    first = guard.record_mutation(
        thread_id="thread-1",
        plan_hash=plan_hash,
        action="create",
        ref_id="WP-07",
        openproject_id=501,
    )
    second = guard.record_mutation(
        thread_id="thread-1",
        plan_hash=plan_hash,
        action="create",
        ref_id="WP-07",
        openproject_id=501,
    )

    assert first is True
    assert second is False
    assert guard.is_mutation_applied(key) is True
    assert guard.has_applied_plan("thread-1", plan_hash) is True

    all_records = guard.list_mutations()
    assert len(all_records) == 1
    assert all_records[0].openproject_id == 501
    assert guard.list_mutations(thread_id="thread-1") == all_records
    assert guard.list_mutations(thread_id="other-thread") == []
