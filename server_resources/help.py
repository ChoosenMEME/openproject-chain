"""Instructor-hosted help. This directory is copied only into the server image."""

HINTS = {
    "1A": (
        "Die Funktion days_until rechnet bereits korrekt, ist für das Sprachmodell aber noch "
        "unsichtbar. Erst mit @tool direkt über def days_until(...) und einem Docstring "
        "(inkl. Datumsformat YYYY-MM-DD) wird sie zu einem LangChain-Tool.",
        "create_agent erwartet model=get_llm(), eine gemeinsame Liste "
        "tools=[*mcp_tools, days_until] sowie einen kurzen system_prompt. "
        'Gestartet wird der Agent über agent.invoke({"messages": [("user", PROMPT)]}).',
        """@tool
def days_until(deadline_iso: str) -> int:
    \"\"\"Berechnet die verbleibenden Tage bis zu einem Datum im Format YYYY-MM-DD.\"\"\"
    return (date.fromisoformat(deadline_iso) - date.today()).days

agent = create_agent(model=get_llm(), tools=[*mcp_tools, days_until], system_prompt=...)
result = agent.invoke({"messages": [("user", PROMPT)]})""",
    ),
    "1B": (
        "Orientiere dich in Recommendation direkt an den beiden vorhandenen Feldern und ergänze "
        "needs_scope_change: bool = Field(description=...). So weiß das Sprachmodell genau, "
        "wann es True oder False liefern soll.",
        'ChatPromptTemplate.from_messages([("system", "..."), '
        '("human", "Arbeitspaket: {work_package}\\nKommentar: {comment_body}")]) '
        "trennt System- und Nutzernachricht. Weise im System-Prompt darauf hin, dass "
        "scherzhafte oder informelle Kommentare ohne fachlichen Handlungsbedarf mit "
        'priority="niedrig" und needs_scope_change=False markiert werden. Die Pipeline '
        "entsteht über chain = prompt | get_llm().with_structured_output(Recommendation).",
        """class Recommendation(BaseModel):
    # recommendation und priority sind bereits vorgegeben
    needs_scope_change: bool = Field(description="Muss der Projektplan dafür geändert werden?")

chain = prompt | get_llm().with_structured_output(Recommendation)
result = chain.invoke({
    "work_package": comment.work_package_title,
    "comment_body": comment.body,
})""",
    ),
    "2A": (
        "Eine LangGraph-Node gibt immer nur die Felder als Dictionary zurück, die sie "
        "aktualisiert (issues, valid und history). Da history den Reducer operator.add nutzt, "
        'muss der Wert eine Liste sein (z. B. [f"validate: {len(issues)} Fehler gefunden"]).',
        'Erstelle den Graphen mit graph = StateGraph(PlanState), registriere "generate" '
        '(generate_plan) und "validate" (validate_node) per add_node(...), verbinde sie '
        "linear mit add_edge(...) und rufe app = graph.compile() auf.",
        """def validate_node(state: PlanState) -> dict:
    issues = check_plan_rules(state["plan"])
    return {
        "issues": issues,
        "valid": len(issues) == 0,
        "history": [f"validate: {len(issues)} Fehler gefunden"],
    }

graph = StateGraph(PlanState)
graph.add_node("generate", generate_plan)
graph.add_node("validate", validate_node)
# Kanten: START -> generate -> validate -> END
app = graph.compile()""",
    ),
    "2B": (
        "decide(state) entscheidet nach jeder Validierung über das nächste Ziel. "
        'Prüfe zuerst die Abbruchbedingung (state["valid"] or state["revisions"] >= 4 -> END), '
        'sonst leite nach "revise" weiter.',
        'Registriere graph.add_node("revise", revise_plan), verbinde '
        'graph.add_edge("revise", "validate") und ergänze '
        'graph.add_conditional_edges("validate", decide, ["revise", END]).',
        """def decide(state: PlanState) -> str:
    if state["valid"] or state["revisions"] >= 4:
        return END
    return "revise"

result = app.invoke(initial_state(), config={"recursion_limit": 12})""",
    ),
    "2C": (
        "interrupt(...) pausiert den Graphen genau an dieser Stelle und übergibt ein Dictionary "
        "(z. B. Frage + Plan) an die Oberfläche. Erst wenn du im UI auf Freigeben oder Ablehnen "
        "klickst, setzt LangGraph die Node mit dem Rückgabewert decision fort.",
        'Speichere das Ergebnis von interrupt({"question": "Geprüften Plan in OpenProject '
        'übernehmen?", "plan": state["plan"]}) in decision und gib '
        '{"approved": bool(decision), "history": [...]} zurück. Damit LangGraph den Zustand '
        "während der Pause speichern kann, braucht compile() "
        "zwingend checkpointer=get_checkpointer().",
        """def approval_node(state: PlanState) -> dict:
    decision = interrupt({
        "question": "Geprüften Plan in OpenProject übernehmen?",
        "plan": state["plan"],
    })
    return {
        "approved": bool(decision),
        "history": [f"approval: {'freigegeben' if decision else 'abgelehnt'}"],
    }

app = graph.compile(checkpointer=get_checkpointer())""",
    ),
}

SOLUTIONS = {
    "1A": """from datetime import date
from langchain.agents import create_agent
from langchain_core.tools import tool
from workshop import emit_trace, get_llm, get_mcp_tools

PROMPT = \"\"\"
Analysiere den aktuellen Stand meiner Bachelorarbeit.
Welche Aufgaben sind abgeschlossen, welche sind offen, welches Betreuerfeedback liegt vor
und wie viele Tage bleiben noch bis zur nächsten Frist?
\"\"\"


@tool
def days_until(deadline_iso: str) -> int:
    \"\"\"Berechnet die verbleibenden Tage bis zu einem Datum im Format YYYY-MM-DD.\"\"\"
    return (date.fromisoformat(deadline_iso) - date.today()).days


mcp_tools = get_mcp_tools("work_packages", "comments")

agent = create_agent(
    model=get_llm(),
    tools=[*mcp_tools, days_until],
    system_prompt=(
        "Nutze ausschließlich Fakten aus den verfügbaren Tools. "
        "Nenne bei jeder Aussage das zugehörige Arbeitspaket."
    ),
)

result = agent.invoke({"messages": [("user", PROMPT)]})

emit_trace(result["messages"])
""",
    "1B": """from typing import Literal
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field
from workshop import emit, get_llm, project

comments = project.get_comments()


class Recommendation(BaseModel):
    recommendation: str = Field(description="Konkrete nächste Aktion in einem Satz")
    priority: Literal["hoch", "mittel", "niedrig"] = Field(
        description="Dringlichkeit für die Abgabe"
    )
    needs_scope_change: bool = Field(description="Muss der Projektplan dafür geändert werden?")


prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "Du bist Betreuungs-Assistent für eine Bachelorarbeit. "
            "Prüfe zuerst, ob der Kommentar echtes fachliches Betreuerfeedback enthält. "
            "Bei scherzhaften, fachfremden oder rein informellen Kommentaren ohne konkreten "
            "Handlungsbedarf antworte mit recommendation='Kein fachlicher Handlungsbedarf "
            "(scherzhafter/informeller Kommentar)', priority='niedrig' und "
            "needs_scope_change=False. Extrahiere sonst eine präzise Handlungsempfehlung.",
        ),
        (
            "human",
            "Arbeitspaket: {work_package}\\nKommentar: {comment_body}",
        ),
    ]
)

chain = prompt | get_llm().with_structured_output(Recommendation)

for comment in comments:
    result = chain.invoke(
        {
            "work_package": comment.work_package_title,
            "comment_body": comment.body,
        }
    )
    emit(result, source=comment)
""",
    "2A": """import operator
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
    return {
        "issues": issues,
        "valid": len(issues) == 0,
        "history": [f"validate: {len(issues)} Fehler gefunden"],
    }


graph = StateGraph(PlanState)
graph.add_node("generate", generate_plan)
graph.add_node("validate", validate_node)
graph.add_edge(START, "generate")
graph.add_edge("generate", "validate")
graph.add_edge("validate", END)

app = graph.compile()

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
""",
    "2B": """from langgraph.graph import END, START, StateGraph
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
    if state["valid"] or state["revisions"] >= 4:
        return END
    return "revise"


graph.add_node("revise", revise_plan)
graph.add_edge("revise", "validate")
graph.add_conditional_edges("validate", decide, ["revise", END])

app = graph.compile()
result = app.invoke(initial_state(), config={"recursion_limit": 12})

emit_graph(app, result)
""",
    "2C": """from langgraph.graph import END
from langgraph.types import interrupt
from workshop import (
    PlanState,
    apply_plan_to_openproject,
    build_planning_graph,
    get_checkpointer,
)


def approval_node(state: PlanState) -> dict:
    decision = interrupt(
        {
            "question": "Geprüften Plan in OpenProject übernehmen?",
            "plan": state["plan"],
        }
    )
    return {
        "approved": bool(decision),
        "history": [f"approval: {'freigegeben' if decision else 'abgelehnt'}"],
    }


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

app = graph.compile(checkpointer=get_checkpointer())
""",
}
