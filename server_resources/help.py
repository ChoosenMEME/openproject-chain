"""Instructor-hosted help. This directory is copied only into the server image."""

HINTS = {
    "1B": (
        "Welche beiden Informationen soll jede Empfehlung enthalten?",
        "Definiere ein Pydantic-Modell und verwende with_structured_output().",
        "class Recommendation(BaseModel):\n    recommendation: str\n"
        "    # Ergänze priority.\nmodel = llm.with_structured_output(Recommendation)",
    ),
    "2A": (
        "Jeder Schritt benötigt den bisherigen Kontext und ergänzt ein Ergebnis.",
        "Verkette RunnablePassthrough.assign() mit dem Operator |.",
        "chain = (\n    RunnablePassthrough.assign(method=choose_method)\n"
        "    | RunnablePassthrough.assign(question=create_question)\n"
        "    # Ergänze Plan und Validierung.\n)",
    ),
    "2B": (
        "Nach der Validierung entscheidet der State über Ende oder Überarbeitung.",
        "Verwende state['valid'], state['revisions'] und add_conditional_edges().",
        "if state['valid'] or state['revisions'] >= 4:\n    return END\n"
        "return 'revise'\n# Verbinde revise wieder mit validate.",
    ),
    "2C": (
        "Der Graph benötigt einen Punkt für die menschliche Entscheidung.",
        "Verwende interrupt() und compile(checkpointer=...).",
        "decision = interrupt({'question': 'Plan übernehmen?', 'plan': state['plan']})\n"
        "# Kompiliere mit checkpointer=checkpointer.",
    ),
}

SOLUTIONS = {
    "1B": """from pydantic import BaseModel
from workshop import emit, llm, project

comments = project.get_comments()

class Recommendation(BaseModel):
    recommendation: str
    priority: str

model = llm.with_structured_output(Recommendation)
for comment in comments:
    result = model.invoke(f"Analysiere den Betreuerkommentar: {comment.body}")
    emit(result, source=comment)
""",
    "2A": """from langchain_core.runnables import RunnablePassthrough
from workshop import choose_method, create_plan, create_question, project, validate_plan

context = project.get_context()
chain = (
    RunnablePassthrough.assign(method=choose_method)
    | RunnablePassthrough.assign(question=create_question)
    | RunnablePassthrough.assign(plan=create_plan)
    | RunnablePassthrough.assign(report=validate_plan)
)
result = chain.invoke({"context": context})
print(result)
""",
    "2B": """from langgraph.graph import END, START, StateGraph
from workshop import State, generate, initial_state, revise, validate

graph = StateGraph(State)
graph.add_node("generate", generate)
graph.add_node("validate", validate)
graph.add_node("revise", revise)

def decide(state):
    if state["valid"] or state["revisions"] >= 4:
        return END
    return "revise"

graph.add_edge(START, "generate")
graph.add_edge("generate", "validate")
graph.add_edge("revise", "validate")
graph.add_conditional_edges("validate", decide, ["revise", END])
app = graph.compile()
result = app.invoke(initial_state())
print(result)
""",
    "2C": """from langgraph.types import interrupt
from workshop import build_graph, checkpointer

def approval(state):
    decision = interrupt({"question": "Plan übernehmen?", "plan": state["plan"]})
    return {"approved": decision}

graph = build_graph(approval=approval)
app = graph.compile(checkpointer=checkpointer)
""",
}
