"""Instructor-hosted hints and solutions."""

HINTS = {
    "1A": (
        "Die Datei ist fertig. Klicke Ausführen.",
        "Öffne die Tool-Ergebnisse.",
        "Ändere optional den Prompt.",
    ),
    "1B": (
        "Das Modell soll ein Recommendation-Objekt liefern.",
        "Nutze with_structured_output(Recommendation).",
        "chain = prompt | get_llm().with_structured_output(Recommendation)",
    ),
    "2B": (
        "Prüfe valid und revisions in decide.",
        "Bei gültig oder zwei Revisionen: END, sonst revise.",
        "Nutze graph.add_conditional_edges mit decide.",
    ),
    "2C": (
        "interrupt erhält den Vorschlag und gibt die Entscheidung zurück.",
        "Nutze decision is True als approved.",
        "Kompiliere mit checkpointer=get_checkpointer().",
    ),
}

SOLUTIONS = {
    "1A": """\"""1 – Den KI-Agenten beobachten. Diese Datei ist bereits lauffähig.\"""

from langchain.agents import create_agent

from workshop import emit_trace, get_llm, get_mcp_tools

PROMPT = "Welche Arbeitspakete meiner Bachelorarbeit sind noch offen?"
agent = create_agent(
    model=get_llm(),
    tools=get_mcp_tools("work_packages", "comments"),
    system_prompt="Nutze die Werkzeuge. Nenne nur belegbare Projektdaten.",
)
result = agent.invoke({"messages": [("user", PROMPT)]})
emit_trace(result["messages"])
""",
    "1B": """\"""2 – Aus Betreuerfeedback strukturierte Empfehlungen erstellen.\"""

from typing import Literal

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel

from workshop import emit, get_llm, project


class Recommendation(BaseModel):
    recommendation: str
    priority: Literal["hoch", "mittel", "niedrig"]
    action_required: bool


prompt = ChatPromptTemplate.from_messages(
    [
        ("system", "Bewerte Feedback. Ohne konkreten Auftrag ist action_required=False."),
        ("human", "Arbeitspaket: {work_package}\\nKommentar: {comment_body}"),
    ]
)

# TODO: Verbinde den Prompt mit einem Modell, das Recommendation zurückgibt.
chain = prompt | get_llm().with_structured_output(Recommendation)

if chain is not None:
    for comment in project.get_comments():
        result = chain.invoke(
            {"work_package": comment.work_package_title, "comment_body": comment.body}
        )
        emit(result, source=comment)
""",
    "2B": """\"""3 – Einen Vorschlag prüfen und bei Bedarf überarbeiten.\"""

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
    if state["valid"] or state["revisions"] >= 2:
        return END
    return "revise"


graph = StateGraph(State)
graph.add_node("generate", generate)
graph.add_node("validate", validate)
graph.add_node("revise", revise)
graph.add_edge(START, "generate")
graph.add_edge("generate", "validate")
graph.add_edge("revise", "validate")
# TODO: Verbinde validate bedingt mit revise oder END.
graph.add_conditional_edges("validate", decide, ["revise", END])

app = graph.compile()
# Ein bewusst ungültiger Entwurf macht die Korrekturschleife beobachtbar.
result = app.invoke(initial_state(test_invalid=True))
emit_graph(app, result)
""",
    "2C": """\"""4 – Vor dem Erstellen eines Arbeitspakets eine Freigabe einholen.\"""

from langgraph.graph import END
from langgraph.types import interrupt

from workshop import get_checkpointer
from workshop.simple import State, apply, build_graph


def approval(state: State) -> dict:
    # TODO: Unterbrich den Graphen mit interrupt und zeige state["proposal"] an.
    # Gib die Entscheidung als {"approved": ...} zurück.
    decision = interrupt({"question": "Arbeitspaket erstellen?", "proposal": state["proposal"]})
    return {"approved": decision is True}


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
app = graph.compile(checkpointer=get_checkpointer())
""",
}
