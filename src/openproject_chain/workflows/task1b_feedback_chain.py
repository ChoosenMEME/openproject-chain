"""Task 1B: Structured feedback analysis via LCEL RunnableSequence and domain validation."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field

from openproject_chain.clients.llm_factory import create_structured_chat_model
from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.domain.feedback_validator import DomainFeedbackValidator
from openproject_chain.schemas.feedback import (
    FeedbackAnalysisResult,
    FeedbackValidationReport,
    ProjectContext,
)
from openproject_chain.workflows.artifacts import save_run_artifact
from openproject_chain.workflows.task1a_mcp_agent import Task1AResult

FEEDBACK_SYSTEM_PROMPT = (
    "Du bist ein präziser Projektmanagement-Analyst. Analysiere alle Arbeitspakete und "
    "Betreuerkommentare des OpenProject-Projekts und überführe jeden Kommentar in ein "
    "strukturiertes ChangeProposal.\n"
    "- action='update': benötigt target_work_package_id und estimated_effort_hours > 0.0\n"
    "- action='create': target_work_package_id muss null sein, estimated_effort_hours > 0.0\n"
    "- action='ignore': estimated_effort_hours muss 0.0 sein (z. B. bei Lob oder bereits "
    "abgeschlossenen Arbeitspaketen, die nicht mehr geändert werden dürfen)."
)


class Task1BResult(BaseModel):
    """Structured result and persisted artifact schema for Task 1B."""

    task_id: Literal["1B"] = "1B"
    project_id: int | str
    context: ProjectContext
    analysis: FeedbackAnalysisResult
    validation_report: FeedbackValidationReport
    duration_sec: float = 0.0
    created_at: str
    artifact_path: str | None = None


class Task1Comparison(BaseModel):
    """Side-by-side comparison metrics between Task 1A (free text) and Task 1B (structured)."""

    task1a_artifact: str | None = None
    task1b_artifact: str | None = None
    task1a_duration_sec: float
    task1b_duration_sec: float
    task1a_tool_calls: int
    task1a_total_tokens: int
    task1a_raw_chars: int
    task1b_proposal_count: int
    task1b_actions_breakdown: dict[str, int] = Field(default_factory=dict)
    task1b_proposed_effort_hours: float
    task1b_is_valid: bool
    task1b_error_count: int
    task1b_warning_count: int


def format_project_context_for_prompt(context: ProjectContext) -> str:
    """Format ProjectContext deterministically for LLM prompts."""
    wp_lines = [
        f"- ID {wp.id} ({wp.ref_id or 'ohne Ref'}): {wp.title} | Status={wp.status} "
        f"(closed={wp.is_closed}) | Typ={wp.work_package_type} | Aufwand={wp.estimated_hours}h"
        for wp in context.work_packages
    ]
    comment_lines = [
        f"- Comment-ID {c.id} auf WP-ID {c.work_package_id} ({c.author or 'Betreuer'}): {c.body}"
        for c in context.comments
    ]
    wps_block = "\n".join(wp_lines) if wp_lines else "(keine Arbeitspakete)"
    comments_block = "\n".join(comment_lines) if comment_lines else "(keine Kommentare)"
    return (
        f"Projekt: {context.project_name or context.project_id} (ID: {context.project_id})\n\n"
        f"Arbeitspakete:\n{wps_block}\n\n"
        f"Kommentare:\n{comments_block}"
    )


def build_feedback_chain(
    fetch_context_fn: Callable[[dict[str, Any]], ProjectContext],
    structured_llm: Runnable[Any, Any],
    *,
    remaining_budget_hours: float = 240.0,
) -> Runnable[dict[str, Any], Task1BResult]:
    """Build the reusable Task 1B LCEL RunnableSequence."""
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", FEEDBACK_SYSTEM_PROMPT),
            (
                "human",
                "Analysiere das folgende Projekt und liefere exakt das strukturierte Schema:\n\n"
                "{context_text}",
            ),
        ]
    )
    validator = DomainFeedbackValidator(remaining_budget_hours=remaining_budget_hours)

    def _fetch(payload: dict[str, Any]) -> dict[str, Any]:
        context = fetch_context_fn(payload)
        return {
            **payload,
            "context": context,
            "context_text": format_project_context_for_prompt(context),
        }

    def _run_llm(state: dict[str, Any]) -> dict[str, Any]:
        prompt_value = prompt.invoke({"context_text": state["context_text"]})
        analysis = structured_llm.invoke(prompt_value)
        if not isinstance(analysis, FeedbackAnalysisResult):
            analysis = FeedbackAnalysisResult.model_validate(analysis)
        return {
            **state,
            "analysis": analysis,
        }

    def _validate(state: dict[str, Any]) -> Task1BResult:
        context: ProjectContext = state["context"]
        analysis: FeedbackAnalysisResult = state["analysis"]
        report = validator.validate(analysis, context)
        return Task1BResult(
            project_id=context.project_id,
            context=context,
            analysis=analysis,
            validation_report=report,
            duration_sec=0.0,
            created_at=datetime.now(UTC).isoformat(),
        )

    fetch_context_runnable: Runnable[dict[str, Any], dict[str, Any]] = RunnableLambda(_fetch)
    llm_runnable: Runnable[dict[str, Any], dict[str, Any]] = RunnableLambda(_run_llm)
    domain_validator_runnable: Runnable[dict[str, Any], Task1BResult] = RunnableLambda(_validate)

    return fetch_context_runnable | llm_runnable | domain_validator_runnable


async def run_task1b(
    mcp_client: OpenProjectMCPClient,
    project_id: int | str,
    client_settings: ClientSettings,
    *,
    structured_llm: Runnable[Any, Any] | None = None,
    remaining_budget_hours: float = 240.0,
    save_artifact: bool = True,
) -> Task1BResult:
    """Load project context via MCP and execute the Task 1B LCEL feedback chain."""
    started = time.perf_counter()
    context = await mcp_client.load_project_context(project_id)
    llm_runnable = (
        structured_llm
        if structured_llm is not None
        else create_structured_chat_model(client_settings, FeedbackAnalysisResult)
    )
    chain = build_feedback_chain(
        lambda _payload: context,
        llm_runnable,
        remaining_budget_hours=remaining_budget_hours,
    )
    result = chain.invoke({"project_id": project_id})
    result.duration_sec = round(time.perf_counter() - started, 4)

    if save_artifact:
        artifact_path = save_run_artifact(client_settings.runs_dir, "task1b", result)
        result.artifact_path = str(artifact_path)

    return result


def compare_task1a_task1b(res_1a: Task1AResult, res_1b: Task1BResult) -> Task1Comparison:
    """Compute side-by-side comparison metrics for Task 1A vs. Task 1B."""
    breakdown: dict[str, int] = {"create": 0, "update": 0, "ignore": 0}
    for proposal in res_1b.analysis.proposals:
        breakdown[proposal.action] = breakdown.get(proposal.action, 0) + 1

    error_count = sum(1 for i in res_1b.validation_report.issues if i.severity == "error")
    warning_count = sum(1 for i in res_1b.validation_report.issues if i.severity == "warning")

    return Task1Comparison(
        task1a_artifact=res_1a.artifact_path,
        task1b_artifact=res_1b.artifact_path,
        task1a_duration_sec=res_1a.duration_sec,
        task1b_duration_sec=res_1b.duration_sec,
        task1a_tool_calls=len(res_1a.tool_calls_log),
        task1a_total_tokens=res_1a.token_usage.total_tokens,
        task1a_raw_chars=len(res_1a.raw_text),
        task1b_proposal_count=len(res_1b.analysis.proposals),
        task1b_actions_breakdown=breakdown,
        task1b_proposed_effort_hours=res_1b.analysis.total_proposed_effort_hours,
        task1b_is_valid=res_1b.validation_report.is_valid,
        task1b_error_count=error_count,
        task1b_warning_count=warning_count,
    )
