# AGENTS.md — OpenProject-Chain

## Überblick & Architektur

OpenProject-Chain ist eine zweigeteilte Workshop-Plattform für KI-Agenten mit **LangChain** und **LangGraph** auf Basis von **OpenProject 18** (MCP + REST):

- **Workshop-Server (`src/openproject_chain/server/`)**: Zentrale FastAPI-Anwendung mit SQLite-Persistenz (`database.py`), Teilnehmerverwaltung, Aufgaben-Freischaltung (Progressive Unlock), SSE-Broadcaster (`sse.py`), Umfragen (`polls.py`, `poll_routes.py`), OpenProject-Seeding/Reset (`provisioning.py`, `clients/seeding.py`) und Dozenten-Cockpit (`/instructor`, `ui_routes.py`).
- **Teilnehmer-Client (`src/openproject_chain/client_web/`)**: Lokale FastAPI-Anwendung für Teilnehmende mit verschlüsselter lokaler Session- und API-Key-Ablage (`session_store.py`), lokalem `workspace/` (`workspace.py`), Subprozess-Runner (`execution.py`, `worker.py`) und sicherem 2C-Write-Guard (`apply_plan.py`).
- **Öffentliche Workshop-Schnittstelle (`src/workshop/__init__.py`)**: Kapselt Infrastruktur (SAIA-/LLM-Credentials, OpenProject-MCP-Verbindung, Sicherheits-Checks, Event-Protokollierung), während die zentralen LangChain- und LangGraph-APIs in den Aufgabendateien sichtbar bleiben.

### Öffentliche `workshop`-Exports

- `get_llm()`, `get_mcp_tools(*names)` (`"work_packages"`, `"comments"`)
- `project.get_context()`, `project.get_comments()`
- `PlanState`, `initial_state()`, `generate_plan`, `validate_node`, `revise_plan`, `check_plan_rules`
- `build_planning_graph()`, `get_checkpointer()`, `apply_plan_to_openproject`
- `emit`, `emit_trace`, `emit_graph`

---

## Aufgaben 1A–2C (LangChain & LangGraph)

Starter-Dateien liegen unter `src/openproject_chain/starters/` und werden beim Client-Start nach `workspace/task_1a.py` bis `workspace/task_2c.py` initialisiert (ohne bestehende Dateien zu überschreiben):

1. **1A (`task_1a.py`) – LangChain Agent & `@tool`**:
   - Vorgabe: `days_until(deadline_iso: str) -> int` (Berechnung), `mcp_tools`, `PROMPT`, `emit_trace(result["messages"])`.
   - TODOs: `@tool` + Docstring, `create_agent(model=get_llm(), tools=[*mcp_tools, days_until], system_prompt=...)`, `agent.invoke({"messages": [("user", PROMPT)]})`.
   - Runner prüft: `days_until` ist `BaseTool` mit nicht-leerer `description`, `create_agent` genutzt, erfolgreicher MCP-Aufruf (`search_work_packages`), keine Tool-Fehler, finale `AIMessage`.
2. **1B (`task_1b.py`) – Prompt-Pipeline & Pydantic**:
   - Vorgabe: `Recommendation(BaseModel)` mit `recommendation: str` und `priority: Literal["hoch", "mittel", "niedrig"]`, Kommentarschleife mit `emit(result, source=comment)`.
   - TODOs: `needs_scope_change: bool`, `ChatPromptTemplate.from_messages(...)`, `chain = prompt | get_llm().with_structured_output(Recommendation)`, `chain.invoke(...)`.
   - Runner prüft: alle 3 Felder/Typen, `ChatPromptTemplate` genutzt, pro Kommentar valides Ergebnis mit `source=comment` (oder sauberer Leerzustand).
3. **2A (`task_2a.py`) – LangGraph State, Reducer & eigene Node**:
   - Vorgabe: `PlanState(TypedDict)` inkl. `history: Annotated[list[str], operator.add]`, `validate_node` mit `issues = check_plan_rules(state["plan"])`, `initial_state`, `emit_graph(app, result)`.
   - TODOs: State-Delta in `validate_node` (`issues`, `valid`, `history`), linearer `StateGraph(PlanState)` (`START -> generate -> validate -> END`).
   - Runner prüft: `operator.add`-Reducer auf `history`, `len(result["history"]) >= 2`, linearer Graph ohne Zyklus, `plan` und `valid: bool` vorhanden.
4. **2B (`task_2b.py`) – LangGraph Zyklus & `recursion_limit`**:
   - TODOs: `decide(state)` (`END` bei `valid` oder `revisions >= 4`, sonst `"revise"`), `"revise"`-Node + `"revise" -> "validate"`, `add_conditional_edges("validate", decide, ["revise", END])`, `app.invoke(initial_state(), config={"recursion_limit": 12})`.
   - Runner prüft: Unit-Check auf `decide`, Zyklus + Conditional Edge, kein `GraphRecursionError`, `revisions <= 4`.
5. **2C (`task_2c.py`) – LangGraph `interrupt()`, Checkpointer & Routing**:
   - Vorgabe: `build_planning_graph()`, `route_after_validate`, `after_approval`, Nodes `"approval"` und `"apply"`, alle Kanten.
   - TODOs: `interrupt(...)` in `approval_node`, `app = graph.compile(checkpointer=get_checkpointer())`.
   - Runner steuert Phase 1 bis `__interrupt__` und Phase 2 nach Benutzer-Klick via `Command(resume=decision)` mit `WORKSHOP_ALLOW_APPLY=true`.

---

## Gestufte Tipps (Stufen 1–4)

- Alle 5 Aufgaben (`1A`–`2C`) haben **4 gestufte Tipps** in `server_resources/help.py` (`HINTS` für Stufen 1–3, `SOLUTIONS` für Stufe 4).
- **Tipp 4 enthält die vollständige Musterlösung** (kein separater Musterlösungs-Button im Client).
- Das Freischalten erfolgt streng sequenziell (`1 -> 2 -> 3 -> 4`) über `/api/v1/client/tasks/{task_id}/hints/{number}` und überschreibt niemals die lokale Datei unter `workspace/`.

---

## OpenProject-Projekt-Reset-Workflow

- Teilnehmende können im Client-Dashboard über **„OpenProject-Projekt-Reset anfragen“** (`POST /project/reset-request` -> `POST /api/v1/client/project-reset`) einen Reset ihres zugewiesenen Projekts anfragen.
- Eingehende Anfragen erscheinen live per SSE (`project_reset_requested`) im Instructor-Dashboard (`/instructor#reset-requests-section`).
- Dozierende können Anfragen per Klick **ausführen** (`POST /instructor/reset-requests/{id}/execute`) oder **ablehnen** (`POST /instructor/reset-requests/{id}/reject`).
- Die Ausführung ruft `prov.seed_project(req.project_id, "stage_1")` ausschließlich für dieses eine Projekt idempotent auf und benachrichtigt den Client per SSE (`project_reset_completed`).
- Laufende oder pausierte 2C-Checkpoints (`task_2c_pending_{participant_id}.json`) werden nach einem Reset als veraltet markiert und vor einer Freigabe blockiert.

---

## UI-Designsystem & Layout-Regeln

- Verbindliche Design-Vorgaben: `docs/DESIGN.md` und `docs/design.css` (Sand & Burgundy, Light Mode als Standard, optionaler Dark Mode über `data-theme="dark"`).
- `docs/design.css` und `src/openproject_chain/ui/static/design.css` **müssen byte-identisch sein** (automatisch geprüft durch `tests/unit/test_ui_design_compliance.py`).
- Keine externen CSS-Frameworks (kein Tailwind/Bootstrap), keine externen CDNs, keine Hardcoded-Hex-Farben in `<style>` oder `style="..."`, keine Unicode-Emojis als Funktions-Icons (nur SVG-Icons über `partials/icons.html`).
- Hauptcontainer (`.ds-content`): breit (`max-width: min(1600px, 94vw)`).
- Aufgabenansicht (`client/task.html`): Code-Fenster links und gestufte Tipps (1–4) als feste Seitenleiste rechts (`.task-workspace-grid` / `.task-hints-sidebar`), responsiv untereinander unter `1100px`.
- Instructor-Fortschrittsmatrix (`instructor/dashboard.html`): kompakte Tabelle mit `table-layout: fixed` (`.opc-matrix-table`), mehrzeiliger Kürzung langer Projekttitel (`.opc-truncate-2` + `title`-Tooltip) und kompakten Status-Badges ohne horizontales Scrollen.

---

## Sicherheitsregeln

- Niemals `.env*`, API-Keys, Passwörter oder reale Secrets committen.
- Aufgaben 1A–2B arbeiten strikt lesend.
- Schreibvorgänge in OpenProject sind ausschließlich in Aufgabe 2C nach expliziter Freigabe im UI (`WORKSHOP_ALLOW_APPLY=true`), erneuter Projektstand- und Projektzuordnungsprüfung sowie Validitätsprüfung (`apply_approved_plan`) erlaubt.

---

## Verifikation

Vor jedem Commit ausführen:

```bash
uv run ruff check src tests
uv run ruff check --fix .
uv run ruff format .
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run mypy src tests
uv run pytest tests/unit tests/integration -q

```
