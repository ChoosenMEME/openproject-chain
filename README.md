# OpenProject-Chain – vereinfachter Workshop

**Experimenteller Branch:** Client und Server gemeinsam aus diesem Branch lokal bauen; nicht die
Main-Images verwenden. Für einen Test separate Datenverzeichnisse und neue Kursprojekte verwenden.
Bestehende Workspace-Dateien werden nicht überschrieben; Starter bei Bedarf gezielt zurücksetzen.
Die alte Präsentation, Umfragen und legacy Planungstests sind noch nicht migriert.

> **Hinweis für Dozenten / Admins:** Die Einrichtung und Administration des zentralen Workshop-Servers, die initiale Einrichtung von OpenProject 18 (inkl. Aktivierung des MCP-Servers) sowie die CSV-Provisionierung sind in [SERVER_SETUP.md](docs/SERVER_SETUP.md) dokumentiert.

**OpenProject-Chain** verbindet lokal bearbeitbare Python-Aufgaben zu MCP, LangChain, LCEL und LangGraph mit einer **OpenProject-18-Instanz** und dem zentralen Workshop-Server (`https://dswvi.dynv6.net`).

---

## 1. Voraussetzungen

- Ein **Anzeigename**, den Sie bei der Anmeldung selbst eingeben
- Ihr persönlicher **OpenProject-API-Key** für die Aufgaben mit OpenProject-Zugriff (siehe Abschnitt 3)
- Ein **LLM-API-Key** (OpenAI-kompatibler Endpunkt)
- **Weg A (empfohlen – mit Docker):** Docker Desktop / Docker Engine inkl. Docker Compose
- **Weg B (ohne Docker):** Python **3.12+** (`python --version`)

---

## 2. Installation & Start

### Weg A: Mit Docker (empfohlen)

#### Windows (PowerShell)

```powershell
git clone --branch feature/simplified-workshop https://github.com/ChoosenMEME/openproject-chain.git
cd openproject-chain

Copy-Item .env.client.example .env.client
```

#### macOS / Linux

```bash
git clone --branch feature/simplified-workshop https://github.com/ChoosenMEME/openproject-chain.git
cd openproject-chain

cp .env.client.example .env.client
```

Öffnen Sie `.env.client` und tragen Sie Ihre LLM-Zugangsdaten ein:

```dotenv
WORKSHOP_SERVER_URL=https://dswvi.dynv6.net
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=your_llm_api_key
LLM_MODEL=gpt-4o
# OPENPROJECT_API_KEY=your_personal_openproject_api_key  # alternativ direkt im Webinterface eingeben
```

Starten Sie anschließend den Client-Container:

```bash
docker compose -f docker/docker-compose.client.yml up -d --build
```

Öffnen Sie im Browser **http://localhost:8080**. Persistente Daten liegen im Docker-Volume `client_data` unter `/app/data`. Der Ordner `./workspace` ist als Bind-Mount nach `/app/workspace` eingebunden; bearbeitete Python-Dateien bleiben auf dem Host erhalten. Das Client-Image schreibt als Benutzer mit UID/GID 1000. Auf Linux muss dieser Benutzer den Host-Ordner `workspace/` beschreiben können.

Die Image-Compose-Datei zieht bei jedem Start `ghcr.io/choosenmeme/openproject-chain-client:latest`. Für einen lokalen Build aus dem Repository verwenden Sie stattdessen `docker compose -f docker/docker-compose.client.yml up -d --build`.

---

### Weg B: Ohne Docker (Python `venv` / `uv`)

<details>
<summary>Alternative Installation ohne Docker mit Python <code>venv</code> oder <code>uv</code> (aufklappen)</summary>

#### Windows (PowerShell)

```powershell
git clone --branch feature/simplified-workshop https://github.com/ChoosenMEME/openproject-chain.git
cd openproject-chain

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .

Copy-Item .env.client.example .env.client
```

#### macOS / Linux

```bash
git clone --branch feature/simplified-workshop https://github.com/ChoosenMEME/openproject-chain.git
cd openproject-chain

python3 -m venv .venv
source .venv/bin/activate
pip install -e .

cp .env.client.example .env.client
```

Öffnen Sie `.env.client` und tragen Sie Ihre LLM-Zugangsdaten ein (siehe Vorlage oben). Starten Sie anschließend das lokale Client-Webinterface:

```bash
openproject-chain ui
```

Öffnen Sie im Browser **http://127.0.0.1:8080**. Lokale Daten (`client_session.json`, `checkpoints.sqlite`, `side_effects.sqlite`, `runs/`) werden automatisch unter `./data` gespeichert.

<details>
<summary>Optional: Installation mit <code>uv</code> (aufklappen)</summary>

`uv` muss separat installiert werden. Die oben gezeigte Variante mit `venv` und `pip` benötigt es nicht. Installationsbefehle aus der [offiziellen uv-Dokumentation](https://docs.astral.sh/uv/getting-started/installation/):

```powershell
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Danach kannst du im geklonten Projekt stattdessen `uv sync` und `uv run openproject-chain ui` ausführen. `uv sync` legt die Projektumgebung an und installiert die Abhängigkeiten aus `uv.lock`.

</details>

</details>

### Aufgaben bearbeiten

Beim ersten Start werden `workspace/task_1a.py` bis `workspace/task_2c.py` angelegt. Vorhandene Dateien werden nicht überschrieben. Öffne die auf der Aufgabenseite angezeigte Datei in deinem lokalen Projektordner, ergänze die TODOs und speichere sie. Die schreibgeschützte Codeansicht aktualisiert sich automatisch. Zum Ausführen der gespeicherten Datei klicke auf „Ausführen“. Mit „Auf Starter zurücksetzen“ werden eigene Änderungen erst nach Bestätigung verworfen. Den Workspace-Pfad kannst du mit `WORKSPACE_DIR` anpassen.

---

## 3. Persönlichen OpenProject-API-Key erstellen

Jeder Teilnehmer arbeitet mit seinem **eigenen** OpenProject-API-Key (der Workshop-Server liefert niemals Admin-Keys aus):

1. Melden Sie sich im Browser in OpenProject 18 an.
2. Klicken Sie oben rechts auf Ihr Profilbild → **Mein Konto** → **Zugriffstoken** (*Access tokens*).
3. Erstellen Sie unter **API** einen neuen Token (`+ API`) und kopieren Sie ihn.
4. Legen Sie im Client beim ersten Start einen freien Benutzernamen fest. Hinterlegen und prüfen Sie den Key danach unter **Lokale Einstellungen** (Priorität 1, verschlüsselt in `data/client_session.json`) oder setzen Sie ihn lokal in `.env.client` als `OPENPROJECT_API_KEY=...` (Priorität 2, hilfreich für reine CLI-Läufe).

> **Datenschutz:** Ihr persönlicher `OPENPROJECT_API_KEY` verbleibt auf dem lokalen Client. Die UI speichert ihn verschlüsselt mit `data/client_secret.key` im Client-Datenverzeichnis; sichern Sie beide Dateien gemeinsam und schützen Sie das Datenverzeichnis vor fremdem Zugriff. Der Schlüssel wird niemals an den Workshop-Server gesendet. Synchronisiert werden nur OpenProject-Benutzer-ID, Benutzername, Kursprojektinformationen und der gemeldete Berechtigungsstatus. Die optionale `.env.client`-Variante ist eine Klartext-Konfiguration und sollte entsprechend geschützt werden.

---

## 4. Anmeldung & Funktionsübersicht (Webinterface)

Nach dem Start unter `http://localhost:8080` stehen folgende Bereiche bereit:

- **Workshop-Anmeldung (`/`)**: Beim ersten Start nur einen freien Benutzernamen festlegen. Das Profil erhält eine eindeutige ID und ein lokal gespeichertes Sitzungstoken. Ein fremder oder bereits vergebener Name öffnet kein bestehendes Profil. Es gibt weder Teilnehmerpasswort noch OAuth oder API-Key-Anmeldung. Ohne OpenProject-Key bleiben Kursinhalte und Umfragen nutzbar.
- **Lokale Einstellungen (`/settings`)**: Persönlichen OpenProject-API-Key eingeben, ändern, entfernen oder prüfen. Die Prüfung ermittelt erreichbare, vom Kursserver freigegebene Projekte sowie Lese-, Erstell-, Bearbeitungs- und gegebenenfalls Löschrechte ohne Schreibzugriff. Genau ein geeignetes, freies Kursprojekt wird automatisch zugewiesen; bei mehreren kann eines ausgewählt werden. Eine bestehende abweichende Serverzuordnung bleibt bestehen. Der Kursserver erhält Identität, Kursprojektinformationen und Berechtigungsstatus, niemals den API-Key. Aufgaben mit OpenProject-Zugriff prüfen die erforderlichen Rechte vor dem Start erneut. Nach lokalem Abmelden oder Geräteverlust gibt der Instructor über „Session zurücksetzen“ einen einmaligen Code aus; unter `/recover` wird damit dasselbe Profil wiederhergestellt. Der Code ist nach Gebrauch ungültig.
- **OpenProject öffnen**: Der Link steht in der Hauptnavigation und den lokalen Einstellungen auch ohne API-Key bereit. Sein Ziel kommt ausschließlich aus der gültigen HTTP(S)-Adresse in `GET /api/v1/client/bootstrap` und folgt Änderungen der Server-Konfiguration. Bei Projektzuweisung erscheint zusätzlich **Kursprojekt öffnen**. Beide Links öffnen einen neuen Tab ohne Zugangsdaten.
- **Dynamische Aufgaben-Navigation & SSE**: Sobald der Dozent eine Aufgabenstufe (vier Aufgaben) freischaltet, werden die gesperrten Menüpunkte und Dashboard-Buttons live per Server-Sent Events (SSE) aktualisiert. Ist der Workshop-Server vorübergehend nicht erreichbar, greift der Offline-Cache (`client_state_cache.json`).
- **Dark-/Light-Mode**: Umschalter im Header (Standard: Light Mode, persistent in `localStorage`).
- **Übersicht (`/dashboard`)**: Zeigt Ihr zugewiesenes OpenProject-Projekt, die den Freischaltungsstatus aller vier Aufgaben.
- **Aufgabe 1 (1A):** Agent ausführen und Tool-Aufrufe beobachten.
- **Aufgabe 2 (1B):** Feedback mit Structured Output auswerten.
- **Aufgabe 3 (2B):** Vorschlag prüfen und höchstens zweimal korrigieren.
- **Aufgabe 4 (2C):** Menschliche Freigabe, dann ein Arbeitspaket erstellen.
- **Umfragen (`/polls`)**: Live-Umfragen des Dozenten (Einfachauswahl, Mehrfachauswahl, Skala, Freitext). Ein Zähler-Badge in der Seitenleiste zeigt, wie viele **offene, noch unbeantwortete** Fragen anstehen. Neue Fragen, Schließungen und – sofern freigegeben – Ergebnisse erscheinen live per SSE/HTMX ohne Seitenreload. Solange eine Frage offen ist, können Sie Ihre Antwort beliebig oft ändern (pro Frage zählt nur die letzte Antwort); danach ist sie gesperrt. Bei anonymen Umfragen sieht niemand Ihren Namen. Ein gerade ausgefülltes Formular wird bei Listenänderungen nicht überschrieben. Umfragen benötigen eine Verbindung zum Workshop-Server (kein Offline-Cache). Tastatur: Alle Optionen sind per Tab/Pfeiltasten/Leertaste bedienbar.

---

## 5. Client-CLI-Referenz

Die Aufgaben werden über das lokale Webinterface mit den Dateien in `workspace/` ausgeführt. Die CLI enthält weiterhin `openproject-chain ui`, `serve`, `check`, `provision-csv` und `version`. Der Befehl `check` prüft Workshop-Server, OpenProject und optional die LLM-Verbindung ohne Aufgaben auszuführen.

---

## 6. Troubleshooting (Client)

- **PowerShell blockiert `.\.venv\Scripts\Activate.ps1`:**
  Führen Sie einmalig `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned` aus oder rufen Sie direkt `.\.venv\Scripts\openproject-chain.exe ui` auf.
- **Port `8080` bereits belegt:**
  Starten Sie mit anderem Port: `openproject-chain ui --port 8090` (oder setzen Sie `CLIENT_UI_PORT=8090`).
- **„Dieser Benutzername ist bereits vergeben“ (HTTP `409`):**
  Wählen Sie beim ersten Start einen anderen freien Namen. Wenn es Ihr bestehendes Profil ist, bitten Sie den Instructor um einen einmaligen Wiederherstellungscode und öffnen `/recover`. Der Name allein berechtigt nicht zum Zugriff.
- **OpenProject-Authentifizierung fehlgeschlagen (HTTP `401`):**
  Der persönliche API-Key ist ungültig oder abgelaufen. Erstellen Sie in OpenProject unter *Mein Konto → Zugriffstoken* einen neuen Key und speichern Sie ihn unter `/settings`.
- **Kein Zugriff auf das zugewiesene Projekt (HTTP `403` / `404`):**
  Ihr OpenProject-Benutzer ist noch nicht Mitglied des zugewiesenen Projekts. Bitten Sie den Dozenten, Sie dem Projekt hinzuzufügen.
- **LLM-Verbindungsfehler:**
  Prüfen Sie `LLM_BASE_URL`, `LLM_API_KEY` und `LLM_MODEL` in `.env.client` und testen Sie mit `openproject-chain check --check-llm`.
