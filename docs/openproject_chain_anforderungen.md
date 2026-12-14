# Technische Spezifikation & Implementierungsauftrag: OpenProject-Chain

> **Hinweis für den Coding Agent:** Dieses Dokument ist die verbindliche, vollständige Spezifikation für das Projekt `OpenProject-Chain`. Arbeite die Implementierung strikt entlang der in **Abschnitt 8** definierten Meilensteine ab, erstelle nach jedem abgeschlossenen und getesteten Schritt einen eigenen Git-Commit und halte bei allen Webinterfaces (Instructor & Client) zwingend [docs/DESIGN.md](DESIGN.md) und [docs/design.css](design.css) ein. Pfadangaben in diesem Dokument beziehen sich auf das Repository-Root.

| Metadatum | Spezifikation |
| :--- | :--- |
| **Projektname** | `OpenProject-Chain` |
| **Architekturtyp** | Hybride Client-Server-Anwendung (Zentraler Workshop-Server + Lokale Teilnehmer-Clients mit Webinterface & CLI) |
| **Workshop-Server** | `https://dswvi.dynv6.net` (Instructor-Webinterface, Teilnehmerverwaltung, Live-Aufgabenfreischaltung via SSE) |
| **Zielsystem** | Externes **OpenProject 18** (konfigurierbare `OPENPROJECT_BASE_URL`), primär über den **offiziellen OpenProject-18-MCP-Server** (`/mcp`), ergänzend über die REST-API v3 |
| **Laufzeitumgebung** | Python 3.12+, Docker / Docker Compose (ausschließlich Live-Betrieb) |
| **Kerntechnologien** | FastAPI + HTMX/Jinja2, Offizielles MCP Python-SDK, LangChain (LCEL, Pydantic v2), LangGraph, SQLite-Checkpointer |
| **CI/CD & Registry** | GitHub Actions (Tests/Linting + Build & Publish der Docker-Images nach `ghcr.io`) |
| **UI-Design** | Verbindliches Designsystem (**Sand & Burgundy**) gemäß [docs/DESIGN.md](DESIGN.md) und [docs/design.css](design.css) |

---

## 1. Projektziel & Verbindliche Leitplanken

`OpenProject-Chain` vermittelt praktisch KI-Agenten, LangChain und LangGraph anhand eines durchgängigen Projektmanagementszenarios. Das System besteht aus drei Komponenten:

1. **Zentraler Workshop-Server (`https://dswvi.dynv6.net`):** Stellt das Instructor-Webinterface bereit, verwaltet vorbereitete OpenProject-Projektplätze und selbst gewählte Teilnehmernamen, schaltet Aufgaben (`1A`–`2C`) live per SSE frei, liefert OpenProject-Basis- und Szenario-Parameter per Bootstrap (strikt ohne API-Keys) an Clients aus und steuert OpenProject-Szenarien.
2. **Lokaler Client (`http://localhost:8080`):** Läuft lokal beim Teilnehmer (mit Python `venv` oder Docker), nutzt ausschließlich den persönlichen OpenProject-API-Key des Teilnehmers, führt die Python-Workflows (`1A`–`2C`) aus, persistiert SQLite-Checkpoints und Side-Effect-Logs lokal und bietet ein Client-Webinterface (zusätzlich zur CLI).
3. **Externes OpenProject 18:** Läuft unabhängig unter eigener `OPENPROJECT_BASE_URL` (nicht unter `dswvi.dynv6.net`).

### Unveränderliche Rahmenbedingungen

1. **Reiner Live-Betrieb:** Im Produktivcode sind keine Mock-Responses, Fake-LLMs oder künstlich injizierten Fehler zulässig (Mocks ausschließlich in `tests/unit/`).
2. **Kein künstliches Scheitern:** In Aufgabe 2A entsteht ein Validierungsfehler ausschließlich durch reale Regelverstöße im LLM-Output (z. B. Kritischer Pfad oder Gesamtaufwand `> 30 AT`).
3. **Mandantentrennung:** Schreibzugriffe außerhalb der zugewiesenen `project_id` werden technisch im Client blockiert (`PermissionError`).
4. **Lauffähigkeit ohne Docker & Containerisierung:** Server und Client laufen sowohl direkt in einer lokalen Python-`venv` (`DATA_DIR=./data`) als auch über Docker Compose (`DATA_DIR=/app/data`).
5. **Konfigurierbares LLM-Backend:** OpenAI-kompatible Schnittstelle (`base_url`, `api_key`, `model`).
6. **Strikte Designsystem-Konformität ([docs/DESIGN.md](DESIGN.md) und [docs/design.css](design.css)):** Beide Webinterfaces (Instructor & Client) nutzen **ausschließlich** die gemeinsame CSS-Datei (Palette *Sand & Burgundy*, `.ds-*`-Komponentenklassen) als globale Basis. Keine parallelen CSS-Frameworks (kein Tailwind/Bootstrap), keine Inline-Hexwerte, keine Verläufe/Glassmorphism, keine Emojis als Funktionssymbole (stattdessen Outline-SVG-Icons `.ds-icon`, 18 px, Strichstärke 1,75).

---

## 2. Client-Server-Architektur, Webinterfaces & Authentifizierung

### 2.1 Teilnehmer-Selbstregistrierung & persönlicher OpenProject-API-Key

1. **Erster Aufruf (`http://localhost:8080`):** Existiert `DATA_DIR/client_session.json` nicht, zeigt das Client-UI eine zentrierte `.ds-card` mit **Anzeigename** und einer Auswahl noch freier, vorbereiteter Projekte. Der OpenProject-API-Key wird hier nicht benötigt.
2. **Anmeldung:** `POST https://dswvi.dynv6.net/api/v1/client/login` sendet `{"display_name": "...", "project_id": 123}` für die Erstanmeldung oder nur den bekannten Namen bei der erneuten Anmeldung. Der persönliche OpenProject-API-Key wird nie an den Workshop-Server gesendet.
3. **Server-Verarbeitung:** Ein neuer Name übernimmt atomar einen noch freien Projektplatz. Bereits bekannte Namen werden case-insensitiv angemeldet. Ein vergebenes Projekt oder eine aktive Session liefert HTTP `409`. Bei Erfolg werden `session_token` (Bearer), `openproject` (ohne API-Key), `scenario` und `unlocked_tasks` zurückgegeben.
4. **Lokale Persistenz & Verbindungsprüfung:** `session_token` und Bootstrap-Daten werden lokal in `DATA_DIR/client_session.json` gespeichert. Den persönlichen `openproject_api_key` tragen Teilnehmende später unter `/settings` ein; er bleibt lokal. Vor Task-Runs prüft der Client per REST v3 Zugriff auf die zugewiesene `project_id` und zeigt bei `401`/`403` eine klare Fehlermeldung unter `/settings`.
5. **Folgeaufrufe:** Authentifizierung am Workshop-Server per `Authorization: Bearer <session_token>`.
6. **Gerätewechsel:** Der Dozent setzt im Instructor-UI die aktive Session des Teilnehmers zurück (`session_token_hash = NULL`), sodass eine erneute Anmeldung auf einem neuen Gerät möglich ist.

### 2.2 Instructor-Webinterface (`https://dswvi.dynv6.net/instructor`)

Aufgebaut mit `.ds-shell`, `.ds-sidebar`, `.ds-header` und `.ds-content`, geschützt durch Admin-Login (`INSTRUCTOR_USERNAME` / `INSTRUCTOR_PASSWORD_HASH`, Session-Cookie):

* **Aufgaben-Freischaltung (Progressive Unlock):** Einzelschalter für `1A`, `1B`, `2A`, `2B`, `2C` mit sofortigem SSE-Push an alle Clients.
* **Manuelle Teilnehmerverwaltung:** Formular zum Anlegen (`display_name`, `openproject_project_id`, optional Identifier/Name), `.ds-table` aller Teilnehmer + Session-Status (`Aktiv` / `Offen`), Dialog *Bearbeiten*, Button *Session zurücksetzen* (für Gerätewechsel) sowie Löschen (mit `.ds-dialog`-Bestätigung).
* **CSV-Provisionierung (`scripts/provision_from_csv.py` / `openproject-chain provision-csv`):** Idempotente Anlage von OpenProject-Benutzern (`users.csv`), Projekten mit je einer Zeile (`projects.csv`), Mitgliedschaften mit zentraler Rolle `Project admin` und Arbeitspaketen (`work_packages.csv`) inkl. `--dry-run` und optionalem `--sync-server-db`.
* **OpenProject-Szenario-Steuerung:** Ein-Klick-Aktionen für `Seed Stage 1`, `Seed Stage 2` und `Reset` (einzeln oder für alle Projekte).
* **Live-Fortschrittsmatrix:** Echtzeit-`.ds-table` *Teilnehmer × Aufgabenstufe* mit `.ds-status`-Badges (`Gesperrt`, `Bereit`, `progress` für *Läuft*, `danger` für *Validierungsfehler*, `warning` für *Wartet auf HITL*, `success` für *Abgeschlossen*).
* **Plenums-Vergleichsansicht:** Aggregierte Übersicht der gewählten Forschungsmethoden, Aufwände und Puffer aus 2B/2C (tabellarische Ziffern via `.ds-metric`).

### 2.3 Client-Webinterface (`http://localhost:8080`)

Identische `.ds-shell`-Struktur mit `.ds-sidebar` (Aufgaben-Navigation + Link auf `/settings` + Teilnehmerprofil in `.ds-profile`) und `.ds-header` (inkl. Light/Dark-Mode-Umschalter `html[data-theme]`):

* **Lokale Einstellungen (`/settings`):** Nachträgliches Ändern und Prüfen des persönlichen OpenProject-API-Keys, Verbindungsprüfung gegen die zugewiesene `project_id` und lokales Abmelden.
* **Dynamische Navigation:** Zeigt nur freigeschaltete Aufgaben als aktiv (`aria-current="page"`); gesperrte Stufen erscheinen deaktiviert mit Hinweis *„Wartet auf Freischaltung durch Dozenten“*.
* **Offline-Fallback:** Caching des letzten Freischaltungs- und Konfigurationsstands in `DATA_DIR/client_state_cache.json`.
* **Aufgabe 1A & 1B:** Start-Buttons (`.ds-btn-primary`), Live-Protokoll der MCP-Tool-Calls (1A), strukturiertes Pydantic-JSON mit `.ds-status`-Validierungs-Badges (1B) und Side-by-Side-Vergleich in `.ds-grid`.
* **Aufgabe 2A & 2B (HITL im Browser):** Anzeige von aktuellem LangGraph-Node, Revisionszähler (`Revision 2/4`) und `ValidationIssue`-Liste. Bei `human_approval` / `human_escalation`: Anzeige des konkreten **OpenProject-Diffs** (`CREATE`/`UPDATE`/`CANCEL`) in `.ds-table` und Aktionsbuttons (**Freigeben** `.ds-btn-primary`, **Mit Feedback überarbeiten** `.ds-btn`, **Abbrechen** `.ds-btn-danger`).
* **Aufgabe 2C (Time-Travel-Explorer):** Interaktive `.ds-table` der lokalen `checkpoints.sqlite` mit Aktionen (**Resume**, **Replay**, **Fork mit neuer Methode** via `.ds-dialog`) sowie gerenderte 8-Kriterien-Vergleichstabelle.

### 2.4 Verbindlicher API-Vertrag (`https://dswvi.dynv6.net`)

| Methode & Pfad | Auth | Funktion |
| :--- | :--- | :--- |
| `GET /api/v1/client/available-projects` | Offen | Noch freie, vorbereitete Projekte für die Erstanmeldung |
| `POST /api/v1/client/login` | Offen (Rate-Limit) | Selbst gewählten `display_name` mit freiem `project_id` registrieren oder mit bekanntem Namen anmelden; liefert `session_token`, OpenProject-18-Basisdaten (ohne API-Key), Szenario-Parameter & `unlocked_tasks` |
| `GET /api/v1/client/bootstrap` | Bearer | Liefert aktuelle OpenProject-18-Config (ohne API-Key), Szenario-Parameter & `unlocked_tasks` |
| `GET /api/v1/client/events` | Bearer | SSE-Stream (`task_unlocked`, `task_locked`, `announcement`) |
| `POST /api/v1/client/runs` | Bearer | Meldet Run-Status, Validierung, Methode, Aufwand, Puffer & Dauer |
| `GET /api/v1/instructor/dashboard` | Instructor-Session | Teilnehmer-Matrix, Task-States, Plenumsdaten |
| `POST /api/v1/instructor/participants` | Instructor-Session | Teilnehmer manuell anlegen (`display_name`, `project_id`) |
| `PATCH /api/v1/instructor/participants/{id}` | Instructor-Session | Teilnehmer / Projektzuweisung bearbeiten |
| `POST /api/v1/instructor/participants/{id}/reset-session` | Instructor-Session | Aktive Client-Session für Gerätewechsel zurücksetzen |
| `DELETE /api/v1/instructor/participants/{id}` | Instructor-Session | Teilnehmer löschen |
| `PATCH /api/v1/instructor/tasks/{task_id}` | Instructor-Session | Freischalten/Sperren (`{"unlocked": true|false}`) |
| `POST /api/v1/instructor/seed` | Instructor-Session | Triggert `stage_1`, `stage_2` oder `reset` für ausgewählte/alle Projekte |

---

## 3. Technologie-Stack, OpenProject-18-MCP & Konfiguration

### 3.1 Technologie-Stack

* **Python `3.12+`**, Paketmanager **`uv`** (`uv.lock`), Linter **`ruff`**, Tests **`pytest`**.
* **Web-UI & API:** `fastapi`, `uvicorn`, `jinja2`, `sse-starlette`, HTMX + **`design.css`** (keine separate Node.js-Build-Pipeline, keine externen Font-CDNs).
* **LLM & Orchestrierung:** `openai` (1A), `langchain-openai`, `langchain-core`, `langgraph`, `langgraph-checkpoint-sqlite`, `pydantic >= 2.10`, `pydantic-settings`.
* **MCP & HTTP:** `mcp` (offizielles Python-SDK, Streamable HTTP / SSE), `httpx`.
* **Plan-Logik & CLI:** `networkx` (DAG/CPM), `typer`, `rich`.
* **Persistenz:** SQLite 3 (Server: `DATA_DIR/server.sqlite`; Client: `DATA_DIR/checkpoints.sqlite`, `DATA_DIR/side_effects.sqlite`, `DATA_DIR/client_session.json`; Standard `DATA_DIR=./data`, in Docker `/app/data`).

### 3.2 OpenProject-18-Anbindung (MCP-first + REST-API v3 ergänzend)

* **Aufgabe 1A (Autonomes MCP):** Das LLM erhält die offiziellen OpenProject-18-MCP-Tools (`<OPENPROJECT_BASE_URL>/mcp`) direkt als Tool-Definitionen im nativen Loop.
* **Aufgaben 1B–2C (Programmatisches MCP):** Deterministische Python-Nodes (`load_project_context`, `apply_to_openproject`) rufen die offiziellen MCP-Tools gezielt per `mcp`-SDK auf:
  * Lesen: `search_work_packages` (Expanded-Modus + vollständige Paginierung), `list_work_package_comments`, `list_work_package_relations`, `list_statuses`.
  * Schreiben (nur nach HITL & Side-Effect-Guard): `get_work_package_form`, `create_work_package`, `update_work_package`, `create_work_package_relation`, `update_work_package_relation`, Delete-Relation-Tool, `create_work_package_comment`.
* **Ergänzende REST-API v3:** Für CSV-Provisionierung (Benutzer, Projekte, Mitgliedschaften, WPs), Hard-Reset (`DELETE /api/v3/work_packages/{id}`) und Client-Zugriffsprüfung (`GET /api/v3/projects/{id}`).
* **Zeiteinheiten & Retries:** `1 AT = 8,0h` (`PT8H`), zentrale Konverter `hours_to_iso8601()` / `iso8601_to_hours()`. Exponential-Backoff-Retries (max. 3x) **nur** auf lesende Calls, niemals auf Schreib-Calls.

### 3.3 Konfigurationsdateien

**Workshop-Server (`.env.server.example`):**
```dotenv
OPENPROJECT_BASE_URL=https://your-openproject18-instance.example.com
OPENPROJECT_API_KEY=replace_with_openproject_admin_api_key

INSTRUCTOR_USERNAME=instructor
INSTRUCTOR_PASSWORD_HASH=replace_with_password_hash
SESSION_SECRET_KEY=replace_with_random_secret_key

# Optionales aktuelles Szenariodatum (Code-Default: 2026-12-15)
# SCENARIO_CURRENT_DATE=2026-12-15
```

**Teilnehmer-Client (`.env.client.example`) – bewusst minimal:**
```dotenv
WORKSHOP_SERVER_URL=https://dswvi.dynv6.net
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=your_llm_api_key
LLM_MODEL=gpt-4o
# OPENPROJECT_API_KEY=your_personal_openproject_api_key  # alternativ direkt im Webinterface eingeben
```

LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=your_llm_api_key
LLM_MODEL=gpt-4o
LLM_TEMPERATURE=0.2
LLM_STRUCTURED_OUTPUT_METHOD=json_schema
```

---

## 4. Gemeinsames Anwendungsszenario & Seed-Daten

* **Thema:** *„Potenziale und Grenzen des Einsatzes künstlicher Intelligenz zur Prozessoptimierung in der öffentlichen Verwaltung“*
* **Zeitmodell:** `SCENARIO_CURRENT_DATE` ist der 15.12.2026. `WP-01` bis `WP-03` umfassen 15 AT abgeschlossene Vorarbeit ab 24.11.2026. Der Antrag wird am 07.12.2026 eingereicht (`WP-11`, Meilenstein); die Genehmigungswoche vom 08.12. bis 14.12.2026 (`WP-12`) läuft parallel zur Arbeit an `WP-03` und hat 0 AT Arbeitsaufwand. Die feste Abgabefrist ist **63 Kalendertage nach Antragseinreichung**, also der 08.02.2027 (`WP-10`). Ab 15.12. gibt es bis dahin 40 Wochentage; das **Planungsbudget** für offene Arbeitspakete bleibt auf 30 AT begrenzt.
* **Kapazitätsregel (Einzelbearbeiter):** Kritischer Pfad `<= 30,0 AT` **und** Summe aller offenen Aufwände `<= 30,0 AT (240h)`.

### Initialer Projektplan (16 Arbeitspakete)

| Ref | Titel | Typ | Status | Aufwand | Abhängig von | Zeitraum |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `WP-01` | Themenfindung & Grobkonzept | Task | `Closed` | 5 AT / 40h | – | AT 1–5 |
| `WP-02` | Vorläufige Literaturrecherche | Task | `Closed` | 5 AT / 40h | `WP-01` | AT 6–10 |
| `WP-11` | Antrag eingereicht | Milestone | `Closed` | 0 AT / 0h | – | 07.12.2026 |
| `WP-12` | Genehmigung des Antrags abwarten | Task | `Closed` | 0 AT / 0h | `WP-11` | 08.–14.12.2026 |
| `WP-03` | Exposé und Forschungsfrage finalisieren | Task | `Closed` | 5 AT / 40h | `WP-02` | AT 11–15, parallel zur Wartewoche |
| `WP-04` | Vertiefte Literaturanalyse & Theorie | Task | `In progress` | 5 AT / 40h | `WP-03`, `WP-12` | AT 16–20 |
| `WP-13` | Datenzugang und Quellenlage prüfen | Task | `New` | 2 AT / 16h | `WP-04` | AT 21–22 |
| `WP-05` | Entwicklung Interviewleitfaden | Task | `New` | 4 AT / 32h | `WP-13` | AT 23–26 |
| `WP-14` | Methodik und Erhebungsplan abgestimmt | Milestone | `New` | 0 AT / 0h | `WP-05` | nach Methodikplanung |
| `WP-06` | Durchführung Experteninterviews (5 Behörden) | Task | `New` | 6 AT / 48h | `WP-14` | nach Methodenfreigabe |
| `WP-07` | Transkription & Qualitative Inhaltsanalyse | Task | `New` | 6 AT / 48h | `WP-06` | nach Interviews |
| `WP-15` | Datenerhebung und Auswertung abgeschlossen | Milestone | `New` | 0 AT / 0h | `WP-07` | nach Auswertung |
| `WP-08` | Diskussion, Handlungsempfehlungen & Grenzen | Task | `New` | 4 AT / 32h | `WP-15` | nach Auswertung |
| `WP-09` | Endredaktion, Layout & Lektorat | Task | `New` | 3 AT / 24h | `WP-08` | vor Abgabe |
| `WP-16` | Abgabefassung geprüft | Milestone | `New` | 0 AT / 0h | `WP-09` | vor Abgabe |
| `WP-10` | Finale Abgabe Bachelorarbeit | Milestone | `New` | 0 AT / 0h | `WP-16` | 08.02.2027 |

**Betreuerkommentare (`--stage 1`):**
1. **`WP-03` (`Closed`):** *„Die Forschungsfrage ist im Exposé noch zu breit formuliert. Bitte grenzen Sie die Frage auf kommunale Verwaltungsverfahren ein und dokumentieren Sie die finale Fassung vor Beginn der Empirie.“*
2. **`WP-04`:** *„Bitte ergänzen Sie den aktuellen EU AI Act (Hochrisiko-KI in der öffentlichen Verwaltung) als verbindlichen Rechtsrahmen in der Theorie. Planen Sie dafür etwa 1 zusätzlichen Arbeitstag ein.“*
3. **`WP-05`:** *„Für Interviews mit Verwaltungsmitarbeitern benötigen Sie zwingend ein kurzes Datenschutz- und Einwilligungskonzept (DSGVO). Legen Sie das als eigenes Arbeitspaket mit hoher Priorität an, bevor Sie die Leitfäden versenden.“*
4. **`WP-09`:** *„Schönes Layout-Template haben Sie im Exposé verwendet, behalten Sie die Zitierweise nach APA 7 einfach so bei. Ansonsten alles gut für die Endredaktion.“*

Nicht jedes Arbeitspaket benötigt einen Kommentar. Weitere Kommentare pro Person sind zulässig.

**Eskalationskommentar (`--stage 2`, an `WP-06`):**
* *„Wichtige Rückmeldung: Alle fünf zugesagten Interviewpartner aus den kommunalen Behörden haben aufgrund einer internen Haushaltssperre und Personalengpässen abgesagt. Bis zur Abgabefrist stehen keine neuen Interviewpartner mehr zur Verfügung. Die qualitative Interviewstudie ist damit nicht durchführbar. Die Abgabefrist bleibt unverändert. Bitte stellen Sie die Arbeit auf eine tragfähige alternative Forschungsmethode um und passen Sie Forschungsfrage sowie den gesamten verbleibenden Projektplan an.“*

---

## 5. Funktionsspezifikation: Aufgaben 1A – 2C

### 5.1 Aufgabe 1A – KI-Agent mit MCP ohne LangChain
* Reiner Python-Agent-Loop mit `openai`-Client und offiziellem `mcp`-SDK (`ClientSession`), **ohne** `langchain`/`langgraph`.
* Max. 10 Tool-Call-Iterationen; Ergebnis als Freitext.
* Speicherung unter `DATA_DIR/runs/task1a_<timestamp>.json` (`raw_text`, `tool_calls_log`, `token_usage`, `duration_sec`).

### 5.2 Aufgabe 1B – Strukturierte Feedbackanalyse mit LangChain
* Wiederverwendbare LCEL-Kette (`RunnableSequence`): `fetch_context_runnable` (programmatisches MCP) → `ChatPromptTemplate` → `ChatOpenAI.with_structured_output(FeedbackAnalysisResult)` → `domain_validator_runnable`.
* Pydantic-Schema `ChangeProposal`: `action` (`create|update|ignore`), `target_work_package_id`, `target_work_package_title`, `source_comment_id`, `source_comment_excerpt`, `change_description`, `priority` (`low|normal|high|immediate`), `estimated_effort_hours` (mit `model_validator` für Konsistenz: `update` braucht ID, `create` hat ID=`None`, `ignore` hat `0.0h`, `create/update` haben `> 0.0h`).
* **Fachliche Validierung (`DomainValidator`):** `UNKNOWN_COMMENT_ID` (error), `UNKNOWN_WORK_PACKAGE_ID` (error), `UNCOVERED_COMMENT` (warning), `TARGET_ALREADY_CLOSED` (warning), `EFFORT_EXCEEDS_BUDGET` (warning).
* Side-by-Side-Vergleich 1A vs. 1B in UI & CLI.

### 5.3 Aufgabe 2 – Gemeinsame Plan-Schemas & Deterministischer Validator
* Pydantic-Modelle (`src/openproject_chain/schemas/planning.py`): `PlannedWorkPackage` (`ref_id`, `openproject_id`, `title`, `description`, `work_package_type`, `action: keep|update|create|cancel`, `effort_days`, `depends_on`, `phase`), `AlternativeMethodChoice`, `ProjectPlan`, `ValidationIssue`, `PlanValidationReport` (inkl. `critical_path_days`, `total_effort_days`, `buffer_days`, `calculated_schedule`).
* **8 deterministische Prüfregeln (`plan_validator.py`):**
  1. `CLOSED_WP_MODIFIED`: Kein `Closed`-WP verändert/storniert.
  2. `INVALID_DEPENDENCY_REF`: Alle `depends_on`-Referenzen gültig und nicht auf `cancel`-WPs.
  3. `CYCLIC_DEPENDENCY`: DAG-Prüfung via `networkx`.
  4. `CRITICAL_PATH_EXCEEDED`: Vorwärtsrechnung `max(EF) <= 30.0 AT`.
  5. `TOTAL_EFFORT_EXCEEDED`: Summe offener `effort_days <= 30.0 AT`.
  6. `MISSING_OR_LATE_MILESTONE`: Exakt ein aktiver Abgabe-Milestone (`effort_days == 0`, `due_date <= DEADLINE_DATE`).
  7. `MISSING_REQUIRED_PHASE`: Pflichtphasen `methodology`, `data_collection_analysis`, `discussion`, `writing_submission` abgedeckt.
  8. `ORPHANED_INTERVIEW_WP`: `WP-05`, `WP-06`, `WP-07` explizit auf `cancel` oder fachlich umgewidmet (`update`).

### 5.4 Aufgabe 2A – Lineare Projektplanung mit LangChain
* Strikt lineare 7-stufige LCEL-Kette: (1) Ist-Plan via MCP laden → (2) Rahmenbedingungen analysieren → (3) Alternative Methode wählen → (4) Forschungsfrage anpassen → (5) Projektplan erstellen → (6) Aufwände & Abhängigkeiten berechnen → (7) Durchführbarkeit deterministisch validieren.
* Bei `is_valid == False`: Kontrollierter Abbruch ohne Korrekturschleife (`PlanValidationError`, Exit-Code `2`, Speicherung des Artefakts).

### 5.5 Aufgabe 2B – Zustandsbasierte Projektplanung mit LangGraph
* **`PlanningState` (`TypedDict`):** Projektkontext, `constraints_summary`, `forced_method`, `selected_method`, `adjusted_research_question`, `current_plan`, `validation_report`, `revision_count`, `max_revisions`, `revision_history` (append-only via `Annotated[list[dict], add]`), `human_feedback`, `approval_status`, `execution_mode` (`dry_run|live_write`), `plan_hash`, `applied_changes_summary`. Keine API-Keys im State!
* **Nodes & Kanten:**
  * `load_project_context` (MCP) → `analyze_constraints` → `select_method` (beachtet `forced_method`) → `adjust_research_question` → `generate_plan` → `validate_plan`
  * **Conditional Edge nach `validate_plan`:** `is_valid` → `human_approval`; `!is_valid && revision_count < max_revisions` → `prepare_revision` (`revision_count += 1`) → `generate_plan`; `!is_valid && revision_count >= max_revisions` → `human_escalation`.
  * `human_escalation` (`interrupt()`): `retry_with_guidance` → `generate_plan`, `change_method` → `select_method`, `abort` → `END`.
  * `human_approval` (`interrupt()`): `approve` → `apply_to_openproject`, `request_changes` → `generate_plan`, `reject` → `END`.
  * `apply_to_openproject` (programmatisches MCP + Side-Effect-Guard) → `END`.

### 5.6 Aufgabe 2C – Checkpointing, Time Travel, Replay, Fork & Side-Effect-Schutz
* **Persistenz:** `SqliteSaver` auf `DATA_DIR/checkpoints.sqlite`. Interrupt → Container/Prozess komplett beenden → späteres `resume` über `Command(resume=...)`.
* **History:** `graph.get_state_history(config)` tabellarisch in UI & CLI.
* **Replay:** Neustart ab beliebiger `checkpoint_id` mit erzwungenem `execution_mode = "dry_run"` + automatischer Vergleich mit Originalverlauf.
* **Fork:** Rückkehr vor `select_method` via `graph.update_state(target_config, values={"forced_method": new_method, "execution_mode": "dry_run", "revision_count": 0, ...}, as_node="analyze_constraints")`. Original-Checkpoints bleiben unverändert.
* **8-Kriterien-Vergleich:** (1) Forschungsmethode, (2) Forschungsfrage, (3) Datengrundlage, (4) Arbeitspakete, (5) Arbeitsaufwand, (6) Zeitlicher Puffer, (7) Wissenschaftliche Eignung (LLM-Evaluator), (8) Fachliche Risiken.
* **4-stufiger Seiteneffekt-Schutz:**
  1. `dry_run`-Default bei Replay & Fork.
  2. Zwingendes `human_approval`-Gate vor jedem Schreibvorgang.
  3. Separates Audit-Log `DATA_DIR/side_effects.sqlite` (Tabelle `applied_mutations` mit `UNIQUE(idempotency_key)` und `plan_hash`-Prüfung → No-Op bei Wiederholung).
  4. Anti-Duplikat-Marker `[openproject-chain:ref=<ref_id>;hash=<short_hash>]` in neu angelegten Work Packages.

---

## 6. CI/CD mit GitHub Actions & GHCR-Publishing

Im Verzeichnis `.github/workflows/` müssen zwei automatisierte Workflows angelegt werden:

### 6.1 Test- & Qualitäts-Workflow (`.github/workflows/ci.yml`)
* **Trigger:** `push` (alle Branches) und `pull_request` (auf `main`).
* **Jobs:**
  1. `lint`: `uv run ruff check .` und `uv run ruff format --check .`
  2. `unit-tests`: `uv run pytest tests/unit --cov=openproject_chain --cov-report=term-missing` (muss vollständig ohne Live-OpenProject/LLM-Credentials laufen).
  3. `docker-build-check`: Test-Build beider Docker-Targets (`server` und `client`) ohne Push.

### 6.2 Container-Publish-Workflow (`.github/workflows/docker-publish.yml`)
* **Trigger:** `push` auf `main`, SemVer-Tags `v*.*.*` sowie `workflow_dispatch`.
* **Permissions:** `contents: read`, `packages: write`.
* **Registry:** GitHub Container Registry (`ghcr.io`), Login via `GITHUB_TOKEN`.
* **Multi-Target-Publish:** Baut und veröffentlicht automatisch zwei Images (Docker Buildx + GitHub-Actions-Cache):
  * `ghcr.io/${{ github.repository_owner }}/openproject-chain-server`
  * `ghcr.io/${{ github.repository_owner }}/openproject-chain-client`
* **Tagging-Strategie (`docker/metadata-action`):** `latest` (auf `main`), Git-SHA (`sha-<short>`), sowie SemVer-Tags (`v1.2.3`, `1.2`).

---

## 7. Repository-Struktur & Verbindliche UI-Vorgaben ([docs/DESIGN.md](DESIGN.md) und [docs/design.css](design.css))

```text
openproject-chain/
├── .github/
│   └── workflows/
│       ├── ci.yml                       # Ruff + Pytest (Unit) + Docker Build Check
│       └── docker-publish.yml           # Build & Push Server- & Client-Images nach ghcr.io
├── docs/
│   ├── DESIGN.md                        # Verbindliches Designsystem (Sand & Burgundy)
│   ├── design.css                       # Verbindliche CSS-Referenz (wird in ui/static/ ausgeliefert)
│   ├── SERVER_SETUP.md                  # Server- und CSV-Provisionierung
│   ├── AUFGABEN_UND_LOESUNGEN.md        # Aufgaben und Musterlösungen
│   └── openproject_chain_anforderungen.md
├── docker/
│   ├── Dockerfile                       # Multi-Stage Dockerfile (Targets: server, client)
│   ├── docker-compose.server.yml        # Zentraler Workshop-Server (https://dswvi.dynv6.net)
│   └── docker-compose.client.yml        # Lokaler Teilnehmer-Client (Port 8080)
├── scripts/
│   ├── seed_openproject.py
│   └── check_connectivity.py
├── src/
│   └── openproject_chain/
│       ├── config.py
│       ├── ui/                          # Shared Base-Template (base.html), design.css, SVG-Icons (.ds-icon)
│       ├── server/                      # FastAPI Workshop-Server, Instructor-UI, SSE, SQLite
│       ├── client_web/                  # FastAPI Client-UI, Login, lokaler Key, HITL, Time-Travel
│       ├── clients/                     # openproject_mcp.py, openproject_rest.py, llm_factory.py
│       ├── schemas/                     # feedback.py, planning.py, api.py
│       ├── domain/                      # calendar_utils.py, feedback_validator.py, plan_validator.py, side_effect_guard.py
│       ├── workflows/                   # task1a..task2c
│       └── cli.py
├── tests/
│   ├── unit/
│   └── integration/
├── .env.server.example
├── .env.client.example
├── pyproject.toml
└── README.md                            # Client-Dokumentation (Teilnehmer)
```

**Verbindliche UI-Implementierungsregeln aus [docs/DESIGN.md](DESIGN.md) und [docs/design.css](design.css):**
* `design.css` wird exakt einmal global in `src/openproject_chain/ui/templates/base.html` eingebunden (keine eigenen Hex-Farbwerte, keine konkurrierenden CSS-Frameworks).
* **Standard-Modus:** Light Mode (`:root`). Ein Umschalter im `.ds-header` setzt `document.documentElement.dataset.theme = "dark" | "light"` und persistiert die Wahl in `localStorage`.
* **Layout & Komponenten:** Verbindliche Nutzung von `.ds-shell`, `.ds-sidebar` (inkl. mobilem `.ds-menu-button` + `data-open`), `.ds-header`, `.ds-content`, `.ds-page-head`, `.ds-grid`, `.ds-card`, `.ds-metric`, `.ds-btn` / `.ds-btn-primary` / `.ds-btn-danger`, `.ds-field` / `.ds-input`, `.ds-table-wrap` + `.ds-table`, `.ds-status` (`success|warning|danger|progress`) und `.ds-dialog`.
* **Barrierefreiheit (WCAG 2.2 AA):** Semantisches HTML, sichtbare Labels (Placeholder ersetzt kein Label), `aria-current="page"`, Fokusmanagement in Dialogen und mobiler Navigation, Status nie nur über Farbe kommunizieren, deutschsprachige sachliche Oberfläche ohne Emojis als Funktionssymbole.

---

## 8. Verbindlicher Implementierungs- & Git-Commit-Plan für den Coding Agent

Arbeite die folgenden Meilensteine **strikt sequenziell** ab. Führe nach jedem Meilenstein `uv run ruff check .` und `uv run pytest tests/unit` aus und erstelle erst bei grünem Status einen eigenen Git-Commit nach **Conventional Commits**:

| Schritt | Meilenstein & Lieferumfang | Commit-Nachricht (Schema) |
| :--- | :--- | :--- |
| **1** | Projekt-Grundgerüst (`pyproject.toml`, `uv.lock`, `config.py`, `.env.*.example`, `Dockerfile`, Compose-Dateien, `.gitignore`, Ablage von `docs/DESIGN.md` und `docs/design.css`) | `chore: initialize project structure, uv config, and docker setup` |
| **2** | GitHub-Actions-Workflows (`.github/workflows/ci.yml` und `docker-publish.yml` für GHCR) | `ci: add github actions for testing and ghcr container publishing` |
| **3** | Kern-Schemas (`feedback.py`, `planning.py`, `api.py`) & deterministische Domain-Logik (`calendar_utils.py`, `feedback_validator.py`, `plan_validator.py`, `side_effect_guard.py`) inkl. Unit-Tests (> 90 % Coverage) | `feat(domain): implement pydantic schemas, cpm plan validator, and side-effect guard` |
| **4** | OpenProject-18-Clients (`openproject_mcp.py` MCP-first, `openproject_rest.py` ergänzend, `llm_factory.py`) + Seeding- & Pre-Flight-Skripte | `feat(clients): add openproject 18 mcp client, rest fallback, and seeding scripts` |
| **5** | Workflows Aufgabe 1A, 1B und 2A (MCP-Agent, LCEL-Feedbackanalyse, lineare 7-Stufen-Planung) + CLI-Integration | `feat(workflows): implement task 1a, 1b, and 2a workflows` |
| **6** | Workflows Aufgabe 2B und 2C (LangGraph StateGraph, HITL-Interrupts, SQLite-Checkpointer, Replay, Fork, 8-Kriterien-Compare) | `feat(langgraph): implement stateful planning, hitl, checkpointing, and time travel` |
| **7** | Workshop-Server Backend & API (`server/`: SQLite, Self-Registration, Projektzuweisung, SSE-Broadcaster, Instructor-Endpunkte) inkl. API-Unit-Tests | `feat(server): implement workshop server api, self-registration, and sse` |
| **8** | Einheitliches Design-System (`ui/` exakt nach `docs/DESIGN.md` und `docs/design.css`), Instructor-Webinterface (`/instructor`) & Client-Webinterface (`http://localhost:8080` inkl. HITL & Time-Travel-Explorer) | `feat(ui): build unified instructor and client web interfaces using design.css` |
| **9** | Abschluss-Check: `README.md`, vollständige Testsuite, Linting & Docker-Build-Verifikation | `docs: finalize readme and verify full build and test suite` |

---

## 9. Abnahmekriterien (Definition of Done)

1. **CI/CD & GHCR:** `.github/workflows/ci.yml` und `docker-publish.yml` sind syntaktisch valide; `ruff` und `pytest tests/unit` laufen grün; beide Images (`server` & `client`) lassen sich bauen und für `ghcr.io` taggen.
2. **Git-Historie:** Saubere, inkrementelle Commits entlang der 9 Meilensteine (kein Monolith-Commit).
3. **Designsystem & Barrierefreiheit ([docs/DESIGN.md](DESIGN.md)):** Beide Webinterfaces nutzen zentral `docs/design.css` (Sand & Burgundy, Light Mode Default + persistenter Dark Mode), keine Inline-Hexfarben oder Fremd-Frameworks, keine Emojis als Funktionssymbole; geprüft für Desktop (1440 px), Tablet (768 px), Mobil (390/320 px), Tastaturbedienung, Dialog-Fokus und WCAG 2.2 AA Kontraste.
4. **Client-Server & Login:** Client startet mit minimaler `.env.client` (ohne Docker oder mit Docker), übernimmt mit selbst gewähltem Namen einen vorbereiteten Projektplatz, hinterlegt den eigenen persönlichen OpenProject-API-Key später lokal und persistiert die Session in `DATA_DIR/client_session.json`.
5. **Progressive Unlock (SSE):** Freischalten einer Aufgabe im Instructor-UI entsperrt diese binnen 1 Sekunde im Client-UI; Offline-Fallback greift bei Server-Ausfall.
6. **OpenProject-18-MCP & Seeding:** `Stage 1` erzeugt reproduzierbar 16 Arbeitspakete, Relationen und Kommentare; `Stage 2` ergänzt den Eskalationskommentar. Schreibzugriffe außerhalb der eigenen `project_id` werfen `PermissionError`.
7. **Aufgabe 1A & 1B:** 1A nutzt MCP autonom ohne LangChain; 1B nutzt programmatisches MCP + LCEL + Pydantic + fachliche Validierung (`CREATE`, `UPDATE`, `IGNORE`, Warnung bei `WP-03`). Die Vorschläge richten sich nach den tatsächlich vorhandenen Kommentaren.
8. **Aufgabe 2A:** 7-stufige lineare Kette erkennt reale Zeit-/Kapazitäts- oder Zyklusfehler ohne künstliches Scheitern und bricht kontrolliert ab.
9. **Aufgabe 2B:** LangGraph überarbeitet invalide Pläne gezielt, eskaliert nach `max_revisions`, holt HITL-Freigabe im Browser ein und schreibt via MCP nach OpenProject.
10. **Aufgabe 2C & Seiteneffekt-Schutz:** Interrupt → Container löschen → `resume` funktioniert über `checkpoints.sqlite`; `replay` und `fork` verändern keine Original-Checkpoints, liefern alle 8 Vergleichskriterien und erzeugen garantiert keine doppelten OpenProject-Writes.
11. **Test-Coverage:** `pytest tests/unit` erreicht `> 90 %` Coverage auf `schemas/` und `domain/`.
