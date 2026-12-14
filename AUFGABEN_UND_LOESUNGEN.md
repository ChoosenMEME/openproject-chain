# Aufgaben und Lösungen im Workshop

Diese Aufgaben arbeiten mit dem aktuellen Stand des zugewiesenen OpenProject-Kursprojekts. Daher unterscheiden sich Themen, Arbeitspakete, Kommentare und Pläne je nach Person und Ausführungszeitpunkt. Die unten beschriebenen Ergebnisse nennen die erwartete **Form und Funktion**, keine festen Projektdaten.

## So arbeitest du mit den Aufgaben

1. Öffne die freigeschaltete Aufgabenseite und die dort angezeigte Datei unter `workspace/` in deinem lokalen Projektordner.
2. Ergänze die TODOs und speichere die Datei. Die schreibgeschützte Codeansicht auf der Seite aktualisiert sich; **Speichern führt keinen Code aus**.
3. Klicke auf **Ausführen**. Die Aufgabe läuft lokal auf dem Client. Die Seite zeigt das Ergebnis, den Bearbeitungsstatus und bei Bedarf das technische Ausführungsprotokoll.
4. Bei einem Fehler prüfe die Fehlermeldung unter dem Ergebnis. Ein geändertes Programm macht ein früheres Ergebnis „veraltet“, bis du es erneut ausführst.

Vorhandene Dateien werden beim Start nicht überschrieben. **Auf Starter zurücksetzen** verwirft Änderungen nur nach Bestätigung. Für 1B, 2A, 2B und 2C gibt es drei gestufte Tipps und eine Musterlösung in der Oberfläche. Deren Freischaltung ändert deine Datei nicht. Der persönliche OpenProject-API-Key bleibt auf dem Client. Die Aufgaben 1A bis 2B lesen Projektdaten; Schreibvorgänge in OpenProject sind erst in 2C nach einer gesonderten Freigabe in der Oberfläche möglich.

Die folgenden Musterlösungen entsprechen dem derzeitigen Aufgabenstand. Wenn du bereits Code in `workspace/` ergänzt hast, kann deine Datei vom ausgelieferten Starter abweichen.

## 1A – MCP-Agent beobachten

**Auftrag:** Starte die vollständig vorbereitete Datei `workspace/task_1a.py`. Lies die Antwort zum Stand deiner Bachelorarbeit und öffne die Daten der tatsächlich verwendeten MCP-Tools. Hier musst du keinen Code ergänzen.

**Vorbereiteter Code:**

```python
from workshop import agent, tools

prompt = """
Analysiere den aktuellen Stand meiner Bachelorarbeit.
Welche Aufgaben sind abgeschlossen?
Welche Aufgaben sind noch offen?
Welches Betreuerfeedback liegt vor?
"""

answer = agent(
    prompt,
    tools=[tools.get_work_packages, tools.get_comments],
)

print(answer)
```

**Erwartetes Ergebnis:** Eine als Markdown dargestellte Zusammenfassung mit abgeschlossenen und offenen Arbeitspaketen sowie vorhandenem Betreuerfeedback. Die Seite zeigt außerdem die verfügbaren Tools, die Reihenfolge der MCP-Aufrufe und deren Projektdaten. Der genaue Text hängt vom Projekt ab. „Erfolgreich abgeschlossen“ setzt voraus, dass Arbeitspakete abgerufen wurden und kein Tool-Aufruf fehlgeschlagen ist.

**Lerneffekt:** Du erkennst den Unterschied zwischen einer Agentenantwort und den Daten, auf denen sie beruht. An den Tool-Aufrufen kannst du prüfen, ob der Agent das richtige Projekt und die relevanten Kommentare tatsächlich gelesen hat.

## 1B – Betreuerkommentare strukturiert auswerten

**Auftrag:** Ergänze in `workspace/task_1b.py` die Textfelder `recommendation` und `priority` im Pydantic-Modell. Erzeuge mit `llm.with_structured_output(Recommendation)` ein Modell für strukturierte Antworten. Analysiere jeden geladenen Kommentar mit `invoke()` und übermittle die Antwort mit `emit(result, source=comment)`.

**Musterlösung:**

```python
from pydantic import BaseModel
from workshop import emit, llm, project

comments = project.get_comments()

class Recommendation(BaseModel):
    recommendation: str
    priority: str

model = llm.with_structured_output(Recommendation)
for comment in comments:
    result = model.invoke(f"Analysiere den Betreuerkommentar: {comment.body}")
    emit(result, source=comment)
```

**Erwartetes Ergebnis:** Eine Tabelle mit Arbeitspaket, Originalkommentar, Empfehlung und Priorität für jeden geladenen Kommentar. Die Quelle bleibt durch `source=comment` mit der Empfehlung verknüpft. „Erfolgreich abgeschlossen“ erfordert ein strukturiertes Modell mit beiden Feldern und mindestens ein ausgegebenes Ergebnis pro Kommentar. Sind keine Kommentare vorhanden, zeigt die Seite den Leerzustand „keine Kommentare“.

**Lerneffekt:** Du verwendest Pydantic als überprüfbares Ausgabeschema für ein Sprachmodell und lernst, generierte Aussagen auf ihren konkreten Ursprung zurückzuführen. Inhalt und Priorität müssen trotzdem fachlich geprüft werden.

## 2A – Planungsschritte mit LCEL verbinden

**Auftrag:** Verbinde in `workspace/task_2a.py` die vorbereiteten Runnables mit `|`. Jeder Schritt ergänzt den bisherigen Zustand mit `RunnablePassthrough.assign()`: zuerst die Methode, dann die Forschungsfrage, den Plan und schließlich den Validierungsbericht. Führe die Chain mit dem Projektkontext aus.

**Musterlösung:**

```python
from langchain_core.runnables import RunnablePassthrough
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
```

**Erwartetes Ergebnis:** Die Seite zeigt den OpenProject-Kontext, eine alternative Forschungsmethode ohne neue Interviews, eine passende Forschungsfrage, den Projektplan und dessen Validierung. Die Validierung nennt unter anderem Aufwand, kritischen Pfad und Puffer. Ein fachlich ungültiger Plan erscheint als Befund; diese Aufgabe korrigiert ihn noch nicht automatisch. „Erfolgreich abgeschlossen“ bestätigt hier die ausgeführte LCEL-Struktur und die vorhandenen Ausgaben, nicht automatisch die fachliche Gültigkeit des Plans.

**Lerneffekt:** Du siehst, wie Daten durch eine LCEL-Chain fließen und wie `assign()` Zwischenergebnisse ergänzt, ohne den bisherigen Kontext zu verlieren. Außerdem unterscheidest du technische Ausführung von fachlicher Planvalidierung.

## 2B – Validierung und Überarbeitung mit LangGraph steuern

**Auftrag:** Ergänze in `workspace/task_2b.py` die Entscheidungsfunktion und die fehlenden Kanten. Nach `validate` endet der Graph bei einem gültigen Plan oder nach vier Überarbeitungen. Sonst führt er zu `revise`; danach wird erneut validiert.

**Musterlösung:**

```python
from langgraph.graph import END, START, StateGraph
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
```

**Erwartetes Ergebnis:** Die Seite zeigt die Graphkanten, die tatsächlich durchlaufenen Nodes, die Zahl der Revisionen und den finalen Gültigkeitswert. Bei einem sofort gültigen Plan läuft `generate → validate → END`. Bei Validierungsfehlern wiederholt sich `revise → validate` bis zur Gültigkeit oder maximal vier Revisionen. Auch wenn der Graph technisch korrekt endet, kann der finale Plan nach vier Revisionen noch ungültig sein.

**Lerneffekt:** Du modellierst eine bedingte Schleife mit expliziter Abbruchbedingung. Die angezeigten Nodes machen sichtbar, welche Route der Graph tatsächlich genommen hat und warum unbegrenzte Überarbeitungen vermieden werden.

## 2C – Menschliche Freigabe und Checkpoint

**Auftrag:** Ergänze in `workspace/task_2c.py` einen `interrupt()` in der Freigabe-Node und kompiliere den vorbereiteten Graphen mit dem SQLite-Checkpointer. Starte die Aufgabe, prüfe den angezeigten Plan und entscheide dann in der Oberfläche über **Freigeben und übernehmen** oder **Ablehnen**.

**Musterlösung:**

```python
from langgraph.types import interrupt
from workshop import build_graph, checkpointer

def approval(state):
    decision = interrupt({"question": "Plan übernehmen?", "plan": state["plan"]})
    return {"approved": decision}

graph = build_graph(approval=approval)
app = graph.compile(checkpointer=checkpointer)
```

**Erwartetes Ergebnis:** Bei einem gültigen Plan hält der Graph an der Freigabe an. Die Seite zeigt den gespeicherten Checkpoint und die geplanten Änderungen; der Status lautet zunächst „Wartet auf Freigabe“. Nach Ablehnung wird nichts in OpenProject übernommen. Nach ausdrücklicher Freigabe setzt der Checkpointer den Graphen fort. Vor dem ersten Schreibvorgang werden der aktuelle Projektstand, die Projektzuordnung und die Plangültigkeit erneut geprüft. Bei Erfolg zeigt die Seite die Zahlen für erstellte, geänderte, abgebrochene und bereits angewendete Arbeitspakete. Hat sich das Projekt zwischen Planung und Freigabe geändert, muss die Planung neu gestartet werden. Ein Plan, der auch nach vier Revisionen ungültig bleibt, erreicht die Freigabe nicht.

**Lerneffekt:** Du trennst eine technische Graphentscheidung von der Zustimmung einer Person. `interrupt()` und der Checkpointer machen den Zustand über einen Neustart hinweg fortsetzbar; die erneute Prüfung schützt vor dem Anwenden eines inzwischen veralteten Plans.
