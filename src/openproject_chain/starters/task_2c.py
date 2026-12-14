"""Aufgabe 2C: Menschliche Freigabe mit interrupt() und Checkpointer."""

from langgraph.graph import END
from langgraph.types import interrupt

from workshop import (
    PlanState,
    apply_plan_to_openproject,
    build_planning_graph,
    get_checkpointer,
)


def approval_node(state: PlanState) -> dict:
    # TODO: Pausiere mit decision = interrupt({"question": ..., "plan": state["plan"]})
    #       und gib {"approved": bool(decision), "history": [...]} zurück.
    return {"approved": False, "history": ["approval: offen"]}


def route_after_validate(state: PlanState) -> str:
    if state["valid"]:
        return "approval"
    if state["revisions"] < 4:
        return "revise"
    return END


def after_approval(state: PlanState) -> str:
    if state.get("approved"):
        return "apply"
    return END


graph = build_planning_graph()
graph.add_node("approval", approval_node)
graph.add_node("apply", apply_plan_to_openproject)
graph.add_conditional_edges("validate", route_after_validate, ["approval", "revise", END])
graph.add_conditional_edges("approval", after_approval, ["apply", END])
graph.add_edge("apply", END)

# TODO: Kompiliere den Graphen mit checkpointer=get_checkpointer().
app = graph.compile()
