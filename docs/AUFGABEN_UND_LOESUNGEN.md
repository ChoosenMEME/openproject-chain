# Aufgaben und Lösungen im Workshop

Diese Aufgaben arbeiten mit dem aktuellen Stand des zugewiesenen OpenProject-Kursprojekts. Daher unterscheiden sich Themen, Arbeitspakete, Kommentare und Pläne je nach Person und Ausführungszeitpunkt. Die unten beschriebenen Ergebnisse nennen die erwartete **Form und Funktion**, keine festen Projektdaten.

## So arbeitest du mit den Aufgaben

1. Öffne die freigeschaltete Aufgabenseite und die dort angezeigte Datei unter `workspace/` in deinem lokalen Projektordner.
2. Ergänze die `TODO`-Stellen und speichere die Datei. Die schreibgeschützte Codeansicht auf der Seite aktualisiert sich; **Speichern führt keinen Code aus**.
3. Klicke auf **Ausführen**. Die Aufgabe läuft lokal auf dem Client. Die Seite zeigt das Ergebnis, den Bearbeitungsstatus und bei Bedarf das technische Ausführungsprotokoll.
4. Bei einem Fehler prüfe die Fehlermeldung unter dem Ergebnis. Ein geändertes Programm macht ein früheres Ergebnis „veraltet“, bis du es erneut ausführst.

Vorhandene Dateien werden beim Start nicht überschrieben. **Auf Starter zurücksetzen** verwirft Änderungen nur nach Bestätigung. Für jede Aufgabe gibt es **vier gestufte Tipps** direkt neben dem Codefenster – **Tipp 4 enthält die vollständige Musterlösung**. Das Aufklappen von Tipps ändert deine lokale Datei nicht. Der persönliche OpenProject-API-Key bleibt auf dem Client. Die Aufgaben **1A bis 2B** lesen ausschließlich Projektdaten; Schreibvorgänge in OpenProject sind erst in **2C** nach einer ausdrücklichen Freigabe in der Oberfläche möglich. Falls du in OpenProject versehentlich Arbeitspakete bearbeitet oder gelöscht hast, kannst du über **OpenProject-Projekt-Reset anfragen** den Ausgangszustand deines Kursprojekts wiederherstellen lassen.

---

## 1A – LangChain: Standard-Agent mit MCP-Tools und eigenem `@tool`

**Auftrag:** Öffne `workspace/task_1a.py`. Die Datumsberechnung in `days_until` ist bereits vollständig implementiert. Ergänze den `@tool`-Decorator und einen klaren Docstring, erstelle anschließend mit `create_agent(...)` einen Agenten für die OpenProject-MCP-Tools plus `days_until` und führe ihn mit `PROMPT` aus.

### Gestufte Tipps
* **Tipp 1 (Orientierung):** Die Funktion `days_until` rechnet bereits korrekt, ist für das Sprachmodell aber noch unsichtbar. Erst mit `@tool` direkt über `def days_until(...)` und einem Docstring (inkl. Datumsformat `YYYY-MM-DD`) wird sie zu einem LangChain-Tool.
* **Tipp 2 (Struktur):** `create_agent` erwartet `model=get_llm()`, eine gemeinsame Liste `tools=[*mcp_tools, days_until]` sowie einen kurzen `system_prompt`. Gestartet wird der Agent über `agent.invoke({"messages": [("user", PROMPT)]})`.
* **Tipp 3 (Fast fertig):**
  ```python
  @tool
  def days_until(deadline_iso: str) -> int:
      """Berechnet die verbleibenden Tage bis zu einem Datum im Format YYYY-MM-DD."""
      return (date.fromisoformat(deadline_iso) - date.today()).days


  agent = create_agent(model=get_llm(), tools=[*mcp_tools, days_until], system_prompt=...)
  result = agent.invoke({"messages": [("user", PROMPT)]})
  ```
* **Tipp 4 (Musterlösung):**

```python
from datetime import date
from langchain.agents import create_agent
from langchain_core.tools import tool
from workshop import emit_trace, get_llm, get_mcp_tools

PROMPT = """
Analysiere den aktuellen Stand meiner Bachelorarbeit.
Welche Aufgaben sind abgeschlossen, welche sind offen, welches Betreuerfeedback liegt vor
und wie viele Tage bleiben noch bis zur nächsten Frist?
"""


@tool
def days_until(deadline_iso: str) -> int:
    """Berechnet die verbleibenden Tage bis zu einem Datum im Format YYYY-MM-DD."""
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
```

**Erwartetes Ergebnis:** Eine Markdown-Zusammenfassung zu abgeschlossenen und offenen Arbeitspaketen, Betreuerfeedback und verbleibender Zeit bis zur nächsten Frist. Die Oberfläche zeigt zusätzlich die verfügbaren Tools, die Reihenfolge der `AIMessage`-/`ToolMessage`-Aufrufe und die abgerufenen Projektdaten. „Erfolgreich abgeschlossen“ setzt voraus, dass `days_until` als Tool registriert ist, Arbeitspakete per MCP abgerufen wurden und kein Tool-Aufruf fehlgeschlagen ist.

**Lerneffekt:** Du lernst den modernen LangChain-Standard `create_agent`, erkennst die Bedeutung von Docstrings bei `@tool` und kannst über den Trace prüfen, welche Daten der Agent tatsächlich gelesen hat.

---

## 1B – LangChain: Prompt-Pipeline & typsichere Ausgabe mit Pydantic

**Auftrag:** In `workspace/task_1b.py` sind die Felder `recommendation` und `priority` im Pydantic-Modell `Recommendation` sowie die Kommentarschleife mit `emit(...)` bereits vorgegeben. Ergänze ausschließlich das Feld `needs_scope_change: bool` (mit `Field(description=...)`), baue ein `ChatPromptTemplate`, verbinde es per Pipe (`|`) mit `get_llm().with_structured_output(Recommendation)` und rufe die Chain in der vorgegebenen Schleife auf.

### Gestufte Tipps
* **Tipp 1 (Orientierung):** Orientiere dich in `Recommendation` direkt an den beiden vorhandenen Feldern und ergänze `needs_scope_change: bool = Field(description=...)`. So weiß das Sprachmodell genau, wann es `True` oder `False` liefern soll.
* **Tipp 2 (Struktur):** `ChatPromptTemplate.from_messages([("system", "..."), ("human", "Arbeitspaket: {work_package}\nKommentar: {comment_body}")])` trennt System- und Nutzernachricht. Die Pipeline entsteht über `chain = prompt | get_llm().with_structured_output(Recommendation)`.
* **Tipp 3 (Fast fertig):**
  ```python
  class Recommendation(BaseModel):
      # recommendation und priority sind bereits vorgegeben
      needs_scope_change: bool = Field(description="Muss der Projektplan dafür geändert werden?")


  chain = prompt | get_llm().with_structured_output(Recommendation)
  # In der vorgegebenen Schleife:
  result = chain.invoke({"work_package": comment.work_package_title, "comment_body": comment.body})
  ```
* **Tipp 4 (Musterlösung):**

```python
from typing import Literal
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
            "Arbeitspaket: {work_package}\nKommentar: {comment_body}",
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
```

**Erwartetes Ergebnis:** Eine Tabelle mit Arbeitspaket, Originalkommentar, Empfehlung, Priorität (strikt aus `hoch`, `mittel`, `niedrig`) und Planänderungs-Flag. Die Quelle bleibt über `source=comment` mit dem Ergebnis verknüpft. Sind keine Kommentare vorhanden, zeigt die Seite den Leerzustand „keine Kommentare“.

**Lerneffekt:** Du trennst System- und Nutzerprompt sauber über `ChatPromptTemplate`, erweiterst ein typsicheres Pydantic-Schema für nachgelagerte Software und verknüpfst generierte Aussagen mit ihrer Quelle.

---

## 2A – LangGraph: `State` mit Reducer, eigene Node & linearer Graph

**Auftrag:** In `workspace/task_2a.py` sind `PlanState` (inklusive aller Felder und des Reducers `Annotated[list[str], operator.add]`) sowie der Aufruf `issues = check_plan_rules(state["plan"])` in `validate_node` bereits vorbereitet. Ergänze das Rückgabe-Dictionary (State-Delta) in `validate_node` und erstelle den linearen `StateGraph` (`START -> generate -> validate -> END`) inklusive `compile()`.

### Gestufte Tipps
* **Tipp 1 (Orientierung):** Eine LangGraph-Node gibt immer nur die Felder als Dictionary zurück, die sie aktualisiert (`issues`, `valid` und `history`). Da `history` den Reducer `operator.add` nutzt, muss der Wert eine Liste sein (z. B. `[f"validate: {len(issues)} Fehler gefunden"]`).
* **Tipp 2 (Struktur):** Erstelle den Graphen mit `graph = StateGraph(PlanState)`, registriere `"generate"` (`generate_plan`) und `"validate"` (`validate_node`) per `add_node(...)`, verbinde sie linear mit `add_edge(...)` und rufe `app = graph.compile()` auf.
* **Tipp 3 (Fast fertig):**
  ```python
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
  # Kanten: START -> generate -> validate -> END
  app = graph.compile()
  ```
* **Tipp 4 (Musterlösung):**

```python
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
```

**Erwartetes Ergebnis:** Die Seite zeigt den linearen Graphen, den generierten Plan, gefundene Regelverstöße und mindestens zwei Einträge in `history` (von `generate` und `validate`). Ein fachlich ungültiger Plan wird hier bewusst nur als Befund gemeldet und noch nicht korrigiert.

**Lerneffekt:** Du siehst, wie ein LangGraph-State mit Reducer arbeitet, gibst aus einer rein deterministischen Node ohne LLM ein partielles State-Delta zurück und verstehst, warum lineare Abläufe bei Validierungsfehlern an ihre Grenze stoßen.

---

## 2B – LangGraph: Validierung und Überarbeitung in einer Schleife steuern

**Auftrag:** Ergänze in `workspace/task_2b.py` die Routing-Funktion `decide(state)`, füge die Node `"revise"` samt Rückkante zu `"validate"` hinzu, verdrahte die bedingte Kante ab `"validate"` und starte den Graphen mit `config={"recursion_limit": 12}`.

### Gestufte Tipps
* **Tipp 1 (Orientierung):** `decide(state)` entscheidet nach jeder Validierung über das nächste Ziel. Prüfe zuerst die Abbruchbedingung (`state["valid"] or state["revisions"] >= 4` -> `END`), sonst leite nach `"revise"` weiter.
* **Tipp 2 (Struktur):** Registriere `graph.add_node("revise", revise_plan)`, verbinde `graph.add_edge("revise", "validate")` und ergänze `graph.add_conditional_edges("validate", decide, ["revise", END])`.
* **Tipp 3 (Fast fertig):**
  ```python
  def decide(state: PlanState) -> str:
      if state["valid"] or state["revisions"] >= 4:
          return END
      return "revise"


  result = app.invoke(initial_state(), config={"recursion_limit": 12})
  ```
* **Tipp 4 (Musterlösung):**

```python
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
    if state["valid"] or state["revisions"] >= 4:
        return END
    return "revise"


graph.add_node("revise", revise_plan)
graph.add_edge("revise", "validate")
graph.add_conditional_edges("validate", decide, ["revise", END])

app = graph.compile()
result = app.invoke(initial_state(), config={"recursion_limit": 12})

emit_graph(app, result)
```

**Erwartetes Ergebnis:** Die Seite zeigt den zyklischen Graphen, die tatsächlich durchlaufenen Nodes in `history`, die Zahl der Revisionen und den finalen Gültigkeitswert. Bei Validierungsfehlern wiederholt sich `revise -> validate` bis zur Gültigkeit oder maximal vier Revisionen. Auch wenn der Graph technisch korrekt terminiert, kann ein Plan nach vier Revisionen fachlich noch ungültig sein.

**Lerneffekt:** Du modellierst eine bedingte Korrekturschleife mit fachlicher Abbruchbedingung (`revisions >= 4`) und technischer Sicherheitsbremse (`recursion_limit`).

---

## 2C – LangGraph: Menschliche Freigabe (`interrupt`) und Checkpointer

**Auftrag:** In `workspace/task_2c.py` sind beide Routing-Funktionen (`route_after_validate` und `after_approval`), die Registrierung der Nodes (`"approval"`, `"apply"`) sowie sämtliche Kanten bereits vorgegeben. Implementiere den `interrupt(...)`-Aufruf in `approval_node` (inkl. Rückgabe-Dictionary) und ergänze den Checkpointer bei `graph.compile(...)`. Prüfe nach dem Start den angezeigten Plan und entscheide in der Oberfläche über **Freigeben und übernehmen** oder **Ablehnen**.

### Gestufte Tipps
* **Tipp 1 (Orientierung):** `interrupt(...)` pausiert den Graphen genau an dieser Stelle und übergibt ein Dictionary (z. B. Frage + Plan) an die Oberfläche. Erst wenn du im UI auf Freigeben oder Ablehnen klickst, setzt LangGraph die Node mit dem Rückgabewert `decision` fort.
* **Tipp 2 (Struktur):** Speichere das Ergebnis von `interrupt({"question": "Geprüften Plan in OpenProject übernehmen?", "plan": state["plan"]})` in `decision` und gib `{"approved": bool(decision), "history": [...]}` zurück. Damit LangGraph den Zustand während der Pause speichern kann, braucht `compile()` zwingend `checkpointer=get_checkpointer()`.
* **Tipp 3 (Fast fertig):**
  ```python
  def approval_node(state: PlanState) -> dict:
      decision = interrupt(
          {"question": "Geprüften Plan in OpenProject übernehmen?", "plan": state["plan"]}
      )
      return {
          "approved": bool(decision),
          "history": [f"approval: {'freigegeben' if decision else 'abgelehnt'}"],
      }


  app = graph.compile(checkpointer=get_checkpointer())
  ```
* **Tipp 4 (Musterlösung):**

```python
from langgraph.graph import END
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
```

**Erwartetes Ergebnis:** Bei einem gültigen Plan pausiert der Graph an `approval`; die Oberfläche zeigt den gespeicherten Checkpoint, die geplanten Änderungen und den Status „Wartet auf Freigabe“. Nach Ablehnung wird nichts in OpenProject geschrieben. Nach ausdrücklicher Freigabe setzt der Client-Runner den Graphen über `thread_id` und `Command(resume=True)` fort, prüft Projektstand, Projektzuordnung und Gültigkeit erneut und zeigt bei Erfolg die Zahlen für erstellte, geänderte, abgebrochene und bereits angewendete Arbeitspakete.

**Lerneffekt:** Du trennst technische Validierung von menschlicher Freigabe, nutzt `interrupt()` und einen SQLite-Checkpointer für fortsetzbare Workflows und schützt Schreiboperationen gegen veraltete Projektstände.