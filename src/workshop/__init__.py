"""Small, project-scoped helpers for participant task files.

The local worker sets the WORKSHOP_* environment variables before importing this module.
No credentials are stored in checkpoints or task output.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any, TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from openproject_chain.clients.llm_factory import create_chat_model, create_structured_chat_model
from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.domain.plan_validator import validate_project_plan
from openproject_chain.schemas.feedback import ProjectContext
from openproject_chain.schemas.planning import (
    AdjustedResearchQuestion,
    AlternativeMethodChoice,
    PlanValidationReport,
    ProjectPlan,
)
from openproject_chain.workflows.task1a_mcp_agent import run_task1a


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


class _Project:
    def get_context(self) -> ProjectContext:
        async def load() -> ProjectContext:
            async with _mcp() as client:
                return await client.load_project_context(_project_id())

        context = asyncio.run(load())
        _event("project_context", context)
        return context

    def get_comments(self) -> list[Any]:
        return self.get_context().comments


project = _Project()


class _Model:
    def with_structured_output(self, schema: type[BaseModel]) -> Any:
        _event("structured_model", {"fields": list(schema.model_fields)})
        return create_structured_chat_model(_settings(), schema)

    def invoke(self, prompt: Any) -> Any:
        return create_chat_model(_settings()).invoke(prompt)


llm = _Model()


def emit(value: Any, *, source: Any = None) -> None:
    """Record an actual participant-produced result without generating content."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(source, BaseModel):
        source = source.model_dump(mode="json")
    _event("structured_result", {"source": source, "result": value})


class _Tools:
    get_work_packages = "search_work_packages"
    get_comments = "list_work_package_comments"


tools = _Tools()


def agent(prompt: str, *, tools: list[str]) -> str:
    """Run the existing MCP agent with only the requested read tools."""
    allowed = {"search_work_packages", "list_work_package_comments"}
    if not set(tools) <= allowed or not tools:
        raise ValueError("Nur die vorbereiteten Lese-Tools sind erlaubt.")

    async def run() -> Any:
        async with _mcp() as client:
            return await run_task1a(
                client,
                _project_id(),
                _settings(),
                prompt=prompt,
                allowed_tool_names=set(tools),
                save_artifact=False,
            )

    result = asyncio.run(run())
    _event("agent_result", result)
    return str(result.raw_text)


def _context(state: dict[str, Any]) -> ProjectContext:
    context = state["context"]
    return (
        context if isinstance(context, ProjectContext) else ProjectContext.model_validate(context)
    )


def _method(state: dict[str, Any]) -> AlternativeMethodChoice:
    context = _context(state)
    prompt = (
        "Wähle für diese Bachelorarbeit eine realistische alternative Forschungsmethode "
        "ohne neue Interviews. Nutze den tatsächlichen Projektstand: "
        f"{context.model_dump_json()}"
    )
    result = llm.with_structured_output(AlternativeMethodChoice).invoke(prompt)
    _event("method", result)
    return AlternativeMethodChoice.model_validate(result)


def _question(state: dict[str, Any]) -> str:
    context = _context(state)
    method = state["method"]
    prompt = (
        "Formuliere eine Forschungsfrage passend zur Methode und zum Projekt. "
        f"Methode: {method}. Projekt: {context.model_dump_json()}"
    )
    result = llm.with_structured_output(AdjustedResearchQuestion).invoke(prompt)
    question = AdjustedResearchQuestion.model_validate(result).research_question
    _event("question", question)
    return question


def _plan(state: dict[str, Any]) -> ProjectPlan:
    context = _context(state)
    method = state["method"]
    question = state["question"]
    prompt = (
        "Erstelle einen vollständigen Projektplan für den tatsächlichen Ist-Stand. "
        "Geschlossene Arbeitspakete erhalten; weggefallene Interviews berücksichtigen; "
        "Frist, Abhängigkeiten und Aufwand beachten. "
        f"Methode: {method}. Forschungsfrage: {question}. "
        f"Projekt: {context.model_dump_json()}"
    )
    result = llm.with_structured_output(ProjectPlan).invoke(prompt)
    plan = ProjectPlan.model_validate(result)
    _event("plan", plan)
    return plan


def _validate(state: dict[str, Any]) -> PlanValidationReport:
    plan = state["plan"]
    if not isinstance(plan, ProjectPlan):
        plan = ProjectPlan.model_validate(plan)
    report = validate_project_plan(
        plan,
        _context(state),
        current_date=date.fromisoformat(os.environ["WORKSHOP_SCENARIO_DATE"]),
        remaining_workdays=int(os.environ["WORKSHOP_REMAINING_WORKDAYS"]),
    )
    _event("validation", report)
    return report


choose_method = RunnableLambda(_method)
create_question = RunnableLambda(_question)
create_plan = RunnableLambda(_plan)
validate_plan = RunnableLambda(_validate)


class State(TypedDict, total=False):
    context: dict[str, Any]
    method: dict[str, Any]
    question: str
    plan: dict[str, Any]
    report: dict[str, Any]
    valid: bool
    revisions: int
    approved: bool


def initial_state() -> State:
    return {"context": project.get_context().model_dump(mode="json"), "revisions": 0}


def generate(state: State) -> dict[str, Any]:
    context = state["context"]
    method = _method({"context": context})
    question = _question({"context": context, "method": method})
    plan = _plan({"context": context, "method": method, "question": question})
    _event("node", "generate")
    return {
        "method": method.model_dump(mode="json"),
        "question": question,
        "plan": plan.model_dump(mode="json"),
    }


def validate(state: State) -> dict[str, Any]:
    report = _validate({"context": state["context"], "plan": state["plan"]})
    _event("node", "validate")
    return {"report": report.model_dump(mode="json"), "valid": report.is_valid}


def revise(state: State) -> dict[str, Any]:
    report = PlanValidationReport.model_validate(state["report"])
    prompt = (
        "Überarbeite diesen Projektplan anhand der konkreten Validierungsfehler. "
        f"Plan: {state['plan']}. Fehler: {report.model_dump_json()}. "
        f"Projekt: {state['context']}"
    )
    result = llm.with_structured_output(ProjectPlan).invoke(prompt)
    plan = ProjectPlan.model_validate(result)
    _event("node", "revise")
    return {"plan": plan.model_dump(mode="json"), "revisions": state.get("revisions", 0) + 1}


def build_graph(*, approval: Any) -> StateGraph:
    graph = StateGraph(State)
    graph.add_node("generate", generate)
    graph.add_node("validate", validate)
    graph.add_node("revise", revise)
    graph.add_node("approval", approval)
    graph.add_edge(START, "generate")
    graph.add_edge("generate", "validate")
    graph.add_edge("revise", "validate")

    def route(state: State) -> str:
        if state["valid"]:
            return "approval"
        if state.get("revisions", 0) >= 4:
            return END
        return "revise"

    graph.add_conditional_edges("validate", route, ["approval", "revise", END])
    graph.add_edge("approval", END)
    return graph


_checkpoint_path = os.environ.get("WORKSHOP_CHECKPOINT_PATH")
checkpointer = (
    SqliteSaver(sqlite3.connect(_checkpoint_path, check_same_thread=False))
    if _checkpoint_path
    else None
)
