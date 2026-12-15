"""4 – Vor dem Erstellen eines Arbeitspakets eine Freigabe einholen."""

from langgraph.graph import END
from langgraph.types import interrupt

from workshop import get_checkpointer
from workshop.simple import State, apply, build_graph


def approval(state: State) -> dict:
    # TODO: Unterbrich den Graphen mit interrupt und zeige state["proposal"] an.
    # Gib die Entscheidung als {"approved": ...} zurück.
    return {"approved": False}


def after_validation(state: State) -> str:
    if state["valid"]:
        return "approval"
    return "revise" if state["revisions"] < 2 else END


def after_approval(state: State) -> str:
    return "apply" if state["approved"] else END


graph = build_graph()
graph.add_node("approval", approval)
graph.add_node("apply", apply)
graph.add_conditional_edges("validate", after_validation, ["approval", "revise", END])
graph.add_conditional_edges("approval", after_approval, ["apply", END])
graph.add_edge("apply", END)

# TODO: Aktiviere einen Checkpointer, damit der Workflow fortgesetzt werden kann.
app = graph.compile()
