"""Small, project-scoped helpers for participant task files.

The local worker sets the WORKSHOP_* environment variables before importing this module.
No credentials are stored in checkpoints or task output.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import operator
import os
import sqlite3
from datetime import date
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import START, StateGraph
from pydantic import BaseModel

from openproject_chain.client_web.apply_plan import apply_approved_plan
from openproject_chain.clients.llm_factory import create_chat_model, create_structured_chat_model
from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.domain.plan_validator import validate_project_plan
from openproject_chain.schemas.feedback import CommentSummary, ProjectContext
from openproject_chain.schemas.planning import (
    AdjustedResearchQuestion,
    AlternativeMethodChoice,
    PlanValidationReport,
    ProjectPlan,
)

__all__ = [
    "PlanState",
    "apply_plan_to_openproject",
    "build_planning_graph",
    "check_plan_rules",
    "emit",
    "emit_graph",
    "emit_trace",
    "generate_plan",
    "get_checkpointer",
    "get_llm",
    "get_mcp_tools",
    "initial_state",
    "project",
    "revise_plan",
    "validate_node",
]

_LAST_PROJECT_CONTEXT: ProjectContext | None = None
_LAST_VALIDATION_REPORT: PlanValidationReport | None = None


def _project_id() -> int:
    value = int(os.environ["WORKSHOP_PROJECT_ID"])
    if value < 1:
        raise ValueError("Kein OpenProject-Projekt zugewiesen.")
    return value


def _settings() -> ClientSettings:
    return ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        llm_api_key=os.environ.get("WORKSHOP_LLM_API_KEY", ""),
        llm_base_url=os.environ.get("WORKSHOP_LLM_BASE_URL", "https://api.openai.com/v1"),
        llm_model=os.environ.get("WORKSHOP_LLM_MODEL", "gpt-4o"),
    )


def _mcp() -> OpenProjectMCPClient:
    return OpenProjectMCPClient(
        mcp_url=os.environ["WORKSHOP_MCP_URL"],
        api_key=os.environ["WORKSHOP_OPENPROJECT_API_KEY"],
        assigned_project_id=_project_id(),
        transport=os.environ.get("WORKSHOP_MCP_TRANSPORT", "streamable_http"),  # type: ignore[arg-type]
    )


def _event(kind: str, payload: Any) -> None:
    event_path = os.environ.get("WORKSHOP_EVENT_FILE")
    if not event_path:
        return
    if isinstance(payload, BaseModel):
        payload = payload.model_dump(mode="json")

    def serialize(value: Any) -> Any:
        if isinstance(value, BaseModel):
            return value.model_dump(mode="json")
        return str(value)

    with Path(event_path).open("a", encoding="utf-8") as stream:
        stream.write(
            json.dumps({"kind": kind, "data": payload}, ensure_ascii=False, default=serialize)
        )
        stream.write("\n")


def get_llm() -> BaseChatModel:
    """Return the configured LangChain chat model for the current workshop client."""
    return create_chat_model(_settings())


def _build_work_packages_tool() -> BaseTool:
    @tool("search_work_packages")
    def search_work_packages() -> list[dict[str, Any]]:
        """Liest alle Arbeitspakete des zugewiesenen OpenProject-Kursprojekts."""

        async def _load() -> list[dict[str, Any]]:
            async with _mcp() as client:
                return await client.search_work_packages(_project_id(), expanded=True)

        try:
            data = asyncio.run(_load())
        except Exception as exc:
            _event(
                "mcp_tool_call",
                {"tool_name": "search_work_packages", "result_data": None, "error": str(exc)},
            )
            raise
        _event(
            "mcp_tool_call",
            {"tool_name": "search_work_packages", "result_data": data, "error": None},
        )
        return data

    return search_work_packages


def _build_comments_tool() -> BaseTool:
    @tool("list_work_package_comments")
    def list_work_package_comments(work_package_id: int) -> list[dict[str, Any]]:
        """Liest alle Kommentare zu einem Arbeitspaket anhand seiner numerischen ID."""

        async def _load() -> list[dict[str, Any]]:
            async with _mcp() as client:
                return await client.list_work_package_comments(work_package_id)

        try:
            data = asyncio.run(_load())
        except Exception as exc:
            _event(
                "mcp_tool_call",
                {
                    "tool_name": "list_work_package_comments",
                    "result_data": None,
                    "error": str(exc),
                },
            )
            raise
        _event(
            "mcp_tool_call",
            {"tool_name": "list_work_package_comments", "result_data": data, "error": None},
        )
        return data

    return list_work_package_comments


def get_mcp_tools(*names: str) -> list[BaseTool]:
    """Return read-only LangChain MCP tools scoped to the participant's assigned project."""
    if not names:
        raise ValueError("Mindestens ein MCP-Tool-Name muss angegeben werden.")
    builders = {
        "work_packages": _build_work_packages_tool,
        "search_work_packages": _build_work_packages_tool,
        "comments": _build_comments_tool,
        "list_work_package_comments": _build_comments_tool,
    }
    tools: list[BaseTool] = []
    seen: set[str] = set()
    for name in names:
        builder = builders.get(name)
        if builder is None:
            raise ValueError(f"Unbekanntes oder nicht freigegebenes MCP-Tool: {name!r}")
        built = builder()
        if built.name not in seen:
            seen.add(built.name)
            tools.append(built)
    return tools


class _Project:
    def _load_context(self) -> ProjectContext:
        global _LAST_PROJECT_CONTEXT

        async def load() -> ProjectContext:
            async with _mcp() as client:
                return await client.load_project_context(_project_id())

        context = asyncio.run(load())
        titles = {wp.id: wp.title for wp in context.work_packages}
        for comment in context.comments:
            if not comment.work_package_title:
                comment.work_package_title = titles.get(
                    comment.work_package_id, f"WP #{comment.work_package_id}"
                )
        _LAST_PROJECT_CONTEXT = context
        _event("project_context", context)
        return context

    def get_context(self) -> str:
        """Load the assigned OpenProject project context and return it as JSON."""
        return self._load_context().model_dump_json()

    def get_comments(self) -> list[CommentSummary]:
        """Load all supervisor comments of the assigned OpenProject project."""
        return self._load_context().comments


project = _Project()


def _parse_context(raw: Any) -> ProjectContext:
    if isinstance(raw, ProjectContext):
        return raw
    if isinstance(raw, dict):
        return ProjectContext.model_validate(raw)
    if isinstance(raw, str) and raw.strip():
        return ProjectContext.model_validate_json(raw)
    if _LAST_PROJECT_CONTEXT is not None:
        return _LAST_PROJECT_CONTEXT
    return ProjectContext.model_validate_json(project.get_context())


def _structured(schema: type[BaseModel], prompt: str) -> Any:
    return create_structured_chat_model(_settings(), schema).invoke(prompt)


def _method(context: ProjectContext) -> AlternativeMethodChoice:
    prompt = (
        "Wähle für diese Bachelorarbeit eine realistische alternative Forschungsmethode "
        "ohne neue Interviews. Nutze den tatsächlichen Projektstand: "
        f"{context.model_dump_json()}"
    )
    result = _structured(AlternativeMethodChoice, prompt)
    choice = AlternativeMethodChoice.model_validate(result)
    _event("method", choice)
    return choice


def _question(context: ProjectContext, method: AlternativeMethodChoice) -> str:
    prompt = (
        "Formuliere eine Forschungsfrage passend zur Methode und zum Projekt. "
        f"Methode: {method.model_dump_json()}. Projekt: {context.model_dump_json()}"
    )
    result = _structured(AdjustedResearchQuestion, prompt)
    question = AdjustedResearchQuestion.model_validate(result).research_question
    _event("question", question)
    return question


def _plan(context: ProjectContext, method: AlternativeMethodChoice, question: str) -> ProjectPlan:
    prompt = (
        "Erstelle einen vollständigen Projektplan für den tatsächlichen Ist-Stand. "
        "Geschlossene Arbeitspakete erhalten; weggefallene Interviews berücksichtigen; "
        "Frist, Abhängigkeiten und Aufwand beachten. "
        f"Methode: {method.model_dump_json()}. Forschungsfrage: {question}. "
        f"Projekt: {context.model_dump_json()}"
    )
    result = _structured(ProjectPlan, prompt)
    plan = ProjectPlan.model_validate(result)
    _event("plan", plan)
    return plan


class PlanState(TypedDict, total=False):
    context: str
    method: dict[str, Any] | None
    question: str | None
    plan: dict[str, Any] | None
    report: dict[str, Any] | None
    issues: list[str]
    valid: bool
    revisions: int
    approved: bool
    applied_changes: dict[str, int] | None
    history: Annotated[list[str], operator.add]


def initial_state() -> PlanState:
    """Create the initial LangGraph state with the current OpenProject context."""
    return {
        "context": project.get_context(),
        "plan": None,
        "issues": [],
        "valid": False,
        "revisions": 0,
        "history": [],
    }


def generate_plan(state: PlanState) -> dict[str, Any]:
    """Generate an alternative method, research question, and initial project plan."""
    context = _parse_context(state.get("context"))
    method = _method(context)
    question = _question(context, method)
    plan = _plan(context, method, question)
    _event("node", "generate")
    return {
        "method": method.model_dump(mode="json"),
        "question": question,
        "plan": plan.model_dump(mode="json"),
        "history": [f"generate: Methode '{method.method_name}' & Entwurf erstellt"],
    }


def check_plan_rules(plan: Any, context: Any = None) -> list[str]:
    """Validate a plan deterministically and return blocking error messages."""
    global _LAST_VALIDATION_REPORT
    if plan is None:
        _LAST_VALIDATION_REPORT = None
        return ["Kein Projektplan vorhanden."]
    parsed_plan = plan if isinstance(plan, ProjectPlan) else ProjectPlan.model_validate(plan)
    parsed_context = _parse_context(context)
    report = validate_project_plan(
        parsed_plan,
        parsed_context,
        current_date=date.fromisoformat(os.environ["WORKSHOP_SCENARIO_DATE"]),
        remaining_workdays=int(os.environ["WORKSHOP_REMAINING_WORKDAYS"]),
    )
    _LAST_VALIDATION_REPORT = report
    _event("validation", report)
    return [
        f"[{issue.code}] {issue.message}"
        for issue in report.issues
        if issue.severity == "error"
    ]


def validate_node(state: PlanState) -> dict[str, Any]:
    """LangGraph node that validates the current plan and updates issues, valid, and history."""
    issues = check_plan_rules(state.get("plan"), state.get("context"))
    _event("node", "validate")
    return {
        "issues": issues,
        "valid": len(issues) == 0,
        "report": (
            _LAST_VALIDATION_REPORT.model_dump(mode="json")
            if _LAST_VALIDATION_REPORT is not None
            else None
        ),
        "history": [f"validate: {len(issues)} Fehler gefunden"],
    }


def revise_plan(state: PlanState) -> dict[str, Any]:
    """Revise the current project plan based on deterministic validation issues."""
    issues = state.get("issues", [])
    report_data = state.get("report")
    context = _parse_context(state.get("context"))
    prompt = (
        "Überarbeite diesen Projektplan anhand der konkreten Validierungsfehler. "
        f"Plan: {state.get('plan')}. Fehler: {json.dumps(issues, ensure_ascii=False)}. "
        f"Bericht: {json.dumps(report_data, ensure_ascii=False)}. "
        f"Projekt: {context.model_dump_json()}"
    )
    result = _structured(ProjectPlan, prompt)
    plan = ProjectPlan.model_validate(result)
    _event("plan", plan)
    _event("node", "revise")
    next_revision = int(state.get("revisions", 0)) + 1
    return {
        "plan": plan.model_dump(mode="json"),
        "revisions": next_revision,
        "history": [f"revise: Revision {next_revision} erstellt"],
    }


def build_planning_graph() -> StateGraph[PlanState]:
    """Build the base planning StateGraph with generate, validate, and revise nodes."""
    graph: StateGraph[PlanState] = StateGraph(PlanState)
    graph.add_node("generate", generate_plan)
    graph.add_node("validate", validate_node)
    graph.add_node("revise", revise_plan)
    graph.add_edge(START, "generate")
    graph.add_edge("generate", "validate")
    graph.add_edge("revise", "validate")
    return graph


def get_checkpointer() -> Any:
    """Return the SQLite checkpointer when configured by the runner, else an in-memory saver."""
    checkpoint_path = os.environ.get("WORKSHOP_CHECKPOINT_PATH")
    if checkpoint_path:
        return SqliteSaver(sqlite3.connect(checkpoint_path, check_same_thread=False))
    return MemorySaver()


def apply_plan_to_openproject(state: PlanState) -> dict[str, Any]:
    """Apply an explicitly approved and valid plan to the participant's OpenProject project."""
    if state.get("approved") is not True or os.environ.get("WORKSHOP_ALLOW_APPLY") != "true":
        raise PermissionError(
            "Schreibvorgänge in OpenProject sind erst nach ausdrücklicher Freigabe erlaubt."
        )
    context_obj = _parse_context(state.get("context"))
    plan_data = state.get("plan")
    if not isinstance(plan_data, dict):
        raise ValueError("Kein gültiger Projektplan zum Übernehmen vorhanden.")
    counts = asyncio.run(
        apply_approved_plan(
            base_url=os.environ["WORKSHOP_OPENPROJECT_BASE_URL"],
            mcp_url=os.environ["WORKSHOP_MCP_URL"],
            mcp_transport=os.environ.get("WORKSHOP_MCP_TRANSPORT", "streamable_http"),
            api_key=os.environ["WORKSHOP_OPENPROJECT_API_KEY"],
            project_id=_project_id(),
            original_context=context_obj.model_dump(mode="json"),
            plan_data=plan_data,
            current_date=date.fromisoformat(os.environ["WORKSHOP_SCENARIO_DATE"]),
            remaining_workdays=int(os.environ["WORKSHOP_REMAINING_WORKDAYS"]),
            hours_per_workday=float(os.environ.get("WORKSHOP_HOURS_PER_WORKDAY", "8.0")),
            thread_id=os.environ["WORKSHOP_THREAD_ID"],
            audit_path=Path(os.environ["WORKSHOP_SIDE_EFFECTS_PATH"]),
        )
    )
    _event("applied_changes", counts)
    _event("node", "apply")
    return {
        "applied_changes": counts,
        "history": [
            f"apply: {counts['created']} erstellt, "
            f"{counts['updated']} geändert, {counts['canceled']} abgebrochen"
        ],
    }


def emit(value: Any, *, source: Any = None) -> None:
    """Record an actual participant-produced result without generating content."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(source, BaseModel):
        source = source.model_dump(mode="json")
    _event("structured_result", {"source": source, "result": value})


def emit_trace(messages: list[Any]) -> None:
    """Serialize LangChain agent messages and tool calls for the client trace view."""
    serialized_messages: list[dict[str, Any]] = []
    tool_calls_log: list[dict[str, Any]] = []
    final_answer = ""
    total_tokens = 0
    pending_calls: dict[str, dict[str, Any]] = {}

    for msg in messages:
        msg_type = getattr(msg, "type", msg.__class__.__name__.lower())
        content = getattr(msg, "content", msg)
        if isinstance(content, list):
            text_parts = [
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            ]
            content_text = "\n".join(part for part in text_parts if part).strip()
        else:
            content_text = str(content or "")

        usage = getattr(msg, "usage_metadata", None)
        if isinstance(usage, dict):
            total_tokens += int(usage.get("total_tokens", 0) or 0)

        entry: dict[str, Any] = {"type": str(msg_type), "content": content_text}
        tool_calls = getattr(msg, "tool_calls", None)
        if isinstance(tool_calls, list) and tool_calls:
            entry["tool_calls"] = tool_calls
            for call in tool_calls:
                call_id = str(call.get("id") or f"call-{len(tool_calls_log)}")
                record = {
                    "tool_name": str(call.get("name", "")),
                    "arguments": call.get("args", {}),
                    "result_data": None,
                    "error": None,
                }
                pending_calls[call_id] = record
                tool_calls_log.append(record)

        if str(msg_type) == "tool":
            tool_name = str(getattr(msg, "name", "") or "")
            tool_call_id = str(getattr(msg, "tool_call_id", "") or "")
            status = getattr(msg, "status", None)
            parsed_data: Any = content_text
            with contextlib.suppress(TypeError, ValueError):
                parsed_data = json.loads(content_text)
            target = pending_calls.get(tool_call_id)
            if target is None:
                target = {
                    "tool_name": tool_name,
                    "arguments": {},
                    "result_data": None,
                    "error": None,
                }
                tool_calls_log.append(target)
            if status == "error":
                target["error"] = content_text or "Tool-Fehler"
            else:
                target["result_data"] = parsed_data
            entry["name"] = tool_name
            entry["status"] = status

        if str(msg_type) in {"ai", "aimessage"} and content_text and not tool_calls:
            final_answer = content_text

        serialized_messages.append(entry)

    _event(
        "agent_trace",
        {
            "messages": serialized_messages,
            "tool_calls_log": tool_calls_log,
            "final_answer": final_answer,
            "total_tokens": total_tokens,
        },
    )


def emit_graph(app: Any, result: dict[str, Any]) -> None:
    """Emit LangGraph edge topology and final state for UI visualization."""
    graph = app.get_graph()
    _event(
        "graph_edges",
        [
            {
                "from": edge.source,
                "to": edge.target,
                "conditional": bool(edge.conditional),
            }
            for edge in graph.edges
        ],
    )
    if hasattr(result, "model_dump"):
        result = result.model_dump(mode="json")
    _event("final_state", result)
