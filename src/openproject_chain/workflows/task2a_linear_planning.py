"""Task 2A: Strictly linear 7-stage LCEL project planning workflow (no retry loop)."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Literal

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field

from openproject_chain.clients.llm_factory import create_structured_chat_model
from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import (
    DEFAULT_REMAINING_WORKDAYS,
    DEFAULT_SCENARIO_CURRENT_DATE,
    ClientSettings,
)
from openproject_chain.domain.calendar_utils import compute_deadline_date
from openproject_chain.domain.plan_validator import PlanValidator
from openproject_chain.schemas.feedback import ProjectContext
from openproject_chain.schemas.planning import (
    AlternativeMethodChoice,
    PlanValidationReport,
    ProjectPlan,
)
from openproject_chain.workflows.artifacts import save_run_artifact
from openproject_chain.workflows.task1b_feedback_chain import format_project_context_for_prompt

TASK2A_STAGES: tuple[str, ...] = (
    "load_project_context",
    "analyze_constraints",
    "select_alternative_method",
    "adjust_research_question",
    "create_project_plan_draft",
    "calculate_effort_and_dependencies",
    "validate_plan_feasibility",
)


class ConstraintsAnalysis(BaseModel):
    """Output of Stage 2: deterministic & LLM constraint analysis."""

    deadline_date: str
    remaining_workdays: int = Field(ge=1)
    closed_work_package_refs: list[str] = Field(default_factory=list)
    blocked_methodology: str
    key_constraints: list[str] = Field(default_factory=list)


class AdjustedResearchQuestion(BaseModel):
    """Output of Stage 4: narrowed research question aligned to the alternative method."""

    research_question: str = Field(min_length=1)
    scope_alignment: str = ""
    methodology_fit: str = ""


class Task2AResult(BaseModel):
    """Complete 7-stage linear planning result and persisted artifact."""

    task_id: Literal["2A"] = "2A"
    project_id: int | str
    stage_history: list[str] = Field(default_factory=list)
    constraints: ConstraintsAnalysis
    selected_method: AlternativeMethodChoice
    adjusted_research_question: AdjustedResearchQuestion
    draft_plan: ProjectPlan
    final_plan: ProjectPlan
    validation_report: PlanValidationReport
    duration_sec: float = 0.0
    created_at: str
    artifact_path: str | None = None


class PlanValidationError(RuntimeError):
    """Raised in Task 2A when deterministic plan validation fails (no retry loop)."""

    def __init__(self, result: Task2AResult) -> None:
        self.result = result
        self.validation_report = result.validation_report
        codes = ", ".join(issue.code for issue in result.validation_report.issues)
        super().__init__(
            f"Plan validation failed ({codes}); buffer_days={result.validation_report.buffer_days}."
        )


def build_linear_planning_chain(
    fetch_context_fn: Callable[[dict[str, Any]], ProjectContext],
    *,
    constraints_llm: Runnable[Any, Any],
    method_llm: Runnable[Any, Any],
    rq_llm: Runnable[Any, Any],
    draft_plan_llm: Runnable[Any, Any],
    refined_plan_llm: Runnable[Any, Any],
    current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
    remaining_workdays: int = DEFAULT_REMAINING_WORKDAYS,
) -> Runnable[dict[str, Any], Task2AResult]:
    """Build the strictly linear 7-stage LCEL RunnableSequence for Task 2A."""
    deadline_date = compute_deadline_date(current_date, remaining_workdays)
    validator = PlanValidator(
        current_date=current_date,
        remaining_workdays=remaining_workdays,
    )

    constraints_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Analysiere die harten Rahmenbedingungen des Projekts (Closed-Arbeitspakete, "
                "Planungsbudget in Arbeitstagen, feste Abgabefrist, blockierte Interviewstudie).",
            ),
            (
                "human",
                "Aktuelles Datum: {current_date}\nAbgabefrist: {deadline_date}\n"
                "Planungsbudget: {remaining_workdays} AT\n\n{context_text}",
            ),
        ]
    )
    method_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Wähle eine tragfähige alternative Forschungsmethode (ohne neue Interviews), die "
                "innerhalb des Planungsbudgets realistisch durchführbar ist.",
            ),
            (
                "human",
                "Rahmenbedingungen:\n{constraints_json}\n\nProjektkontext:\n{context_text}",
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
                "Gewählte Methode:\n{method_json}\n\nRahmenbedingungen:\n{constraints_json}",
            ),
        ]
    )
    draft_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Erstelle einen vollständigen Projektplan als ProjectPlan-JSON. Beachte:\n"
                "- Closed-WPs (WP-01..WP-03, WP-11 und WP-12) behalten "
                "action='keep' unverändert.\n"
                "- WP-05, WP-06, WP-07 müssen explizit mit action='cancel' oder 'update' "
                "(ohne Interview-Begriffe im Titel) vorkommen.\n"
                "- Pflichtphasen: methodology, data_collection_analysis, discussion, "
                "writing_submission.\n"
                "- Exakt 1 aktiver Abgabe-Milestone WP-10 (effort_days=0); "
                "sein festes Abgabedatum bleibt unverändert.",
            ),
            (
                "human",
                "Forschungsfrage:\n{rq_json}\n\nMethode:\n{method_json}\n\n"
                "Ist-Plan:\n{context_text}",
            ),
        ]
    )
    refine_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Berechne und verfeinere Aufwände (AT) und Abhängigkeiten (depends_on) so, "
                "dass ein realistischer, konsistenter Projektplan entsteht.",
            ),
            (
                "human",
                "Planungsbudget: {remaining_workdays} AT (Frist {deadline_date})\n\n"
                "Entwurf:\n{draft_plan_json}",
            ),
        ]
    )

    def _stage_1_load_context(payload: dict[str, Any]) -> dict[str, Any]:
        context = fetch_context_fn(payload)
        return {
            **payload,
            "context": context,
            "context_text": format_project_context_for_prompt(context),
            "stage_history": [TASK2A_STAGES[0]],
        }

    def _stage_2_analyze_constraints(state: dict[str, Any]) -> dict[str, Any]:
        pv = constraints_prompt.invoke(
            {
                "current_date": current_date.isoformat(),
                "deadline_date": deadline_date.isoformat(),
                "remaining_workdays": remaining_workdays,
                "context_text": state["context_text"],
            }
        )
        out = constraints_llm.invoke(pv)
        constraints = (
            out if isinstance(out, ConstraintsAnalysis) else ConstraintsAnalysis.model_validate(out)
        )
        return {
            **state,
            "constraints": constraints,
            "stage_history": [*state["stage_history"], TASK2A_STAGES[1]],
        }

    def _stage_3_select_method(state: dict[str, Any]) -> dict[str, Any]:
        constraints: ConstraintsAnalysis = state["constraints"]
        pv = method_prompt.invoke(
            {
                "constraints_json": constraints.model_dump_json(indent=2),
                "context_text": state["context_text"],
            }
        )
        out = method_llm.invoke(pv)
        method = (
            out
            if isinstance(out, AlternativeMethodChoice)
            else AlternativeMethodChoice.model_validate(out)
        )
        return {
            **state,
            "selected_method": method,
            "stage_history": [*state["stage_history"], TASK2A_STAGES[2]],
        }

    def _stage_4_adjust_rq(state: dict[str, Any]) -> dict[str, Any]:
        constraints: ConstraintsAnalysis = state["constraints"]
        method: AlternativeMethodChoice = state["selected_method"]
        pv = rq_prompt.invoke(
            {
                "method_json": method.model_dump_json(indent=2),
                "constraints_json": constraints.model_dump_json(indent=2),
            }
        )
        out = rq_llm.invoke(pv)
        rq = (
            out
            if isinstance(out, AdjustedResearchQuestion)
            else AdjustedResearchQuestion.model_validate(out)
        )
        return {
            **state,
            "adjusted_research_question": rq,
            "stage_history": [*state["stage_history"], TASK2A_STAGES[3]],
        }

    def _stage_5_draft_plan(state: dict[str, Any]) -> dict[str, Any]:
        method: AlternativeMethodChoice = state["selected_method"]
        rq: AdjustedResearchQuestion = state["adjusted_research_question"]
        pv = draft_prompt.invoke(
            {
                "rq_json": rq.model_dump_json(indent=2),
                "method_json": method.model_dump_json(indent=2),
                "context_text": state["context_text"],
            }
        )
        out = draft_plan_llm.invoke(pv)
        draft_plan = out if isinstance(out, ProjectPlan) else ProjectPlan.model_validate(out)
        return {
            **state,
            "draft_plan": draft_plan,
            "stage_history": [*state["stage_history"], TASK2A_STAGES[4]],
        }

    def _stage_6_refine_effort(state: dict[str, Any]) -> dict[str, Any]:
        draft_plan: ProjectPlan = state["draft_plan"]
        pv = refine_prompt.invoke(
            {
                "remaining_workdays": remaining_workdays,
                "deadline_date": deadline_date.isoformat(),
                "draft_plan_json": draft_plan.model_dump_json(indent=2),
            }
        )
        out = refined_plan_llm.invoke(pv)
        final_plan = out if isinstance(out, ProjectPlan) else ProjectPlan.model_validate(out)
        return {
            **state,
            "final_plan": final_plan,
            "stage_history": [*state["stage_history"], TASK2A_STAGES[5]],
        }

    def _stage_7_validate(state: dict[str, Any]) -> Task2AResult:
        context: ProjectContext = state["context"]
        final_plan: ProjectPlan = state["final_plan"]
        report = validator.validate(final_plan, context)
        return Task2AResult(
            project_id=context.project_id,
            stage_history=[*state["stage_history"], TASK2A_STAGES[6]],
            constraints=state["constraints"],
            selected_method=state["selected_method"],
            adjusted_research_question=state["adjusted_research_question"],
            draft_plan=state["draft_plan"],
            final_plan=final_plan,
            validation_report=report,
            duration_sec=0.0,
            created_at=datetime.now(UTC).isoformat(),
        )

    s1: Runnable[dict[str, Any], dict[str, Any]] = RunnableLambda(_stage_1_load_context)
    s2: Runnable[dict[str, Any], dict[str, Any]] = RunnableLambda(_stage_2_analyze_constraints)
    s3: Runnable[dict[str, Any], dict[str, Any]] = RunnableLambda(_stage_3_select_method)
    s4: Runnable[dict[str, Any], dict[str, Any]] = RunnableLambda(_stage_4_adjust_rq)
    s5: Runnable[dict[str, Any], dict[str, Any]] = RunnableLambda(_stage_5_draft_plan)
    s6: Runnable[dict[str, Any], dict[str, Any]] = RunnableLambda(_stage_6_refine_effort)
    s7: Runnable[dict[str, Any], Task2AResult] = RunnableLambda(_stage_7_validate)

    return s1 | s2 | s3 | s4 | s5 | s6 | s7


async def run_task2a(
    mcp_client: OpenProjectMCPClient,
    project_id: int | str,
    client_settings: ClientSettings,
    *,
    current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
    remaining_workdays: int = DEFAULT_REMAINING_WORKDAYS,
    constraints_llm: Runnable[Any, Any] | None = None,
    method_llm: Runnable[Any, Any] | None = None,
    rq_llm: Runnable[Any, Any] | None = None,
    draft_plan_llm: Runnable[Any, Any] | None = None,
    refined_plan_llm: Runnable[Any, Any] | None = None,
    save_artifact: bool = True,
) -> Task2AResult:
    """Execute the 7-stage linear planning chain and abort cleanly on invalid plans."""
    started = time.perf_counter()
    context = await mcp_client.load_project_context(project_id)

    c_llm = constraints_llm or create_structured_chat_model(client_settings, ConstraintsAnalysis)
    m_llm = method_llm or create_structured_chat_model(client_settings, AlternativeMethodChoice)
    r_llm = rq_llm or create_structured_chat_model(client_settings, AdjustedResearchQuestion)
    d_llm = draft_plan_llm or create_structured_chat_model(client_settings, ProjectPlan)
    f_llm = refined_plan_llm or create_structured_chat_model(client_settings, ProjectPlan)

    chain = build_linear_planning_chain(
        lambda _payload: context,
        constraints_llm=c_llm,
        method_llm=m_llm,
        rq_llm=r_llm,
        draft_plan_llm=d_llm,
        refined_plan_llm=f_llm,
        current_date=current_date,
        remaining_workdays=remaining_workdays,
    )
    result = chain.invoke({"project_id": project_id})
    result.duration_sec = round(time.perf_counter() - started, 4)

    if save_artifact:
        artifact_path = save_run_artifact(client_settings.runs_dir, "task2a", result)
        result.artifact_path = str(artifact_path)

    if not result.validation_report.is_valid:
        raise PlanValidationError(result)

    return result
