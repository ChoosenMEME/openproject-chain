"""Deterministic 8-rule CPM and feasibility validator for ProjectPlan."""

from __future__ import annotations

import math
from datetime import date

import networkx as nx

from openproject_chain.config import DEFAULT_REMAINING_WORKDAYS, DEFAULT_SCENARIO_CURRENT_DATE
from openproject_chain.domain.calendar_utils import (
    add_workdays,
    compute_deadline_date,
    next_workday,
)
from openproject_chain.schemas.feedback import ProjectContext, WorkPackageSummary
from openproject_chain.schemas.planning import (
    INTERVIEW_WP_REFS,
    REQUIRED_PHASES,
    PlannedWorkPackage,
    PlanValidationReport,
    ProjectPlan,
    ScheduledWorkPackage,
    ValidationIssue,
)

INTERVIEW_TITLE_KEYWORDS: tuple[str, ...] = (
    "interview",
    "leitfaden",
    "transkript",
    "befragung",
)


def _match_closed_context_wp(
    wp: PlannedWorkPackage,
    closed_by_id: dict[int, WorkPackageSummary],
    closed_by_ref: dict[str, WorkPackageSummary],
) -> WorkPackageSummary | None:
    if wp.openproject_id is not None and wp.openproject_id in closed_by_id:
        return closed_by_id[wp.openproject_id]
    return closed_by_ref.get(wp.ref_id)


class PlanValidator:
    """Deterministic validator enforcing all 8 planning rules via NetworkX CPM."""

    def __init__(
        self,
        current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
        remaining_workdays: int = DEFAULT_REMAINING_WORKDAYS,
    ) -> None:
        if remaining_workdays < 1:
            raise ValueError("remaining_workdays must be >= 1.")
        self.start_origin = next_workday(current_date)
        self.remaining_workdays = remaining_workdays
        self.deadline_date = compute_deadline_date(self.start_origin, remaining_workdays)

    def validate(self, plan: ProjectPlan, context: ProjectContext) -> PlanValidationReport:
        """Validate plan against all 8 deterministic rules and compute CPM schedule."""
        issues: list[ValidationIssue] = []

        closed_by_id = {wp.id: wp for wp in context.work_packages if wp.is_closed}
        closed_by_ref = {
            wp.ref_id: wp for wp in context.work_packages if wp.is_closed and wp.ref_id is not None
        }
        context_by_id = {wp.id: wp for wp in context.work_packages}
        context_by_ref = {wp.ref_id: wp for wp in context.work_packages if wp.ref_id is not None}
        ref_by_id = {wp.id: wp.ref_id for wp in context.work_packages if wp.ref_id is not None}
        context_has_relations = any(wp.depends_on_ids for wp in context.work_packages)

        seen_op_ids: dict[int, str] = {}
        for wp in plan.work_packages:
            if wp.openproject_id is not None:
                prev_ref = seen_op_ids.get(wp.openproject_id)
                if prev_ref is not None:
                    issues.append(
                        ValidationIssue(
                            code="INVALID_OPENPROJECT_ID",
                            message=(
                                f"Duplicate openproject_id={wp.openproject_id} used on both "
                                f"{prev_ref} and {wp.ref_id}."
                            ),
                            affected_refs=[prev_ref, wp.ref_id],
                        )
                    )
                else:
                    seen_op_ids[wp.openproject_id] = wp.ref_id

            if wp.action == "create":
                if wp.openproject_id is not None:
                    issues.append(
                        ValidationIssue(
                            code="INVALID_OPENPROJECT_ID",
                            message=(
                                f"Work package {wp.ref_id} with action='create' must have "
                                "openproject_id=None."
                            ),
                            affected_refs=[wp.ref_id],
                        )
                    )
                if wp.ref_id in context_by_ref:
                    issues.append(
                        ValidationIssue(
                            code="INVALID_OPENPROJECT_ID",
                            message=(
                                f"Work package {wp.ref_id} already exists in the project; "
                                "use action='update' or action='keep'."
                            ),
                            affected_refs=[wp.ref_id],
                        )
                    )
            else:
                ctx_wp = context_by_ref.get(wp.ref_id)
                if ctx_wp is not None:
                    if wp.openproject_id is not None and wp.openproject_id != ctx_wp.id:
                        issues.append(
                            ValidationIssue(
                                code="INVALID_OPENPROJECT_ID",
                                message=(
                                    f"Work package {wp.ref_id} has wrong "
                                    f"openproject_id={wp.openproject_id}; expected {ctx_wp.id}."
                                ),
                                affected_refs=[wp.ref_id],
                            )
                        )
                    elif wp.action in {"update", "cancel"} and wp.openproject_id is None:
                        issues.append(
                            ValidationIssue(
                                code="INVALID_OPENPROJECT_ID",
                                message=(
                                    f"Work package {wp.ref_id} with action={wp.action!r} "
                                    f"must set openproject_id={ctx_wp.id}."
                                ),
                                affected_refs=[wp.ref_id],
                            )
                        )
                elif wp.openproject_id is None or wp.openproject_id not in context_by_id:
                    issues.append(
                        ValidationIssue(
                            code="INVALID_OPENPROJECT_ID",
                            message=(
                                f"Work package {wp.ref_id} with action={wp.action!r} does not "
                                "match any existing work package in the project."
                            ),
                            affected_refs=[wp.ref_id],
                        )
                    )

            if wp.action == "keep" and context_has_relations:
                keep_ctx = context_by_ref.get(wp.ref_id) or (
                    context_by_id.get(wp.openproject_id) if wp.openproject_id is not None else None
                )
                if keep_ctx is not None:
                    expected_deps = {
                        ref_by_id[dep_id]
                        for dep_id in keep_ctx.depends_on_ids
                        if dep_id in ref_by_id
                    }
                    if set(wp.depends_on) != expected_deps:
                        issues.append(
                            ValidationIssue(
                                code="KEEP_WP_MODIFIED",
                                message=(
                                    f"Work package {wp.ref_id} has action='keep' but changed "
                                    f"depends_on from {sorted(expected_deps)} to "
                                    f"{sorted(set(wp.depends_on))}. Keep the original "
                                    "dependencies or use action='update'."
                                ),
                                affected_refs=[wp.ref_id],
                            )
                        )

        plan_by_ref: dict[str, PlannedWorkPackage] = {}
        duplicate_refs: list[str] = []
        for wp in plan.work_packages:
            if wp.ref_id in plan_by_ref:
                duplicate_refs.append(wp.ref_id)
            else:
                plan_by_ref[wp.ref_id] = wp

        if duplicate_refs:
            dup_list = ", ".join(sorted(set(duplicate_refs)))
            issues.append(
                ValidationIssue(
                    code="INVALID_DEPENDENCY_REF",
                    message=f"Duplicate work package ref_id(s): {dup_list}.",
                    affected_refs=sorted(set(duplicate_refs)),
                )
            )

        # Rule 1: CLOSED_WP_MODIFIED
        active_open_wps: list[PlannedWorkPackage] = []
        matched_closed_ids: set[int] = set()
        for wp in plan.work_packages:
            closed_ctx = _match_closed_context_wp(wp, closed_by_id, closed_by_ref)
            if closed_ctx is not None:
                matched_closed_ids.add(closed_ctx.id)
                if wp.action != "keep" or wp.title.strip() != closed_ctx.title.strip():
                    issues.append(
                        ValidationIssue(
                            code="CLOSED_WP_MODIFIED",
                            message=(
                                f"Closed work package {wp.ref_id} ({closed_ctx.title}) "
                                f"must remain unchanged with action='keep'."
                            ),
                            affected_refs=[wp.ref_id],
                        )
                    )
            elif wp.action != "cancel":
                active_open_wps.append(wp)

        for closed_wp in closed_by_id.values():
            if closed_wp.id not in matched_closed_ids:
                ref = closed_wp.ref_id or f"WP-{closed_wp.id}"
                issues.append(
                    ValidationIssue(
                        code="CLOSED_WP_MODIFIED",
                        message=(
                            f"Closed work package {ref} ({closed_wp.title}) is missing from "
                            "plan and must remain unchanged with action='keep'."
                        ),
                        affected_refs=[closed_wp.ref_id] if closed_wp.ref_id else [],
                    )
                )

        active_open_by_ref = {wp.ref_id: wp for wp in active_open_wps}
        canceled_refs = {wp.ref_id for wp in plan.work_packages if wp.action == "cancel"}
        valid_dep_targets = {wp.ref_id for wp in plan.work_packages if wp.action != "cancel"} | set(
            closed_by_ref.keys()
        )

        # Rule 2: INVALID_DEPENDENCY_REF
        graph: nx.DiGraph[str] = nx.DiGraph()
        for wp in active_open_wps:
            graph.add_node(wp.ref_id)

        for wp in active_open_wps:
            for dep in wp.depends_on:
                if dep == wp.ref_id or dep in canceled_refs or dep not in valid_dep_targets:
                    issues.append(
                        ValidationIssue(
                            code="INVALID_DEPENDENCY_REF",
                            message=(
                                f"Work package {wp.ref_id} has invalid or canceled "
                                f"dependency reference {dep!r}."
                            ),
                            affected_refs=[wp.ref_id, dep],
                        )
                    )
                elif dep in active_open_by_ref:
                    graph.add_edge(dep, wp.ref_id)

        # Rule 3 & 4: CYCLIC_DEPENDENCY + CRITICAL_PATH_EXCEEDED
        calculated_schedule: dict[str, ScheduledWorkPackage] = {}
        critical_path_days = 0.0

        if not nx.is_directed_acyclic_graph(graph):
            cycle_nodes = sorted({node for cycle in nx.simple_cycles(graph) for node in cycle})
            issues.append(
                ValidationIssue(
                    code="CYCLIC_DEPENDENCY",
                    message=f"Dependency cycle detected involving: {', '.join(cycle_nodes)}.",
                    affected_refs=cycle_nodes,
                )
            )
        else:
            ef_map: dict[str, float] = {}
            for ref in nx.topological_sort(graph):
                wp = active_open_by_ref[ref]
                es = max((ef_map[pred] for pred in graph.predecessors(ref)), default=0.0)
                ef = round(es + wp.effort_days, 4)
                ef_map[ref] = ef

                start_offset = math.floor(es)
                if wp.ref_id == "WP-10" and wp.work_package_type == "Milestone":
                    start_date = self.deadline_date
                    due_date = self.deadline_date
                elif wp.effort_days == 0.0:
                    due_offset = max(0, math.ceil(ef) - 1) if ef > 0 else 0
                    start_date = add_workdays(self.start_origin, due_offset)
                    due_date = start_date
                else:
                    start_date = add_workdays(self.start_origin, start_offset)
                    due_offset = max(start_offset, math.ceil(ef) - 1)
                    due_date = add_workdays(self.start_origin, due_offset)

                calculated_schedule[ref] = ScheduledWorkPackage(
                    ref_id=ref,
                    earliest_start_day=round(es, 2),
                    earliest_finish_day=round(ef, 2),
                    start_date=start_date,
                    due_date=due_date,
                    effort_days=wp.effort_days,
                )

            critical_path_days = round(max(ef_map.values(), default=0.0), 2)
            if critical_path_days > self.remaining_workdays:
                issues.append(
                    ValidationIssue(
                        code="CRITICAL_PATH_EXCEEDED",
                        message=(
                            f"Critical path ({critical_path_days} AT) exceeds remaining "
                            f"{self.remaining_workdays} AT."
                        ),
                    )
                )

        # Rule 5: TOTAL_EFFORT_EXCEEDED
        total_effort_days = round(sum(wp.effort_days for wp in active_open_wps), 2)
        if total_effort_days > self.remaining_workdays:
            issues.append(
                ValidationIssue(
                    code="TOTAL_EFFORT_EXCEEDED",
                    message=(
                        f"Total open effort ({total_effort_days} AT) exceeds remaining "
                        f"{self.remaining_workdays} AT."
                    ),
                )
            )

        # Unclamped buffer (negative values highlight exact overrun for revision loops)
        buffer_days = round(
            self.remaining_workdays - max(critical_path_days, total_effort_days),
            2,
        )

        # Rule 6: MISSING_OR_LATE_MILESTONE
        milestones = [
            wp
            for wp in active_open_wps
            if wp.work_package_type == "Milestone" and wp.ref_id == "WP-10"
        ]
        if len(milestones) != 1:
            issues.append(
                ValidationIssue(
                    code="MISSING_OR_LATE_MILESTONE",
                    message=(
                        f"Plan must contain exactly 1 active submission Milestone; "
                        f"found {len(milestones)}."
                    ),
                    affected_refs=[ms.ref_id for ms in milestones],
                )
            )
        else:
            ms = milestones[0]
            scheduled_ms = calculated_schedule.get(ms.ref_id)
            if ms.effort_days != 0.0:
                issues.append(
                    ValidationIssue(
                        code="MISSING_OR_LATE_MILESTONE",
                        message=f"Submission Milestone {ms.ref_id} must have effort_days == 0.",
                        affected_refs=[ms.ref_id],
                    )
                )
            elif scheduled_ms is not None and scheduled_ms.due_date > self.deadline_date:
                issues.append(
                    ValidationIssue(
                        code="MISSING_OR_LATE_MILESTONE",
                        message=(
                            f"Submission Milestone {ms.ref_id} due_date ({scheduled_ms.due_date}) "
                            f"exceeds deadline ({self.deadline_date})."
                        ),
                        affected_refs=[ms.ref_id],
                    )
                )
        for wp in active_open_wps:
            if "WP-10" in wp.depends_on:
                issues.append(
                    ValidationIssue(
                        code="MISSING_OR_LATE_MILESTONE",
                        message=(
                            f"Work package {wp.ref_id} must not depend on submission Milestone "
                            "WP-10 (WP-10 must be the final milestone)."
                        ),
                        affected_refs=[wp.ref_id, "WP-10"],
                    )
                )

        # Rule 7: MISSING_REQUIRED_PHASE
        covered_phases = {wp.phase for wp in active_open_wps}
        missing_phases = sorted(REQUIRED_PHASES - covered_phases)
        if missing_phases:
            issues.append(
                ValidationIssue(
                    code="MISSING_REQUIRED_PHASE",
                    message=f"Missing required project phases: {', '.join(missing_phases)}.",
                )
            )

        # Rule 8: ORPHANED_INTERVIEW_WP (explicitly present; title-only keyword check)
        for interview_ref in INTERVIEW_WP_REFS:
            interview_wp = plan_by_ref.get(interview_ref)
            if interview_wp is None:
                issues.append(
                    ValidationIssue(
                        code="ORPHANED_INTERVIEW_WP",
                        message=(
                            f"Interview work package {interview_ref} must be explicitly "
                            f"included with action='cancel' or 'update'."
                        ),
                        affected_refs=[interview_ref],
                    )
                )
                continue
            if interview_wp.action not in {"cancel", "update"}:
                issues.append(
                    ValidationIssue(
                        code="ORPHANED_INTERVIEW_WP",
                        message=(
                            f"Interview work package {interview_ref} has "
                            f"action={interview_wp.action!r}; must be 'cancel' or 'update'."
                        ),
                        affected_refs=[interview_ref],
                    )
                )
            elif interview_wp.action == "update":
                title_lower = interview_wp.title.lower()
                matched_kw = next(
                    (kw for kw in INTERVIEW_TITLE_KEYWORDS if kw in title_lower),
                    None,
                )
                if matched_kw is not None:
                    issues.append(
                        ValidationIssue(
                            code="ORPHANED_INTERVIEW_WP",
                            message=(
                                f"Updated work package {interview_ref} still contains interview "
                                f"term {matched_kw!r} in its title."
                            ),
                            affected_refs=[interview_ref],
                        )
                    )

        return PlanValidationReport(
            is_valid=len(issues) == 0,
            issues=issues,
            critical_path_days=critical_path_days,
            total_effort_days=total_effort_days,
            buffer_days=buffer_days,
            deadline_date=self.deadline_date,
            calculated_schedule=calculated_schedule,
        )


def validate_project_plan(
    plan: ProjectPlan,
    context: ProjectContext,
    current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
    remaining_workdays: int = DEFAULT_REMAINING_WORKDAYS,
) -> PlanValidationReport:
    """Convenience wrapper for validating a ProjectPlan."""
    return PlanValidator(
        current_date=current_date,
        remaining_workdays=remaining_workdays,
    ).validate(plan, context)
