"""3 – Einen Vorschlag prüfen und bei Bedarf überarbeiten."""

from langgraph.graph import END, START, StateGraph

from workshop.simple import (
    State,
    generate,
    initial_state,
    revise,
    validate,
)
from workshop import emit_graph


def decide(state: State) -> str:
    # TODO: Beende bei gültigem Vorschlag oder nach zwei Korrekturen.
    # Ansonsten soll die Node "revise" folgen.
    return END


graph = StateGraph(State)
graph.add_node("generate", generate)
graph.add_node("validate", validate)
graph.add_node("revise", revise)
graph.add_edge(START, "generate")
graph.add_edge("generate", "validate")
graph.add_edge("revise", "validate")
# TODO: Verbinde validate bedingt mit revise oder END.
graph.add_edge("validate", END)

app = graph.compile()
# Ein bewusst ungültiger Entwurf macht die Korrekturschleife beobachtbar.
result = app.invoke(initial_state(test_invalid=True))
emit_graph(app, result)
