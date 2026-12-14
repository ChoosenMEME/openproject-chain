"""Aufgabe 2B: LangGraph Zyklus mit Conditional Edge und recursion_limit."""

from langgraph.graph import END, START, StateGraph

from workshop import (
    PlanState,
    emit_graph,
    generate_plan,
    initial_state,
    revise_plan,
    validate_node,
)

graph = StateGraph(PlanState)
graph.add_node("generate", generate_plan)
graph.add_node("validate", validate_node)
graph.add_edge(START, "generate")
graph.add_edge("generate", "validate")


def decide(state: PlanState) -> str:
    # TODO: Gib END zurück, wenn state["valid"] True oder state["revisions"] >= 4; sonst "revise".
    return END


# TODO: Registriere die Node "revise" (revise_plan) und die Kante "revise" -> "validate".
# TODO: Ergänze graph.add_conditional_edges("validate", decide, ["revise", END]).

app = graph.compile()

# TODO: Starte den Graphen mit config={"recursion_limit": 12}.
result = app.invoke(initial_state())

emit_graph(app, result)
