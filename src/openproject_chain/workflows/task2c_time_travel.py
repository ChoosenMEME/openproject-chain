"""Task 2C: Checkpoint history, dry-run Replay, Fork, and 8-criteria comparison."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel, Field

from openproject_chain.clients.llm_factory import create_structured_chat_model
from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.domain.side_effect_guard import SideEffectGuard, compute_plan_hash
from openproject_chain.schemas.planning import PlanValidationReport, ProjectPlan
from openproject_chain.workflows.task2b_langgraph import (
    PlanningRunSnapshot,
    _resolve_llms,
    build_planning_graph,
    snapshot_from_graph,
)


class CheckpointSummary(BaseModel):
    """Tabular summary of a single persisted LangGraph checkpoint."""

    checkpoint_id: str
    parent_checkpoint_id: str | None = None
    thread_id: str
    step: int | None = None
    next_nodes: list[str] = Field(default_factory=list)
    last_node: str = ""
    revision_count: int = 0
    selected_method_name: str = ""
    is_valid: bool | None = None
    total_effort_days: float | None = None
    buffer_days: float | None = None
    execution_mode: str = "dry_run"
    created_at: str | None = None


class ReplayComparison(BaseModel):
    """Comparison between original run state and dry-run checkpoint replay."""

    thread_id: str
    source_checkpoint_id: str
    original_plan_hash: str = ""
    replayed_plan_hash: str = ""
    original_method: str = ""
    replayed_method: str = ""
    original_effort_days: float | None = None
    replayed_effort_days: float | None = None
    original_buffer_days: float | None = None
    replayed_buffer_days: float | None = None
    plans_match: bool = False
    replayed_snapshot: PlanningRunSnapshot


class ForkResult(BaseModel):
    """Result of forking a checkpoint with an alternative research method."""

    thread_id: str
    source_checkpoint_id: str
    forked_checkpoint_id: str | None = None
    forced_method: str
    snapshot: PlanningRunSnapshot


class ScientificSuitabilityEvaluation(BaseModel):
    """Structured LLM assessment for Criterion 7 (scientific suitability)."""

    plan_a_assessment: str = Field(min_length=1)
    plan_b_assessment: str = Field(min_length=1)
    recommendation: str = Field(min_length=1)


class ComparisonCriterionRow(BaseModel):
    """Single row of the 8-criteria comparison table."""

    criterion: str
    plan_a: str
    plan_b: str


class EightCriteriaComparison(BaseModel):
    """Complete 8-criteria comparison between two planning branches."""

    plan_a_label: str = "Original"
    plan_b_label: str = "Fork"
    plan_a_hash: str
    plan_b_hash: str
    rows: list[ComparisonCriterionRow]
    recommendation: str


async def list_checkpoints(
    checkpoints_db_path: Path,
    thread_id: str,
    *,
    client_settings: ClientSettings | None = None,
    side_effects_db_path: Path | None = None,
) -> list[CheckpointSummary]:
    """List persisted LangGraph checkpoints for a thread_id (newest first)."""
    if not checkpoints_db_path.is_file():
        return []

    settings = client_settings or ClientSettings()
    guard = SideEffectGuard(side_effects_db_path or settings.side_effects_db_path)

    # Dummy LLMs are never invoked when only reading state history
    async with AsyncSqliteSaver.from_conn_string(str(checkpoints_db_path)) as checkpointer:
        c_llm = create_structured_chat_model(settings, BaseModel) if settings.llm_api_key else None
        noop: Any = c_llm or (lambda x: x)
        graph = build_planning_graph(
            checkpointer,
            None,
            guard,
            constraints_llm=noop,
            method_llm=noop,
            rq_llm=noop,
            plan_llm=noop,
        )
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
        summaries: list[CheckpointSummary] = []
        async for state_snap in graph.aget_state_history(config):
            cfg = getattr(state_snap, "config", None) or {}
            ckpt_id = str((cfg.get("configurable") or {}).get("checkpoint_id") or "")
            parent_cfg = getattr(state_snap, "parent_config", None) or {}
            parent_id = (parent_cfg.get("configurable") or {}).get("checkpoint_id")
            metadata = getattr(state_snap, "metadata", None) or {}
            values = dict(getattr(state_snap, "values", None) or {})
            method_dict = values.get("selected_method") or {}
            report_dict = values.get("validation_report") or {}

            summaries.append(
                CheckpointSummary(
                    checkpoint_id=ckpt_id,
                    parent_checkpoint_id=str(parent_id) if parent_id else None,
                    thread_id=thread_id,
                    step=metadata.get("step") if isinstance(metadata.get("step"), int) else None,
                    next_nodes=[str(n) for n in (getattr(state_snap, "next", None) or ())],
                    last_node=str(values.get("last_node") or ""),
                    revision_count=int(values.get("revision_count") or 0),
                    selected_method_name=str(method_dict.get("method_name") or ""),
                    is_valid=(bool(report_dict["is_valid"]) if "is_valid" in report_dict else None),
                    total_effort_days=report_dict.get("total_effort_days"),
                    buffer_days=report_dict.get("buffer_days"),
                    execution_mode=str(values.get("execution_mode") or "dry_run"),
                    created_at=getattr(state_snap, "created_at", None),
                )
            )
        return summaries


async def replay_from_checkpoint(
    checkpoints_db_path: Path,
    thread_id: str,
    checkpoint_id: str,
    client_settings: ClientSettings,
    *,
    mcp_client: OpenProjectMCPClient | None = None,
    side_effects_db_path: Path | None = None,
    constraints_llm: Runnable[Any, Any] | None = None,
    method_llm: Runnable[Any, Any] | None = None,
    rq_llm: Runnable[Any, Any] | None = None,
    plan_llm: Runnable[Any, Any] | None = None,
) -> ReplayComparison:
    """Replay from a historical checkpoint with forced execution_mode='dry_run'."""
    guard = SideEffectGuard(side_effects_db_path or client_settings.side_effects_db_path)
    c_llm, m_llm, r_llm, p_llm = _resolve_llms(
        client_settings,
        constraints_llm=constraints_llm,
        method_llm=method_llm,
        rq_llm=rq_llm,
        plan_llm=plan_llm,
    )

    async with AsyncSqliteSaver.from_conn_string(str(checkpoints_db_path)) as checkpointer:
        graph = build_planning_graph(
            checkpointer,
            mcp_client,
            guard,
            constraints_llm=c_llm,
            method_llm=m_llm,
            rq_llm=r_llm,
            plan_llm=p_llm,
        )
        latest_state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
        orig_values = dict(getattr(latest_state, "values", None) or {})
        orig_report = orig_values.get("validation_report") or {}
        orig_method = (orig_values.get("selected_method") or {}).get("method_name") or ""
        orig_hash = str(orig_values.get("plan_hash") or "")

        target_config: dict[str, Any] = {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": "",
                "checkpoint_id": checkpoint_id,
            }
        }
        target_snap = await graph.aget_state(target_config)
        target_values = dict(getattr(target_snap, "values", None) or {})
        as_node = target_values.get("last_node") or None
        replay_config = await graph.aupdate_state(
            target_config,
            values={
                "execution_mode": "dry_run",
                "applied_changes_summary": {},
            },
            as_node=str(as_node) if as_node else None,
        )
        await graph.ainvoke(None, config=replay_config)
        replayed_snap = await snapshot_from_graph(
            graph, {"configurable": {"thread_id": thread_id}}, thread_id
        )

    rep_values = replayed_snap.state
    rep_report = rep_values.get("validation_report") or {}
    rep_method = (rep_values.get("selected_method") or {}).get("method_name") or ""
    rep_hash = str(rep_values.get("plan_hash") or "")

    return ReplayComparison(
        thread_id=thread_id,
        source_checkpoint_id=checkpoint_id,
        original_plan_hash=orig_hash,
        replayed_plan_hash=rep_hash,
        original_method=str(orig_method),
        replayed_method=str(rep_method),
        original_effort_days=orig_report.get("total_effort_days"),
        replayed_effort_days=rep_report.get("total_effort_days"),
        original_buffer_days=orig_report.get("buffer_days"),
        replayed_buffer_days=rep_report.get("buffer_days"),
        plans_match=bool(orig_hash and rep_hash and orig_hash == rep_hash),
        replayed_snapshot=replayed_snap,
    )


async def fork_with_alternative_method(
    checkpoints_db_path: Path,
    thread_id: str,
    new_method: str,
    client_settings: ClientSettings,
    *,
    checkpoint_id: str | None = None,
    mcp_client: OpenProjectMCPClient | None = None,
    side_effects_db_path: Path | None = None,
    constraints_llm: Runnable[Any, Any] | None = None,
    method_llm: Runnable[Any, Any] | None = None,
    rq_llm: Runnable[Any, Any] | None = None,
    plan_llm: Runnable[Any, Any] | None = None,
) -> ForkResult:
    """Fork before select_method via aupdate_state(..., as_node='analyze_constraints')."""
    guard = SideEffectGuard(side_effects_db_path or client_settings.side_effects_db_path)
    c_llm, m_llm, r_llm, p_llm = _resolve_llms(
        client_settings,
        constraints_llm=constraints_llm,
        method_llm=method_llm,
        rq_llm=rq_llm,
        plan_llm=plan_llm,
    )

    async with AsyncSqliteSaver.from_conn_string(str(checkpoints_db_path)) as checkpointer:
        graph = build_planning_graph(
            checkpointer,
            mcp_client,
            guard,
            constraints_llm=c_llm,
            method_llm=m_llm,
            rq_llm=r_llm,
            plan_llm=p_llm,
        )

        source_ckpt = checkpoint_id
        if source_ckpt is None:
            async for snap in graph.aget_state_history({"configurable": {"thread_id": thread_id}}):
                values = dict(getattr(snap, "values", None) or {})
                if values.get("last_node") == "analyze_constraints":
                    cfg = getattr(snap, "config", None) or {}
                    source_ckpt = str((cfg.get("configurable") or {}).get("checkpoint_id") or "")
                    break
        if not source_ckpt:
            raise LookupError(
                f"No 'analyze_constraints' checkpoint found for thread_id={thread_id!r}."
            )

        target_config: dict[str, Any] = {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": "",
                "checkpoint_id": source_ckpt,
            }
        }
        fork_config = await graph.aupdate_state(
            target_config,
            values={
                "forced_method": new_method.strip(),
                "execution_mode": "dry_run",
                "revision_count": 0,
                "approval_status": "pending",
                "human_feedback": "",
                "validation_report": {},
                "applied_changes_summary": {},
            },
            as_node="analyze_constraints",
        )
        await graph.ainvoke(None, config=fork_config)
        fork_snap = await snapshot_from_graph(
            graph, {"configurable": {"thread_id": thread_id}}, thread_id
        )

    return ForkResult(
        thread_id=thread_id,
        source_checkpoint_id=source_ckpt,
        forked_checkpoint_id=fork_snap.checkpoint_id,
        forced_method=new_method.strip(),
        snapshot=fork_snap,
    )


def compare_plans_eight_criteria(
    plan_a: ProjectPlan,
    report_a: PlanValidationReport,
    plan_b: ProjectPlan,
    report_b: PlanValidationReport,
    *,
    plan_a_label: str = "Original",
    plan_b_label: str = "Fork",
    evaluator_llm: Runnable[Any, Any] | None = None,
    client_settings: ClientSettings | None = None,
) -> EightCriteriaComparison:
    """Compare two plans across all 8 required criteria from Section 5.6."""
    active_a = [wp for wp in plan_a.work_packages if wp.action != "cancel"]
    active_b = [wp for wp in plan_b.work_packages if wp.action != "cancel"]
    created_a = sum(1 for wp in plan_a.work_packages if wp.action == "create")
    created_b = sum(1 for wp in plan_b.work_packages if wp.action == "create")
    canceled_a = sum(1 for wp in plan_a.work_packages if wp.action == "cancel")
    canceled_b = sum(1 for wp in plan_b.work_packages if wp.action == "cancel")

    suitability_a = "Methodisch konsistent und unter Restlaufzeit durchführbar."
    suitability_b = "Methodisch konsistent und unter Restlaufzeit durchführbar."
    recommendation = (
        f"{plan_a_label} und {plan_b_label} erfüllen die formalen Zeit- und Phasenregeln."
    )

    llm = evaluator_llm
    if llm is None and client_settings is not None and client_settings.llm_api_key.strip():
        llm = create_structured_chat_model(client_settings, ScientificSuitabilityEvaluation)

    if llm is not None:
        eval_prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "Bewerte zwei alternative Forschungspläne einer Bachelorarbeit "
                    "hinsichtlich ihrer wissenschaftlichen Eignung (Reliabilität, Validität, "
                    "Machbarkeit in 30 AT).",
                ),
                (
                    "human",
                    "Plan A ({label_a}): Methode={method_a} | Frage={rq_a} | Quelle={src_a}\n"
                    "Plan B ({label_b}): Methode={method_b} | Frage={rq_b} | Quelle={src_b}",
                ),
            ]
        )
        pv = eval_prompt.invoke(
            {
                "label_a": plan_a_label,
                "method_a": plan_a.selected_method.method_name,
                "rq_a": plan_a.adjusted_research_question,
                "src_a": plan_a.selected_method.data_source,
                "label_b": plan_b_label,
                "method_b": plan_b.selected_method.method_name,
                "rq_b": plan_b.adjusted_research_question,
                "src_b": plan_b.selected_method.data_source,
            }
        )
        eval_out = llm.invoke(pv)
        parsed = (
            eval_out
            if isinstance(eval_out, ScientificSuitabilityEvaluation)
            else ScientificSuitabilityEvaluation.model_validate(eval_out)
        )
        suitability_a = parsed.plan_a_assessment
        suitability_b = parsed.plan_b_assessment
        recommendation = parsed.recommendation

    risks_a = "; ".join(plan_a.selected_method.risks) or "Keine expliziten Risiken benannt"
    risks_b = "; ".join(plan_b.selected_method.risks) or "Keine expliziten Risiken benannt"

    rows = [
        ComparisonCriterionRow(
            criterion="Forschungsmethode",
            plan_a=plan_a.selected_method.method_name,
            plan_b=plan_b.selected_method.method_name,
        ),
        ComparisonCriterionRow(
            criterion="Forschungsfrage",
            plan_a=plan_a.adjusted_research_question,
            plan_b=plan_b.adjusted_research_question,
        ),
        ComparisonCriterionRow(
            criterion="Datengrundlage",
            plan_a=plan_a.selected_method.data_source,
            plan_b=plan_b.selected_method.data_source,
        ),
        ComparisonCriterionRow(
            criterion="Arbeitspakete",
            plan_a=f"{len(active_a)} aktiv (+{created_a} neu, -{canceled_a} storniert)",
            plan_b=f"{len(active_b)} aktiv (+{created_b} neu, -{canceled_b} storniert)",
        ),
        ComparisonCriterionRow(
            criterion="Arbeitsaufwand",
            plan_a=(
                f"{report_a.total_effort_days:.1f} AT (CP: {report_a.critical_path_days:.1f} AT)"
            ),
            plan_b=(
                f"{report_b.total_effort_days:.1f} AT (CP: {report_b.critical_path_days:.1f} AT)"
            ),
        ),
        ComparisonCriterionRow(
            criterion="Zeitlicher Puffer",
            plan_a=f"{report_a.buffer_days:.1f} AT (Frist {report_a.deadline_date.isoformat()})",
            plan_b=f"{report_b.buffer_days:.1f} AT (Frist {report_b.deadline_date.isoformat()})",
        ),
        ComparisonCriterionRow(
            criterion="Wissenschaftliche Eignung",
            plan_a=suitability_a,
            plan_b=suitability_b,
        ),
        ComparisonCriterionRow(
            criterion="Fachliche Risiken",
            plan_a=risks_a,
            plan_b=risks_b,
        ),
    ]

    return EightCriteriaComparison(
        plan_a_label=plan_a_label,
        plan_b_label=plan_b_label,
        plan_a_hash=compute_plan_hash(plan_a),
        plan_b_hash=compute_plan_hash(plan_b),
        rows=rows,
        recommendation=recommendation,
    )
