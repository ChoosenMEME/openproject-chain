# OpenProject-Chain

Praxisnahe Workshop-Plattform zur Vermittlung von KI-Agenten, LangChain (LCEL, Pydantic v2) und LangGraph (HITL, SQLite-Checkpointing, Time Travel, Replay & Fork) anhand eines durchgängigen Projektmanagementszenarios in **OpenProject 18**.

---

## 1. Architekturüberblick

Das System besteht aus drei entkoppelten Komponenten:

1. **Zentraler Workshop-Server (`https://dswvi.dynv6.net`):**
   - Stellt das Dozenten-Webinterface (`/instructor`) bereit.
   - Verwaltet die Self-Registration per Anzeigename, weist OpenProject-18-Projekte zu (`auto_create` oder `pool`), liefert Konfigurationsparameter per Bootstrap aus und schaltet Aufgaben (`1A`–`2C`) live per SSE frei.
2. **Lokaler Client-Container (`http://localhost:8080`):**
   - Läuft lokal beim Teilnehmer (Webinterface + `openproject-chain`-CLI).
   - Führt die Workflows `1A`–`2C` gegen OpenProject 18 (`/mcp` + REST API v3) und das konfigurierte OpenAI-kompatible LLM-Backend aus.
   - Persistiert Session, Offline-Fallback-Cache, LangGraph-Checkpoints und Side-Effect-Audit-Logs lokal in `/app/data`.
3. **Externes OpenProject 18:**
   - Läuft unabhängig unter konfigurierbarer `OPENPROJECT_BASE_URL` und wird primär über den offiziellen OpenProject-18-MCP-Server (`/mcp`, Bearer-Auth als Standard, Basic als Fallback) sowie ergänzend über REST API v3 angebunden.

---

## 2. Schnellstart für Dozenten (Workshop-Server)

1. **Konfiguration anlegen:**
   ```bash
   cp .env.server.example .env.server
   ```
2. **`INSTRUCTOR_PASSWORD_HASH` erzeugen:**
   ```bash
   uv run python -c "from openproject_chain.server.security import hash_password; print(hash_password('MEIN_SICHERES_PASSWORT'))"
   ```
   Den ausgegebenen `pbkdf2_sha256$...`-Hash sowie `SESSION_SECRET_KEY`, `OPENPROJECT_BASE_URL` und die OpenProject-API-Keys in `.env.server` eintragen.
3. **Server starten:**
   ```bash
   docker compose -f docker/docker-compose.server.yml up --build -d
   ```
4. **Pre-Flight-Check & manuelles Seeding (optional):**
   ```bash
   uv run python scripts/check_connectivity.py --check-llm
   uv run python scripts/seed_openproject.py --project-id <PROJECT_ID> --stage 1
   uv run python scripts/seed_openproject.py --project-id <PROJECT_ID> --stage 2
   uv run python scripts/seed_openproject.py --project-id <PROJECT_ID> --reset
   ```
5. **Dozenten-Cockpit (`/instructor`):**
   - Aufgabenstufen `1A`–`2C` einzeln per Klick freischalten/sperren (sofortiger SSE-Push an alle Clients).
   - Registrierung öffnen/schließen, 6-stellige Einmal-Reconnect-Codes (TTL 10 Min.) generieren, Testkonten löschen und `Stage 1` / `Stage 2` / `Reset` für einzelne oder alle Teilnehmerprojekte auslösen.
   - Live-Fortschrittsmatrix und Plenums-Vergleichsansicht (Methoden, Aufwände, Puffer aus 2B/2C) einsehen.

---

## 3. Schnellstart für Teilnehmer (Lokaler Client)

1. **Minimale Konfiguration anlegen:**
   ```bash
   cp .env.client.example .env.client
   ```
   In `.env.client` mindestens `LLM_API_KEY` (sowie bei Bedarf `LLM_BASE_URL`, `LLM_MODEL` und `WORKSHOP_SERVER_URL`) setzen.
2. **Client-Container starten:**
   ```bash
   docker compose -f docker/docker-compose.client.yml up --build
   ```
3. **Anmeldung im Browser (`http://localhost:8080`):**
   - Beim ersten Aufruf erscheint die Anmeldekarte für den **Anzeigenamen** (`display_name`, 2–40 Zeichen).
   - Die Session wird in `/app/data/client_session.json` gespeichert; bei vorübergehendem Server-Ausfall greift der Offline-Fallback über `/app/data/client_state_cache.json`.
   - Bei Verlust der lokalen Session kann über einen vom Dozenten erzeugten 6-stelligen Reconnect-Code wiederhergestellt werden.

### CLI-Referenz (`openproject-chain`)

```bash
uv run openproject-chain version
uv run openproject-chain task1a
uv run openproject-chain task1b
uv run openproject-chain compare-1a-1b
uv run openproject-chain task2a
uv run openproject-chain task2b-start --thread-id run-2b --execution-mode dry_run
uv run openproject-chain task2b-resume --thread-id run-2b --action approve
uv run openproject-chain task2c-history --thread-id run-2b
uv run openproject-chain task2c-replay --thread-id run-2b --checkpoint-id <CHECKPOINT_ID>
uv run openproject-chain task2c-fork --thread-id run-2b --method "Quantitative Prozessdatenanalyse"
```

*(Priorität der Zielauflösung in der CLI: `CLI-Flags > /app/data/client_session.json > optionale Env-Fallbacks`.)*

---

## 4. Aufgabenstufen, Validierung & Seiteneffekt-Schutz

* **Aufgabe 1A:** Autonomer OpenAI-Agent-Loop mit offiziellem OpenProject-18-MCP-SDK ohne LangChain/LangGraph und mit strikter Read-Only-Allowlist (`search_*`, `list_*`, `get_*`).
* **Aufgabe 1B:** Strukturierte Feedbackanalyse per LCEL (`RunnableSequence`), Pydantic-Schema `ChangeProposal`, 5-stufiger `DomainFeedbackValidator` und Side-by-Side-Vergleich mit 1A.
* **Aufgabe 2A:** Strikt lineare 7-stufige LCEL-Planungskette mit deterministischer Validierung und kontrolliertem Abbruch (`PlanValidationError`, Exit-Code `2`) bei realen Regelverstößen.
* **Aufgabe 2B:** Zustandsbasierter LangGraph-`StateGraph` mit automatischer Revisionsschleife (`max_revisions`), Eskalations-Interrupt, Browser-HITL mit konkretem OpenProject-Diff (`CREATE`/`UPDATE`/`CANCEL`) und MCP-Write.
* **Aufgabe 2C:** SQLite-Checkpointing (`/app/data/checkpoints.sqlite`), Resume über Container-Neustarts hinweg, Dry-Run-Replay, Fork ab `analyze_constraints` mit alternativer Methode und 8-Kriterien-Vergleich.

### 8 deterministische Plan-Prüfregeln (`plan_validator.py`)

1. `CLOSED_WP_MODIFIED` – Abgeschlossene Arbeitspakete (`WP-01`–`WP-03`) bleiben unverändert (`action="keep"`).
2. `INVALID_DEPENDENCY_REF` – Alle `depends_on`-Referenzen sind gültig und verweisen nicht auf stornierte Arbeitspakete.
3. `CYCLIC_DEPENDENCY` – Zyklenfreiheit (DAG) via `networkx`.
4. `CRITICAL_PATH_EXCEEDED` – Vorwärtsrechnung `max(EF) <= 30,0 AT`.
5. `TOTAL_EFFORT_EXCEEDED` – Summe aller offenen Aufwände `<= 30,0 AT`.
6. `MISSING_OR_LATE_MILESTONE` – Exakt 1 aktiver Abgabe-Milestone (`effort_days == 0`, `due_date <= DEADLINE_DATE`).
7. `MISSING_REQUIRED_PHASE` – Pflichtphasen `methodology`, `data_collection_analysis`, `discussion`, `writing_submission` abgedeckt.
8. `ORPHANED_INTERVIEW_WP` – `WP-05`, `WP-06` und `WP-07` explizit im Plan mit `action="cancel"` oder `action="update"` (ohne Interview-Begriffe im Titel).

### 4-stufiger Seiteneffekt-Schutz (`side_effect_guard.py`)

1. Erzwungener `dry_run`-Default bei Replay & Fork.
2. Zwingendes `human_approval`-Gate vor jedem OpenProject-Schreibzugriff.
3. Separates SQLite-Audit-Log (`/app/data/side_effects.sqlite`) mit `UNIQUE(idempotency_key)` und `plan_hash`-Prüfung.
4. Anti-Duplikat-Marker `[openproject-chain:ref=<ref_id>;hash=<short_hash>]` in neu angelegten Arbeitspaketen sowie technische Mandantentrennung (`PermissionError`).

---

## 5. Designsystem & CI/CD

* **Designsystem:** Beide Webinterfaces verwenden zentral [design/design.css](design/design.css) gemäß [design/DESIGN.md](design/DESIGN.md) (*Sand & Burgundy* v1.1, Light Mode als Standard, persistenter Dark Mode über `html[data-theme="dark"]`, lokale Outline-SVG-Icons `.ds-icon`, keine externen CDNs oder Fremd-Frameworks).
* **Entwicklung & Qualitätssicherung:**
  ```bash
  uv sync --group dev
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src tests scripts
  uv run pytest tests/unit --cov=openproject_chain --cov-report=term-missing
  ```
* **GitHub Actions:**
  * [.github/workflows/ci.yml](.github/workflows/ci.yml): `ruff`, `mypy`, `pytest tests/unit` sowie Docker-Build-Check für `server` und `client`.
  * [.github/workflows/docker-publish.yml](.github/workflows/docker-publish.yml): Multi-Arch-Publishing (`linux/amd64`, `linux/arm64`) nach `ghcr.io`.
