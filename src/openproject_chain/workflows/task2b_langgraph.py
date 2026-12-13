"""Task 2B: Stateful LangGraph planning workflow with revisions, escalation, HITL, and MCP apply."""

from __future__ import annotations

import json
import operator
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict, cast

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

from openproject_chain.clients.llm_factory import create_structured_chat_model
from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import (
    DEFAULT_HOURS_PER_WORKDAY,
    DEFAULT_MAX_REVISIONS,
    DEFAULT_REMAINING_WORKDAYS,
    DEFAULT_SCENARIO_CURRENT_DATE,
    ClientSettings,
)
from openproject_chain.domain.calendar_utils import compute_deadline_date
from openproject_chain.domain.plan_validator import PlanValidator
from openproject_chain.domain.side_effect_guard import (
    SideEffectGuard,
    append_marker_to_description,
    assert_write_allowed,
    build_idempotency_key,
    compute_plan_hash,
    extract_marker,
    short_plan_hash,
)
from openproject_chain.schemas.feedback import ProjectContext
from openproject_chain.schemas.planning import (
    AlternativeMethodChoice,
    PlannedWorkPackage,
    PlanValidationReport,
    ProjectPlan,
)
from openproject_chain.workflows.task1b_feedback_chain import format_project_context_for_prompt
from openproject_chain.workflows.task2a_linear_planning import (
    AdjustedResearchQuestion,
    ConstraintsAnalysis,
)

ExecutionMode = Literal["dry_run", "live_write"]


class PlanningState(TypedDict, total=False):
    """JSON-serializable LangGraph state for Task 2B/2C (strictly no API keys)."""

    thread_id: str
    project_id: int | str
    current_date: str
    remaining_workdays: int
    hours_per_workday: float
    project_context: dict[str, Any]
    constraints_summary: dict[str, Any]
    forced_method: str | None
    selected_method: dict[str, Any]
    adjusted_research_question: dict[str, Any]
    current_plan: dict[str, Any]
    validation_report: dict[str, Any]
    revision_count: int
    max_revisions: int
    revision_history: Annotated[list[dict[str, Any]], operator.add]
    human_feedback: str
    approval_status: str
    execution_mode: ExecutionMode
    plan_hash: str
    openproject_diff: list[dict[str, Any]]
    applied_changes_summary: dict[str, Any]
    last_node: str


class OpenProjectDiffEntry(BaseModel):
    """Single concrete OpenProject mutation previewed for HITL approval."""

    action: Literal["CREATE", "UPDATE", "CANCEL"]
    ref_id: str
    openproject_id: int | None = None
    title: str
    effort_days: float
    start_date: str | None = None
    due_date: str | None = None
    phase: str = "other"
    detail: str = ""


class PlanningRunSnapshot(BaseModel):
    """Serializable snapshot of a paused or completed LangGraph planning run."""

    thread_id: str
    checkpoint_id: str | None = None
    status: Literal["interrupted", "completed"]
    next_nodes: list[str] = Field(default_factory=list)
    interrupt_payload: dict[str, Any] | None = None
    state: dict[str, Any] = Field(default_factory=dict)


def compute_openproject_diff(
    plan: ProjectPlan,
    context: ProjectContext,
    report: PlanValidationReport,
) -> list[dict[str, Any]]:
    """Compute concrete CREATE/UPDATE/CANCEL diff entries for HITL review."""
    ctx_by_id = {wp.id: wp for wp in context.work_packages}
    ctx_by_ref = {wp.ref_id: wp for wp in context.work_packages if wp.ref_id}

    entries: list[dict[str, Any]] = []
    for wp in plan.work_packages:
        if wp.action == "keep":
            continue
        scheduled = report.calculated_schedule.get(wp.ref_id)
        start_str = scheduled.start_date.isoformat() if scheduled else None
        due_str = scheduled.due_date.isoformat() if scheduled else None

        existing = (
            ctx_by_id.get(wp.openproject_id)
            if wp.openproject_id is not None
            else ctx_by_ref.get(wp.ref_id)
        )
        op_id = wp.openproject_id or (existing.id if existing else None)

        if wp.action == "create":
            diff_action: Literal["CREATE", "UPDATE", "CANCEL"] = "CREATE"
            detail = f"Neues Arbeitspaket ({wp.work_package_type}, {wp.effort_days} AT)"
        elif wp.action == "cancel":
            diff_action = "CANCEL"
            detail = "Stornieren / Status auf Rejected setzen"
        else:
            diff_action = "UPDATE"
            detail = f"Aktualisieren ({wp.effort_days} AT)"

        entries.append(
            OpenProjectDiffEntry(
                action=diff_action,
                ref_id=wp.ref_id,
                openproject_id=op_id,
                title=wp.title,
                effort_days=wp.effort_days,
                start_date=start_str,
                due_date=due_str,
                phase=wp.phase,
                detail=detail,
            ).model_dump(mode="json")
        )
    return entries


def _normalize_decision(raw_decision: Any, default_action: str) -> dict[str, Any]:
    if isinstance(raw_decision, dict):
        return {
            "action": str(raw_decision.get("action") or default_action),
            "feedback": str(raw_decision.get("feedback") or ""),
            "forced_method": raw_decision.get("forced_method"),
            "execution_mode": raw_decision.get("execution_mode"),
        }
    if isinstance(raw_decision, str):
        return {
            "action": raw_decision,
            "feedback": "",
            "forced_method": None,
            "execution_mode": None,
        }
    return {
        "action": default_action,
        "feedback": "",
        "forced_method": None,
        "execution_mode": None,
    }


def build_planning_graph(
    checkpointer: Any,
    mcp_client: OpenProjectMCPClient | None,
    side_effect_guard: SideEffectGuard,
    *,
    constraints_llm: Runnable[Any, Any],
    method_llm: Runnable[Any, Any],
    rq_llm: Runnable[Any, Any],
    plan_llm: Runnable[Any, Any],
) -> Any:
    """Compile the Task 2B/2C LangGraph StateGraph with SQLite checkpointing."""
    constraints_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Analysiere die harten Rahmenbedingungen des Projekts (Closed-WPs, "
                "Planungsbudget, feste Abgabefrist, blockierte Interviewstudie).",
            ),
            (
                "human",
                "Datum: {current_date} | Frist: {deadline_date} | Budget: {remaining_workdays} AT"
                "\n\n{context_text}",
            ),
        ]
    )
    method_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Wähle eine tragfähige alternative Forschungsmethode ohne neue Interviews. "
                "Falls forced_method gesetzt ist, übernimm diese Methode verbindlich.",
            ),
            (
                "human",
                "forced_method: {forced_method}\nFeedback: {human_feedback}\n\n"
                "Rahmenbedingungen:\n{constraints_json}\n\nKontext:\n{context_text}",
            ),
        ]
    )
    rq_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Passe die Forschungsfrage präzise auf kommunale Verwaltungsverfahren und die "
                "gewählte Forschungsmethode an.",
            ),
            (
                "human",
                "Methode:\n{method_json}\n\nRahmenbedingungen:\n{constraints_json}",
            ),
        ]
    )
    plan_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Erstelle einen vollständigen, durchführbaren ProjectPlan. Regeln:\n"
                "- Closed-WPs einschließlich WP-11 (Antrag) und WP-12 (Wartewoche) "
                "behalten action='keep' unverändert.\n"
                "- WP-05, WP-06, WP-07 müssen explizit mit action='cancel' oder 'update' "
                "(ohne Interview-Begriffe im Titel) vorkommen.\n"
                "- Kritischer Pfad <= {remaining_workdays} AT UND Gesamtaufwand <= "
                "{remaining_workdays} AT.\n"
                "- Pflichtphasen: methodology, data_collection_analysis, discussion, "
                "writing_submission.\n"
                "- Exakt 1 aktiver Abgabe-Milestone WP-10 (effort_days=0); "
                "sein festes Abgabedatum bleibt unverändert.",
            ),
            (
                "human",
                "Revision: {revision_count}/{max_revisions}\n"
                "Letzter Validierungsbericht:\n{validation_json}\n"
                "Menschliches Feedback: {human_feedback}\n\n"
                "Forschungsfrage:\n{rq_json}\n\nMethode:\n{method_json}\n\n"
                "Ist-Plan:\n{context_text}",
            ),
        ]
    )

    async def load_project_context(state: PlanningState) -> dict[str, Any]:
        if state.get("project_context"):
            return {"last_node": "load_project_context"}
        if mcp_client is None:
            raise RuntimeError("mcp_client is required when project_context is not cached.")
        context = await mcp_client.load_project_context(state["project_id"])
        return {
            "project_context": context.model_dump(mode="json"),
            "last_node": "load_project_context",
        }

    async def analyze_constraints(state: PlanningState) -> dict[str, Any]:
        context = ProjectContext.model_validate(state["project_context"])
        current_d = date.fromisoformat(
            state.get("current_date") or DEFAULT_SCENARIO_CURRENT_DATE.isoformat()
        )
        rem_days = int(state.get("remaining_workdays") or DEFAULT_REMAINING_WORKDAYS)
        deadline_d = compute_deadline_date(current_d, rem_days)
        pv = constraints_prompt.invoke(
            {
                "current_date": current_d.isoformat(),
                "deadline_date": deadline_d.isoformat(),
                "remaining_workdays": rem_days,
                "context_text": format_project_context_for_prompt(context),
            }
        )
        out = constraints_llm.invoke(pv)
        constraints = (
            out if isinstance(out, ConstraintsAnalysis) else ConstraintsAnalysis.model_validate(out)
        )
        return {
            "constraints_summary": constraints.model_dump(mode="json"),
            "last_node": "analyze_constraints",
        }

    async def select_method(state: PlanningState) -> dict[str, Any]:
        context = ProjectContext.model_validate(state["project_context"])
        forced = state.get("forced_method")
        pv = method_prompt.invoke(
            {
                "forced_method": forced or "(keine Vorgabe)",
                "human_feedback": state.get("human_feedback") or "",
                "constraints_json": json.dumps(
                    state.get("constraints_summary") or {}, ensure_ascii=False
                ),
                "context_text": format_project_context_for_prompt(context),
            }
        )
        out = method_llm.invoke(pv)
        method = (
            out
            if isinstance(out, AlternativeMethodChoice)
            else AlternativeMethodChoice.model_validate(out)
        )
        if forced and method.method_name.strip().lower() != forced.strip().lower():
            method = method.model_copy(update={"method_name": forced.strip()})
        return {
            "selected_method": method.model_dump(mode="json"),
            "last_node": "select_method",
        }

    async def adjust_research_question(state: PlanningState) -> dict[str, Any]:
        pv = rq_prompt.invoke(
            {
                "method_json": json.dumps(state.get("selected_method") or {}, ensure_ascii=False),
                "constraints_json": json.dumps(
                    state.get("constraints_summary") or {}, ensure_ascii=False
                ),
            }
        )
        out = rq_llm.invoke(pv)
        rq = (
            out
            if isinstance(out, AdjustedResearchQuestion)
            else AdjustedResearchQuestion.model_validate(out)
        )
        return {
            "adjusted_research_question": rq.model_dump(mode="json"),
            "last_node": "adjust_research_question",
        }

    async def generate_plan(state: PlanningState) -> dict[str, Any]:
        context = ProjectContext.model_validate(state["project_context"])
        rem_days = int(state.get("remaining_workdays") or DEFAULT_REMAINING_WORKDAYS)
        pv = plan_prompt.invoke(
            {
                "remaining_workdays": rem_days,
                "revision_count": int(state.get("revision_count") or 0),
                "max_revisions": int(state.get("max_revisions") or DEFAULT_MAX_REVISIONS),
                "validation_json": json.dumps(
                    state.get("validation_report") or {}, ensure_ascii=False
                ),
                "human_feedback": state.get("human_feedback") or "",
                "rq_json": json.dumps(
                    state.get("adjusted_research_question") or {}, ensure_ascii=False
                ),
                "method_json": json.dumps(state.get("selected_method") or {}, ensure_ascii=False),
                "context_text": format_project_context_for_prompt(context),
            }
        )
        out = plan_llm.invoke(pv)
        plan = out if isinstance(out, ProjectPlan) else ProjectPlan.model_validate(out)
        return {
            "current_plan": plan.model_dump(mode="json"),
            "last_node": "generate_plan",
        }

    async def validate_plan(state: PlanningState) -> dict[str, Any]:
        context = ProjectContext.model_validate(state["project_context"])
        plan = ProjectPlan.model_validate(state["current_plan"])
        current_d = date.fromisoformat(
            state.get("current_date") or DEFAULT_SCENARIO_CURRENT_DATE.isoformat()
        )
        rem_days = int(state.get("remaining_workdays") or DEFAULT_REMAINING_WORKDAYS)

        report = PlanValidator(current_date=current_d, remaining_workdays=rem_days).validate(
            plan, context
        )
        plan_hash = compute_plan_hash(plan)
        diff = compute_openproject_diff(plan, context, report)

        history_entry = {
            "revision": int(state.get("revision_count") or 0),
            "method": plan.selected_method.method_name,
            "is_valid": report.is_valid,
            "critical_path_days": report.critical_path_days,
            "total_effort_days": report.total_effort_days,
            "buffer_days": report.buffer_days,
            "issue_codes": [issue.code for issue in report.issues],
            "plan_hash": plan_hash,
        }
        return {
            "validation_report": report.model_dump(mode="json"),
            "plan_hash": plan_hash,
            "openproject_diff": diff,
            "revision_history": [history_entry],
            "last_node": "validate_plan",
        }

    async def prepare_revision(state: PlanningState) -> dict[str, Any]:
        next_revision = int(state.get("revision_count") or 0) + 1
        return {
            "revision_count": next_revision,
            "last_node": "prepare_revision",
        }

    async def human_escalation(state: PlanningState) -> dict[str, Any]:
        raw_decision = interrupt(
            {
                "type": "human_escalation",
                "revision_count": int(state.get("revision_count") or 0),
                "max_revisions": int(state.get("max_revisions") or DEFAULT_MAX_REVISIONS),
                "selected_method": state.get("selected_method") or {},
                "validation_report": state.get("validation_report") or {},
                "options": ["retry_with_guidance", "change_method", "abort"],
            }
        )
        decision = _normalize_decision(raw_decision, "abort")
        action = decision["action"]
        if action == "retry_with_guidance":
            return {
                "approval_status": "retry_with_guidance",
                "human_feedback": decision["feedback"],
                "revision_count": 0,
                "last_node": "human_escalation",
            }
        if action == "change_method":
            forced = decision["forced_method"]
            return {
                "approval_status": "change_method",
                "forced_method": str(forced).strip() if forced else None,
                "human_feedback": decision["feedback"],
                "revision_count": 0,
                "last_node": "human_escalation",
            }
        return {
            "approval_status": "abort",
            "human_feedback": decision["feedback"],
            "last_node": "human_escalation",
        }

    async def human_approval(state: PlanningState) -> dict[str, Any]:
        raw_decision = interrupt(
            {
                "type": "human_approval",
                "selected_method": state.get("selected_method") or {},
                "validation_report": state.get("validation_report") or {},
                "plan_hash": state.get("plan_hash") or "",
                "execution_mode": state.get("execution_mode") or "dry_run",
                "openproject_diff": state.get("openproject_diff") or [],
                "options": ["approve", "request_changes", "reject"],
            }
        )
        decision = _normalize_decision(raw_decision, "reject")
        action = decision["action"]
        if action == "approve":
            current_mode = cast(ExecutionMode, state.get("execution_mode") or "dry_run")
            requested_mode = decision.get("execution_mode")
            effective_mode: ExecutionMode = (
                cast(ExecutionMode, requested_mode)
                if requested_mode in {"dry_run", "live_write"} and current_mode != "dry_run"
                else current_mode
            )
            return {
                "approval_status": "approve",
                "execution_mode": effective_mode,
                "human_feedback": decision["feedback"],
                "last_node": "human_approval",
            }
        if action == "request_changes":
            return {
                "approval_status": "request_changes",
                "human_feedback": decision["feedback"],
                "last_node": "human_approval",
            }
        return {
            "approval_status": "reject",
            "human_feedback": decision["feedback"],
            "last_node": "human_approval",
        }

    async def apply_to_openproject(state: PlanningState) -> dict[str, Any]:
        execution_mode = str(state.get("execution_mode") or "dry_run")
        approval_status = str(state.get("approval_status") or "pending")
        thread_id = str(state.get("thread_id") or "default")
        plan_hash = str(state.get("plan_hash") or "")
        diff_entries = state.get("openproject_diff") or []

        # Level 1: dry_run guarantees zero OpenProject writes
        if execution_mode == "dry_run":
            return {
                "applied_changes_summary": {
                    "mode": "dry_run",
                    "plan_hash": plan_hash,
                    "created": 0,
                    "updated": 0,
                    "canceled": 0,
                    "skipped": len(diff_entries),
                    "reason": "dry_run_no_writes",
                },
                "last_node": "apply_to_openproject",
            }

        # Level 2: Mandatory approval & live_write gate
        assert_write_allowed(execution_mode, approval_status)

        # Level 3: Plan-level SQLite idempotency check
        if side_effect_guard.has_applied_plan(thread_id, plan_hash):
            return {
                "applied_changes_summary": {
                    "mode": "live_write",
                    "plan_hash": plan_hash,
                    "created": 0,
                    "updated": 0,
                    "canceled": 0,
                    "skipped": len(diff_entries),
                    "reason": "plan_already_applied",
                },
                "last_node": "apply_to_openproject",
            }

        if mcp_client is None:
            raise RuntimeError("mcp_client is required for live_write mode.")

        context = ProjectContext.model_validate(state["project_context"])
        plan = ProjectPlan.model_validate(state["current_plan"])
        report = PlanValidator(
            current_date=date.fromisoformat(
                state.get("current_date") or DEFAULT_SCENARIO_CURRENT_DATE.isoformat()
            ),
            remaining_workdays=int(state.get("remaining_workdays") or DEFAULT_REMAINING_WORKDAYS),
        ).validate(plan, context)
        hours_per_day = float(state.get("hours_per_workday") or DEFAULT_HOURS_PER_WORKDAY)

        existing_markers: set[tuple[str, str]] = set()
        for existing_wp in context.work_packages:
            marker = extract_marker(existing_wp.description)
            if marker is not None:
                existing_markers.add(marker)

        created_count = 0
        updated_count = 0
        canceled_count = 0
        skipped_count = 0

        for wp in plan.work_packages:
            if wp.action == "keep":
                continue

            idem_key = build_idempotency_key(thread_id, plan_hash, wp.action, wp.ref_id)
            if side_effect_guard.is_mutation_applied(idem_key):
                skipped_count += 1
                continue

            scheduled = report.calculated_schedule.get(wp.ref_id)
            start_d = scheduled.start_date if scheduled else None
            due_d = scheduled.due_date if scheduled else None
            effort_h = round(wp.effort_days * hours_per_day, 2)

            if wp.action == "create":
                if (wp.ref_id, short_plan_hash(plan_hash)) in existing_markers:
                    skipped_count += 1
                    continue
                marked_desc = append_marker_to_description(wp.description, wp.ref_id, plan_hash)
                created_res = await mcp_client.create_work_package(
                    state["project_id"],
                    f"[{wp.ref_id}] {wp.title}" if wp.ref_id not in wp.title else wp.title,
                    description=marked_desc,
                    work_package_type=wp.work_package_type,
                    estimated_hours=effort_h,
                    start_date=start_d,
                    due_date=due_d,
                )
                op_id_raw = created_res.get("id")
                op_id = int(op_id_raw) if isinstance(op_id_raw, int) else None
                side_effect_guard.record_mutation(
                    thread_id=thread_id,
                    plan_hash=plan_hash,
                    action="create",
                    ref_id=wp.ref_id,
                    openproject_id=op_id,
                    idempotency_key=idem_key,
                )
                created_count += 1

            elif wp.action == "update":
                if wp.openproject_id is None:
                    skipped_count += 1
                    continue
                await mcp_client.update_work_package(
                    wp.openproject_id,
                    project_id=state["project_id"],
                    subject=wp.title,
                    description=wp.description,
                    estimated_hours=effort_h,
                    start_date=start_d,
                    due_date=due_d,
                )
                side_effect_guard.record_mutation(
                    thread_id=thread_id,
                    plan_hash=plan_hash,
                    action="update",
                    ref_id=wp.ref_id,
                    openproject_id=wp.openproject_id,
                    idempotency_key=idem_key,
                )
                updated_count += 1

            elif wp.action == "cancel":
                if wp.openproject_id is None:
                    skipped_count += 1
                    continue
                await mcp_client.update_work_package(
                    wp.openproject_id,
                    project_id=state["project_id"],
                    status="Rejected",
                    description=wp.description or "Storniert im Zuge der Umplanung.",
                )
                side_effect_guard.record_mutation(
                    thread_id=thread_id,
                    plan_hash=plan_hash,
                    action="cancel",
                    ref_id=wp.ref_id,
                    openproject_id=wp.openproject_id,
                    idempotency_key=idem_key,
                )
                canceled_count += 1

        return {
            "applied_changes_summary": {
                "mode": "live_write",
                "plan_hash": plan_hash,
                "created": created_count,
                "updated": updated_count,
                "canceled": canceled_count,
                "skipped": skipped_count,
            },
            "last_node": "apply_to_openproject",
        }

    def _route_after_validate(state: PlanningState) -> str:
        report = state.get("validation_report") or {}
        if bool(report.get("is_valid")):
            return "human_approval"
        rev = int(state.get("revision_count") or 0)
        max_rev = int(state.get("max_revisions") or DEFAULT_MAX_REVISIONS)
        if rev < max_rev:
            return "prepare_revision"
        return "human_escalation"

    def _route_after_escalation(state: PlanningState) -> str:
        status = str(state.get("approval_status") or "abort")
        if status == "retry_with_guidance":
            return "generate_plan"
        if status == "change_method":
            return "select_method"
        return str(END)

    def _route_after_approval(state: PlanningState) -> str:
        status = str(state.get("approval_status") or "reject")
        if status == "approve":
            return "apply_to_openproject"
        if status == "request_changes":
            return "generate_plan"
        return str(END)

    builder: StateGraph[PlanningState] = StateGraph(PlanningState)
    builder.add_node("load_project_context", load_project_context)
    builder.add_node("analyze_constraints", analyze_constraints)
    builder.add_node("select_method", select_method)
    builder.add_node("adjust_research_question", adjust_research_question)
    builder.add_node("generate_plan", generate_plan)
    builder.add_node("validate_plan", validate_plan)
    builder.add_node("prepare_revision", prepare_revision)
    builder.add_node("human_escalation", human_escalation)
    builder.add_node("human_approval", human_approval)
    builder.add_node("apply_to_openproject", apply_to_openproject)

    builder.add_edge(START, "load_project_context")
    builder.add_edge("load_project_context", "analyze_constraints")
    builder.add_edge("analyze_constraints", "select_method")
    builder.add_edge("select_method", "adjust_research_question")
    builder.add_edge("adjust_research_question", "generate_plan")
    builder.add_edge("generate_plan", "validate_plan")
    builder.add_conditional_edges(
        "validate_plan",
        _route_after_validate,
        {
            "human_approval": "human_approval",
            "prepare_revision": "prepare_revision",
            "human_escalation": "human_escalation",
        },
    )
    builder.add_edge("prepare_revision", "generate_plan")
    builder.add_conditional_edges(
        "human_escalation",
        _route_after_escalation,
        {
            "generate_plan": "generate_plan",
            "select_method": "select_method",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "human_approval",
        _route_after_approval,
        {
            "apply_to_openproject": "apply_to_openproject",
            "generate_plan": "generate_plan",
            END: END,
        },
    )
    builder.add_edge("apply_to_openproject", END)

    return builder.compile(checkpointer=checkpointer)


def _extract_interrupt_payload(state_snapshot: Any) -> dict[str, Any] | None:
    tasks = getattr(state_snapshot, "tasks", None) or ()
    for task in tasks:
        interrupts = getattr(task, "interrupts", None) or ()
        if interrupts:
            val = getattr(interrupts[0], "value", None)
            if isinstance(val, dict):
                return dict(val)
            return {"value": val}
    return None


async def snapshot_from_graph(
    graph: Any,
    config: dict[str, Any],
    thread_id: str,
) -> PlanningRunSnapshot:
    """Build a serializable PlanningRunSnapshot from the current LangGraph checkpoint."""
    state_snapshot = await graph.aget_state(config)
    next_nodes = list(getattr(state_snapshot, "next", None) or ())
    interrupt_payload = _extract_interrupt_payload(state_snapshot)
    cfg = getattr(state_snapshot, "config", None) or {}
    checkpoint_id = (cfg.get("configurable") or {}).get("checkpoint_id")
    values = dict(getattr(state_snapshot, "values", None) or {})
    status: Literal["interrupted", "completed"] = (
        "interrupted" if (next_nodes or interrupt_payload is not None) else "completed"
    )
    return PlanningRunSnapshot(
        thread_id=thread_id,
        checkpoint_id=str(checkpoint_id) if checkpoint_id else None,
        status=status,
        next_nodes=[str(node) for node in next_nodes],
        interrupt_payload=interrupt_payload,
        state=values,
    )


def _resolve_llms(
    client_settings: ClientSettings,
    *,
    constraints_llm: Runnable[Any, Any] | None = None,
    method_llm: Runnable[Any, Any] | None = None,
    rq_llm: Runnable[Any, Any] | None = None,
    plan_llm: Runnable[Any, Any] | None = None,
) -> tuple[Runnable[Any, Any], Runnable[Any, Any], Runnable[Any, Any], Runnable[Any, Any]]:
    return (
        constraints_llm or create_structured_chat_model(client_settings, ConstraintsAnalysis),
        method_llm or create_structured_chat_model(client_settings, AlternativeMethodChoice),
        rq_llm or create_structured_chat_model(client_settings, AdjustedResearchQuestion),
        plan_llm or create_structured_chat_model(client_settings, ProjectPlan),
    )


async def start_planning_run(
    mcp_client: OpenProjectMCPClient | None,
    project_id: int | str,
    client_settings: ClientSettings,
    *,
    thread_id: str,
    execution_mode: ExecutionMode = "dry_run",
    current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
    remaining_workdays: int = DEFAULT_REMAINING_WORKDAYS,
    hours_per_workday: float = DEFAULT_HOURS_PER_WORKDAY,
    max_revisions: int = DEFAULT_MAX_REVISIONS,
    forced_method: str | None = None,
    initial_context: ProjectContext | None = None,
    checkpoints_db_path: Path | None = None,
    side_effects_db_path: Path | None = None,
    constraints_llm: Runnable[Any, Any] | None = None,
    method_llm: Runnable[Any, Any] | None = None,
    rq_llm: Runnable[Any, Any] | None = None,
    plan_llm: Runnable[Any, Any] | None = None,
) -> PlanningRunSnapshot:
    """Start a new stateful Task 2B LangGraph run persisted in SQLite."""
    ckpt_path = checkpoints_db_path or client_settings.checkpoints_db_path
    ckpt_path.parent.mkdir(parents=True, exist_ok=True)
    guard = SideEffectGuard(side_effects_db_path or client_settings.side_effects_db_path)

    c_llm, m_llm, r_llm, p_llm = _resolve_llms(
        client_settings,
        constraints_llm=constraints_llm,
        method_llm=method_llm,
        rq_llm=rq_llm,
        plan_llm=plan_llm,
    )

    initial_state: PlanningState = {
        "thread_id": thread_id,
        "project_id": project_id,
        "current_date": current_date.isoformat(),
        "remaining_workdays": remaining_workdays,
        "hours_per_workday": hours_per_workday,
        "forced_method": forced_method,
        "revision_count": 0,
        "max_revisions": max_revisions,
        "revision_history": [],
        "human_feedback": "",
        "approval_status": "pending",
        "execution_mode": execution_mode,
        "applied_changes_summary": {},
    }
    if initial_context is not None:
        initial_state["project_context"] = initial_context.model_dump(mode="json")

    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    async with AsyncSqliteSaver.from_conn_string(str(ckpt_path)) as checkpointer:
        graph = build_planning_graph(
            checkpointer,
            mcp_client,
            guard,
            constraints_llm=c_llm,
            method_llm=m_llm,
            rq_llm=r_llm,
            plan_llm=p_llm,
        )
        await graph.ainvoke(initial_state, config=config)
        return await snapshot_from_graph(graph, config, thread_id)


async def resume_planning_run(
    mcp_client: OpenProjectMCPClient | None,
    client_settings: ClientSettings,
    *,
    thread_id: str,
    decision: dict[str, Any],
    checkpoints_db_path: Path | None = None,
    side_effects_db_path: Path | None = None,
    constraints_llm: Runnable[Any, Any] | None = None,
    method_llm: Runnable[Any, Any] | None = None,
    rq_llm: Runnable[Any, Any] | None = None,
    plan_llm: Runnable[Any, Any] | None = None,
) -> PlanningRunSnapshot:
    """Resume an interrupted Task 2B LangGraph run from SQLite checkpoints."""
    ckpt_path = checkpoints_db_path or client_settings.checkpoints_db_path
    guard = SideEffectGuard(side_effects_db_path or client_settings.side_effects_db_path)

    c_llm, m_llm, r_llm, p_llm = _resolve_llms(
        client_settings,
        constraints_llm=constraints_llm,
        method_llm=method_llm,
        rq_llm=rq_llm,
        plan_llm=plan_llm,
    )

    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    async with AsyncSqliteSaver.from_conn_string(str(ckpt_path)) as checkpointer:
        graph = build_planning_graph(
            checkpointer,
            mcp_client,
            guard,
            constraints_llm=c_llm,
            method_llm=m_llm,
            rq_llm=r_llm,
            plan_llm=p_llm,
        )
        await graph.ainvoke(Command(resume=decision), config=config)
        return await snapshot_from_graph(graph, config, thread_id)


def _dummy_unused_import_guard(_wp: PlannedWorkPackage) -> None:  # pragma: no cover
    del _wp
