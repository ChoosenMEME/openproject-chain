# OpenProject-Chain – Teilnehmer-Client

> **Hinweis für Dozenten / Admins:** Die Einrichtung und Administration des zentralen Workshop-Servers sowie die CSV-Provisionierung sind in [SERVER_SETUP.md](SERVER_SETUP.md) dokumentiert.

Die Aufgaben 1A bis 2C mit Musterlösungen sind in [AUFGABEN_UND_LOESUNGEN.md](AUFGABEN_UND_LOESUNGEN.md) erklärt. Das Dokument enthält Lösungen und eignet sich zur Nachbereitung.

**OpenProject-Chain** verbindet KI-Workflows (nativer MCP-Agent, LangChain LCEL, LangGraph mit Human-in-the-Loop, Checkpointing & Time Travel) direkt mit einer **OpenProject-18-Instanz** und dem zentralen Workshop-Server (`https://dswvi.dynv6.net`).

---

## 1. Voraussetzungen

- Ein **Anzeigename**, den Sie bei der Anmeldung selbst eingeben
- Ihr persönlicher **OpenProject-API-Key** für die Aufgaben mit OpenProject-Zugriff (siehe Abschnitt 3)
- Ein **LLM-API-Key** (OpenAI-kompatibler Endpunkt)
- **Weg A (ohne Docker):** Python **3.12+** (`python --version`)
- **Weg B (mit Docker):** Docker Desktop / Docker Engine inkl. Docker Compose

---

## 2. Installation & Start

### Weg A: Ohne Docker (Python `venv` – empfohlen für lokale Entwicklung)

#### Windows (PowerShell)

```powershell
git clone <REPO-URL>
cd OpenProject-Chain

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .

Copy-Item .env.client.example .env.client
```

#### macOS / Linux

```bash
git clone <REPO-URL>
cd OpenProject-Chain

python3 -m venv .venv
source .venv/bin/activate
pip install -e .

cp .env.client.example .env.client
```

*(Alternativ zu `pip install -e .` funktioniert auch `uv sync && uv run openproject-chain ui`.)*

Öffnen Sie `.env.client` und tragen Sie Ihre LLM-Zugangsdaten ein:

```dotenv
WORKSHOP_SERVER_URL=https://dswvi.dynv6.net
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=your_llm_api_key
LLM_MODEL=gpt-4o
# OPENPROJECT_API_KEY=your_personal_openproject_api_key  # alternativ direkt im Webinterface eingeben
```

Starten Sie anschließend das lokale Client-Webinterface:

```bash
openproject-chain ui
```

Öffnen Sie im Browser **http://127.0.0.1:8080**. Lokale Daten (`client_session.json`, `checkpoints.sqlite`, `side_effects.sqlite`, `runs/`) werden automatisch unter `./data` gespeichert.

---

### Weg B: Mit Docker

#### Windows (PowerShell)

```powershell
git clone <REPO-URL>
cd OpenProject-Chain

Copy-Item .env.client.example .env.client
# .env.client mit LLM_BASE_URL, LLM_API_KEY und LLM_MODEL ausfüllen

docker compose -f compose.yml up -d
```

#### macOS / Linux

```bash
git clone <REPO-URL>
cd OpenProject-Chain

cp .env.client.example .env.client
# .env.client mit LLM_BASE_URL, LLM_API_KEY und LLM_MODEL ausfüllen

docker compose -f compose.yml up -d
```

Öffnen Sie im Browser **http://localhost:8080**. Persistente Daten liegen im Docker-Volume `client_data` unter `/app/data`.

Die Image-Compose-Datei zieht bei jedem Start `ghcr.io/choosenmeme/openproject-chain-client:latest`. Für einen lokalen Build aus dem Repository verwenden Sie stattdessen `docker compose -f docker/docker-compose.client.yml up -d --build`.

---

## 3. Persönlichen OpenProject-API-Key erstellen

Jeder Teilnehmer arbeitet mit seinem **eigenen** OpenProject-API-Key (der Workshop-Server liefert niemals Admin-Keys aus):

1. Melden Sie sich im Browser in OpenProject 18 an.
2. Klicken Sie oben rechts auf Ihr Profilbild → **Mein Konto** → **Zugriffstoken** (*Access tokens*).
3. Erstellen Sie unter **API** einen neuen Token (`+ API`) und kopieren Sie ihn.
4. Melden Sie sich im Client zunächst mit Ihrem Anzeigenamen an. Hinterlegen und prüfen Sie den Key danach unter **Lokale Einstellungen** (Priorität 1, gespeichert in `data/client_session.json`) oder setzen Sie ihn lokal in `.env.client` als `OPENPROJECT_API_KEY=...` (Priorität 2, hilfreich für reine CLI-Läufe).

> **Datenschutz:** Ihr persönlicher `OPENPROJECT_API_KEY` verbleibt ausschließlich lokal auf Ihrem Rechner, wird **niemals** an den Workshop-Server gesendet, erscheint nicht in Logs und wird nicht im LangGraph-State (`checkpoints.sqlite`) gespeichert.

---

## 4. Anmeldung & Funktionsübersicht (Webinterface)

Nach dem Start unter `http://localhost:8080` stehen folgende Bereiche bereit:

- **Workshop-Anmeldung (`/`)**: Beim ersten Mal ein vorbereitetes Projekt auswählen und den Anzeigenamen selbst festlegen. Danach genügt der gewählte Name (Groß-/Kleinschreibung wird ignoriert). Ein OpenProject-API-Key ist für die Anmeldung nicht nötig.
- **Lokale Einstellungen (`/settings`)**: Nach der Anmeldung Ihren persönlichen OpenProject-API-Key eingeben, ändern oder prüfen (ohne Server-Übertragung), Verbindungs-Check gegen das zugewiesene Projekt sowie lokales Abmelden (`client_session.json` löschen). Aufgaben mit OpenProject-Zugriff erfordern einen gültigen Key.
- **Dynamische Aufgaben-Navigation & SSE**: Sobald der Dozent eine Aufgabenstufe (`1A`–`2C`) freischaltet, werden die gesperrten Menüpunkte und Dashboard-Buttons live per Server-Sent Events (SSE) aktualisiert. Ist der Workshop-Server vorübergehend nicht erreichbar, greift der Offline-Cache (`client_state_cache.json`).
- **Dark-/Light-Mode**: Umschalter im Header (Standard: Light Mode, persistent in `localStorage`).
- **Übersicht (`/dashboard`)**: Zeigt Ihr zugewiesenes OpenProject-Projekt, die Szenario-Rahmendaten (aktuelles Datum, Planungsbudget, feste Abgabefrist) und den Freischaltungsstatus aller fünf Aufgaben.
- **Aufgabe 1A (`/tasks/1a`)**: Autonomer Tool-Calling-Agent über OpenProject-18-MCP (strikt Read-Only-Allowlist, ohne LangChain). Zeigt die Freitext-Antwort, Token-Verbrauch, Laufzeit und das vollständige MCP-Tool-Call-Protokoll.
- **Aufgabe 1B (`/tasks/1b`)**: Strukturierte Feedbackanalyse mit LangChain LCEL, Pydantic (`ChangeProposal`) und deterministischer Validierung (Badges für Befunde/Schweregrade) sowie einem **Side-by-Side-Vergleich 1A vs. 1B**.
- **Aufgabe 2A (`/tasks/2a`)**: Lineare 7-stufige Projektplanung mit automatischem Abbruch (`PlanValidationError`) und detaillierten CPM-/Aufwands-Befunden, sobald der Plan wegen zu hohem Aufwand scheitert.
- **Aufgabe 2B (`/tasks/2b`)**: Zustandsbasierte Planung mit LangGraph-Revisionsschleife (`max_revisions = 4`), Human-in-the-Loop-Dialogen (**Eskalation** bei Budget-/Fristproblemen und **Freigabe** mit konkretem OpenProject-Diff `CREATE` / `UPDATE` / `CANCEL`) sowie `dry_run` (Standard) oder idempotentem `live_write` via `side_effects.sqlite`.
- **Umfragen (`/polls`)**: Live-Umfragen des Dozenten (Einfachauswahl, Mehrfachauswahl, Skala, Freitext). Ein Zähler-Badge in der Seitenleiste zeigt, wie viele **offene, noch unbeantwortete** Fragen anstehen. Neue Fragen, Schließungen und – sofern freigegeben – Ergebnisse erscheinen live per SSE/HTMX ohne Seitenreload. Solange eine Frage offen ist, können Sie Ihre Antwort beliebig oft ändern (pro Frage zählt nur die letzte Antwort); danach ist sie gesperrt. Bei anonymen Umfragen sieht niemand Ihren Namen. Ein gerade ausgefülltes Formular wird bei Listenänderungen nicht überschrieben. Umfragen benötigen eine Verbindung zum Workshop-Server (kein Offline-Cache). Tastatur: Alle Optionen sind per Tab/Pfeiltasten/Leertaste bedienbar.
- **Aufgabe 2C (`/tasks/2c`)**: Checkpoint-Historie aus `checkpoints.sqlite`, **Interrupt/Resume** (auch nach Neustart), deterministisches **Dry-Run-Replay** ab beliebigen `checkpoint_id`s, **Fork** vor der Methodenwahl mit alternativer Forschungsmethode sowie **8-Kriterien-Vergleich** (Original vs. Fork).

---

## 5. Client-CLI-Referenz

Alle Aufgaben und Checks lassen sich auch direkt im Terminal ausführen. Bei der Auflösung von Projekt/Key gilt die Priorität **CLI-Flags > `client_session.json` > lokale Env-Variablen**.

| Befehl | Beschreibung | Wichtige Optionen |
|---|---|---|
| `openproject-chain ui` | Startet das lokale Client-Webinterface | `--host`, `--port` |
| `openproject-chain check` | Prüft Workshop-Server, OpenProject REST & MCP, optional LLM | `--project-id`, `--api-key`, `--check-llm`, `--auth-scheme` |
| `openproject-chain task1a` | Führt Aufgabe 1A (MCP-Agent ohne LangChain) aus | `--project-id`, `--mcp-url`, `--api-key`, `--max-iterations`, `--auth-scheme` |
| `openproject-chain task1b` | Führt Aufgabe 1B (LCEL + Pydantic + Validierung) aus | `--project-id`, `--mcp-url`, `--api-key`, `--auth-scheme` |
| `openproject-chain compare-1a-1b` | Zeigt den Vergleich der letzten 1A/1B-Artefakte | `--run-1a`, `--run-1b` |
| `openproject-chain task2a` | Führt Aufgabe 2A (lineare 7-Stufen-Kette) aus | `--project-id`, `--mcp-url`, `--api-key`, `--current-date`, `--auth-scheme` |
| `openproject-chain task2b-start` | Startet einen LangGraph-Run für Aufgabe 2B | `--thread-id`, `--execution-mode` (`dry_run` \| `live_write`), `--current-date` |
| `openproject-chain task2b-resume` | Setzt einen pausierten Thread per `Command(resume=...)` fort | `--thread-id`, `--action`, `--feedback`, `--forced-method`, `--execution-mode` |
| `openproject-chain task2c-history` | Listet Checkpoints aus `checkpoints.sqlite` tabellarisch auf | `--thread-id` |
| `openproject-chain task2c-replay` | Führt deterministisches Dry-Run-Replay ab Checkpoint aus | `--thread-id`, `--checkpoint-id` |
| `openproject-chain task2c-fork` | Erstellt einen Fork mit alternativer Forschungsmethode | `--thread-id`, `--method`, `--checkpoint-id` |

---

## 6. Troubleshooting (Client)

- **PowerShell blockiert `.\.venv\Scripts\Activate.ps1`:**
  Führen Sie einmalig `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned` aus oder rufen Sie direkt `.\.venv\Scripts\openproject-chain.exe ui` auf.
- **Port `8080` bereits belegt:**
  Starten Sie mit anderem Port: `openproject-chain ui --port 8090` (oder setzen Sie `CLIENT_UI_PORT=8090`).
- **„Name unbekannt“ (HTTP `404`):**
  Wählen Sie bei der ersten Anmeldung ein verfügbares Projekt aus. Bereits registrierte Teilnehmende geben ihren gewählten Namen ohne Projektauswahl ein.
- **„Projekt ist nicht mehr verfügbar“ (HTTP `409`):**
  Das Projekt wurde bereits übernommen. Bitten Sie den Dozenten, die Projektzuordnung zu prüfen.
- **„Für diesen Teilnehmer ist bereits eine aktive Session vorhanden“ (HTTP `409`):**
  Bei einem Gerätewechsel oder falls Sie `data/client_session.json` gelöscht haben, bitten Sie den Dozenten im Instructor-UI auf **„Session zurücksetzen“** zu klicken.
- **OpenProject-Authentifizierung fehlgeschlagen (HTTP `401`):**
  Der persönliche API-Key ist ungültig oder abgelaufen. Erstellen Sie in OpenProject unter *Mein Konto → Zugriffstoken* einen neuen Key und speichern Sie ihn unter `/settings`.
- **Kein Zugriff auf das zugewiesene Projekt (HTTP `403` / `404`):**
  Ihr OpenProject-Benutzer ist noch nicht Mitglied des zugewiesenen Projekts. Bitten Sie den Dozenten, Sie dem Projekt hinzuzufügen.
- **LLM-Verbindungsfehler:**
  Prüfen Sie `LLM_BASE_URL`, `LLM_API_KEY` und `LLM_MODEL` in `.env.client` und testen Sie mit `openproject-chain check --check-llm`.
