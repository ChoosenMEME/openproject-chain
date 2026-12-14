# Aufgaben im Workshop

Die Aufgaben verwenden den tatsächlichen Stand deines zugewiesenen OpenProject-Projekts. Dein persönlicher OpenProject-API-Key bleibt auf deinem Gerät. Alle Dateien liegen im Ordner `workspace/` und werden lokal ausgeführt.

## 1A – MCP-Agent beobachten

`workspace/task_1a.py` ist vollständig vorbereitet. Starte die Aufgabe und beobachte die Antwort sowie die tatsächlich verwendeten MCP-Tools. Es ist kein eigener Code nötig.

## 1B – Strukturierte Ausgaben

Ergänze in `workspace/task_1b.py` die beiden Textfelder des Pydantic-Modells. Verwende `llm.with_structured_output(Recommendation)`, rufe das Modell für jeden Betreuerkommentar mit `invoke()` auf und übermittle die Ergebnisse mit `emit()`.

## 2A – LCEL

Verbinde in `workspace/task_2a.py` die vier vorbereiteten Runnables mit `|`. `RunnablePassthrough.assign()` ergänzt jeweils ein Zwischenergebnis; `invoke()` führt die fertige Chain aus. Ein fachlich ungültiger Plan erscheint als Validierungsbefund und wird hier nicht automatisch korrigiert.

## 2B – LangGraph

Verbinde in `workspace/task_2b.py` die Nodes mit `add_edge()` und `add_conditional_edges()`. Die Entscheidungsfunktion beendet einen gültigen Plan oder stoppt nach vier Revisionen. Andernfalls führt sie zu `revise` zurück.

## 2C – Freigabe und Checkpoints

Ergänze in `workspace/task_2c.py` `interrupt()` und `compile(checkpointer=...)`. Der pausierte Graph kann nach einem Neustart fortgesetzt werden. Änderungen in OpenProject erfolgen erst nach der ausdrücklichen Freigabe in der Weboberfläche und einer erneuten Prüfung des Projektstands.

Jede Programmieraufgabe bietet drei gestufte Tipps und eine Musterlösung in der Weboberfläche. Diese werden erst nach deiner Freischaltung vom Workshop-Server geliefert. Dein eigener Code wird dadurch nicht überschrieben.
