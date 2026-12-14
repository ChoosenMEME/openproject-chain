"""Aufgabe 2A: LangGraph State mit Reducer, eigene Node und linearer Graph."""

import operator
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from workshop import check_plan_rules, emit_graph, generate_plan, project


class PlanState(TypedDict):
    context: str
    plan: dict | None
    issues: list[str]
    valid: bool
    revisions: int
    history: Annotated[list[str], operator.add]


def validate_node(state: PlanState) -> dict:
    issues = check_plan_rules(state["plan"])
    # TODO: Gib das State-Delta mit "issues", "valid" und "history" (als Liste!) zurück.
    return {}


# TODO: Erstelle StateGraph(PlanState), registriere "generate" (generate_plan) und "validate",
#       verbinde START -> generate -> validate -> END und kompiliere zu app.
graph = StateGraph(PlanState)
app = None

initial_state: PlanState = {
    "context": project.get_context(),
    "plan": None,
    "issues": [],
    "valid": False,
    "revisions": 0,
    "history": [],
}

result = app.invoke(initial_state)
emit_graph(app, result)
