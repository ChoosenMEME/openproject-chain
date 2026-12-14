"""Aufgabe 2B: Verbinde LangGraph-Nodes und Routing."""

from langgraph.graph import END, START, StateGraph

from workshop import State, generate, initial_state, revise, validate

graph = StateGraph(State)
graph.add_node("generate", generate)
graph.add_node("validate", validate)
graph.add_node("revise", revise)


def decide(state):
    # TODO: Beende bei gültigem Plan oder nach vier Revisionen.
    # TODO: Sonst leite zu "revise" weiter.
    pass


graph.add_edge(START, "generate")
# TODO: Verbinde generate und revise mit validate.
# TODO: Ergänze add_conditional_edges(...).

app = graph.compile()
result = app.invoke(initial_state())
print(result)
