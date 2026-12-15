# OpenProject-Chain – Workshop-Server & Administration

Diese Anleitung richtet sich an **Dozenten und Administratoren**, die den zentralen Workshop-Server betreiben, Teilnehmer und Projekte in OpenProject 18 per CSV provisionieren und den Workshop live steuern.

*(Für die Teilnehmer-Dokumentation siehe [README.md](../README.md); Aufgaben und Musterlösungen stehen in [AUFGABEN_UND_LOESUNGEN.md](AUFGABEN_UND_LOESUNGEN.md).)*

---

## 1. Voraussetzungen

- Eine laufende **OpenProject-18-Instanz** mit aktiviertem MCP-Endpunkt (`/mcp`)
- Ein **OpenProject-Admin-API-Key** (oder Benutzer mit Rechten zum Anlegen von Benutzern, Projekten, Mitgliedschaften und Arbeitspaketen)
- **Weg A (empfohlen für Server):** Docker & Docker Compose sowie ein Reverse Proxy mit TLS (z. B. Nginx / Caddy für `https://dswvi.dynv6.net`)
- **Weg B (ohne Docker):** Python **3.12+**

---

## 2. Initiale Einrichtung von OpenProject 18 (Pflicht für MCP & API)

> **Wichtig:** Der integrierte MCP-Server von OpenProject 18 (`/mcp`) ist nach einer Neuinstallation **nicht automatisch aktiv**. Ohne diese Ersteinrichtung schlagen alle MCP-Verbindungen (Aufgaben `1A`–`2C` sowie `check_connectivity.py`) fehl.

### 2.1 MCP-Server in OpenProject 18 aktivieren

1. Melden Sie sich als **Administrator** in Ihrer OpenProject-18-Instanz an.
2. Öffnen Sie **Administration → Künstliche Intelligenz (KI) → Model Context Protocol (MCP)** (*Administration → Artificial Intelligence (AI) → Model Context Protocol (MCP)*).
3. Aktivieren Sie den **MCP-Server** global. Der Endpunkt wird automatisch unter `https://<openproject-host>/mcp` per Streamable HTTP bereitgestellt (im Workshop-Server sind `OPENPROJECT_MCP_PATH=/mcp` und `MCP_SERVER_TRANSPORT=streamable_http` als Standardwerte hinterlegt).
4. Prüfen Sie in derselben Ansicht, ob die benötigten MCP-Werkzeuge (Arbeitspakete suchen, lesen, erstellen und bearbeiten sowie Aktivitäten/Kommentare und Projekte) aktiv sind und das Antwortformat zu den Modellen passt.

> **Hinweis:** Der integrierte OpenProject-MCP-Server ist ein Enterprise-Add-on (verfügbar ab OpenProject 17.2 bzw. OpenProject 18).

### 2.2 API-Tokens global freischalten

1. Öffnen Sie **Administration → API und Webhooks** (*Administration → API and webhooks*).
2. Aktivieren Sie die Option **API-Tokens aktivieren** (*Enable API tokens*).
3. Ohne diese Einstellung lehnt OpenProject sowohl den serverseitigen Admin-Key als auch alle persönlichen Teilnehmer-API-Keys unter *Mein Konto → Zugriffstoken* für REST v3 und `/mcp` ab.

### 2.3 Rollen, Arbeitspaket-Typen, Status & Sprache prüfen

- **Rolle `Project admin`:** Unter *Administration → Rollen und Rechte* muss die Rolle `Project admin` existieren und Lese-, Erstell- sowie Bearbeitungsrechte für Arbeitspakete, Relationen und Kommentare besitzen (wird bei der CSV-Provisionierung zentral zugewiesen).
- **Typen & Status:** Die Arbeitspaket-Typen `Task` und `Milestone` sowie die Status `New`, `In progress`, `Closed` und `Rejected` (für abgebrochene Arbeitspakete in Aufgabe 2C) müssen in der Instanz aktiv sein.
- **Sprache:** Unter *Administration → Systemeinstellungen → Anzeige* muss Deutsch (`de`) aktiviert sein (Standardwert in `users.csv`).

### 2.4 Admin-API-Key anlegen & MCP-Zugriff testen

1. Erstellen Sie für den Administrator-Account unter *Mein Konto → Zugriffstoken* einen API-Token (`+ API`) und tragen Sie ihn als `OPENPROJECT_API_KEY` in `.env.server` ein.
2. Prüfen Sie nach dem Start bzw. der Konfiguration des Servers die Erreichbarkeit von REST v3 und `/mcp` mit:

```bash
python scripts/check_connectivity.py
```

---

## 3. Installation & Betrieb

Klonen Sie das Repository und führen Sie die folgenden Befehle im Projektverzeichnis aus:

```bash
git clone https://github.com/ChoosenMEME/openproject-chain.git
cd openproject-chain
```

### Passwort-Hash & Session-Secret erzeugen

Erzeugen Sie vor dem Start einen PBKDF2-Passwort-Hash für das Instructor-Login sowie ein zufälliges `SESSION_SECRET_KEY`:

```bash
python -c "from openproject_chain.server.security import hash_password; import secrets; print('INSTRUCTOR_PASSWORD_HASH=' + hash_password('DEIN-PASSWORT')); print('SESSION_SECRET_KEY=' + secrets.token_urlsafe(32))"
```

Konfigurieren Sie `.env.server` (Vorlage `.env.server.example`):

```dotenv
OPENPROJECT_BASE_URL=https://your-openproject18-instance.example.com
OPENPROJECT_API_KEY=replace_with_openproject_admin_api_key

INSTRUCTOR_USERNAME=instructor
INSTRUCTOR_PASSWORD_HASH=replace_with_password_hash
SESSION_SECRET_KEY=replace_with_random_secret_key

# Optionales aktuelles Szenariodatum (Code-Default: 2026-12-15)
# SCENARIO_CURRENT_DATE=2026-12-15
```

### Weg A: Mit Docker (`docker/docker-compose.server.image.yml`)

```bash
cp .env.server.example .env.server
# .env.server ausfüllen

docker compose -f docker/docker-compose.server.image.yml up -d
```

Der Server lauscht auf Port `8000` (`/health`, `/instructor`) und persistiert `server.sqlite` im Volume `server_data` unter `/app/data`.

Die Image-Compose-Datei zieht bei jedem Start `ghcr.io/choosenmeme/openproject-chain-server:latest`. Für einen lokalen Build aus dem Repository verwenden Sie stattdessen `docker compose -f docker/docker-compose.server.yml up -d --build`.

### Weg B: Ohne Docker (Python `venv`)

#### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .

Copy-Item .env.server.example .env.server
# .env.server ausfüllen

openproject-chain serve
```

#### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

cp .env.server.example .env.server
# .env.server ausfüllen

openproject-chain serve
```

Ohne Docker speichert der Server seine Datenbank standardmäßig unter `./data/server.sqlite` (`DATA_DIR=./data`).

### Reverse-Proxy- & OpenProject-18-Checkliste

- **Reverse Proxy (z. B. Nginx vor `https://dswvi.dynv6.net`):**
  Für SSE (`/api/v1/client/events`) muss Pufferung deaktiviert sein:
  ```nginx
  proxy_buffering off;
  proxy_cache off;
  proxy_read_timeout 3600s;
  ```
- **OpenProject 18 MCP:**
  Die vollständige Ersteinrichtung (Aktivierung unter *Administration → Künstliche Intelligenz (KI) → Model Context Protocol (MCP)* und Freischaltung von *API-Tokens aktivieren*) ist in Abschnitt 2 beschrieben. Im Workshop-Server sind `OPENPROJECT_MCP_PATH=/mcp` und `MCP_SERVER_TRANSPORT=streamable_http` als Defaults hinterlegt.

---

## 4. CSV-Provisionierung (OpenProject-Benutzer, Projekte & Arbeitspakete)

Das idempotente Provisionierungs-Skript `scripts/provision_from_csv.py` (auch als `openproject-chain provision-csv` verfügbar) legt Benutzer, Projekte, Projektmitgliedschaften, Arbeitspakete, Abhängigkeiten und Betreuerkommentare über den Server-Admin-`OPENPROJECT_API_KEY` in OpenProject 18 an – und übernimmt optional mit `--sync-server-db` die Zuordnung direkt in `server.sqlite`.

Mit `--sync-server-db` werden vorhandene Projektzuweisungen weiter in `server.sqlite` übernommen und dienen zugleich als serverseitige Kursprojektliste. Neue Teilnehmerprofile entstehen beim ersten Client-Start ausschließlich durch Eingabe eines freien Benutzernamens; ein vorhandener Name oder vorbereiteter Platz kann nicht allein durch Namenseingabe übernommen werden. Nach Prüfung des persönlichen API-Keys wird genau ein geeignetes, noch freies Kursprojekt automatisch zugewiesen. Bei mehreren geeigneten Projekten wählen Teilnehmende in den lokalen Einstellungen; die Auswahl ist auf die Serverliste beschränkt. Eine bereits abweichend zugewiesene Projekt-ID wird nicht überschrieben. Falls kein Projekt geeignet oder freigegeben ist, weisen Sie es im Instructor-Webinterface zu. Bereits aktive Profile und deren Aufgabenfortschritt bleiben erhalten. Bei einem Gerätewechsel widerrufen Sie die alte Sitzung über „Session zurücksetzen“ und geben den angezeigten einmaligen Wiederherstellungscode direkt an die betreffende Person weiter. Der Code wird nur als Hash gespeichert und kann unter `/recover` genau einmal verwendet werden.

Die OpenProject-Adresse wird weiterhin nur serverseitig über `OPENPROJECT_BASE_URL` festgelegt und im Client-Bootstrap übertragen. Der Client bietet „OpenProject öffnen“ und bei Zuordnung „Kursprojekt öffnen“ als externe Links an. Persönliche API-Keys bleiben lokal. Nach `/api/v3/users/me` ermittelt der Client über Projektliste, [HAL-Links](https://www.openproject.org/docs/api/introduction/) und [Capabilities](https://www.openproject.org/docs/api/endpoints/actions-capabilities/) die Arbeitspaket-Rechte mit ausschließlich lesenden Requests. Der Kursserver erhält Benutzer-ID, Login und Statusdaten für die Instructor-Übersicht. Diese clientseitig gemeldeten Rechte sind reine Statusinformationen und werden nicht als serverseitige Autorisierung verwendet. Ohne API-Key können Teilnehmer weiterhin Kursinhalte und Umfragen nutzen. Für OpenProject-Aufgaben benötigt das Profil zusätzlich eine Projektzuweisung. Admin-API-Keys werden niemals über Client-Endpunkte ausgeliefert.

### Spaltenschema `users.csv` (Beispiel: `scripts/examples/users.example.csv`)

| Spalte | Pflicht | Beschreibung |
|---|---|---|
| `login` | Ja | Eindeutiger OpenProject-Benutzername (z. B. `ada.lovelace`) |
| `first_name` | Ja | Vorname |
| `last_name` | Ja | Nachname |
| `email` | Ja | Eindeutige E-Mail-Adresse |
| `password` | Ja | Initialpasswort in OpenProject |
| `display_name` | Ja | Anzeigename für den vorbereiteten Datenbankeintrag; ein Client kann diesen Eintrag nicht allein durch Namenseingabe übernehmen |
| `admin` | Nein | `true` / `false` (Standard: `false`) |
| `status` | Nein | `active`, `locked` oder `invited` (Standard: `active`) |
| `language` | Nein | OpenProject-Sprache, standardmäßig `de`; muss in der Instanz aktiviert sein |

### Spaltenschema `projects.csv` (Beispiel: `scripts/examples/projects.example.csv`)

Jedes Projekt steht genau einmal in dieser Datei. Die Arbeitspakete liegen separat in `work_packages.csv` und werden über `project_identifier` zugeordnet. Die Mitgliedsrolle ist für alle Teilnehmer zentral auf `Project admin` festgelegt.

| Spalte | Pflicht | Beschreibung |
|---|---|---|
| `project_identifier` | Ja | Eindeutiger Projekt-Slug in OpenProject (z. B. `ws-ada-lovelace`) |
| `project_name` | Ja | Anzeigename des Projekts |
| `project_description` | Ja | Projektbeschreibung (kann leer sein) |
| `member_login` | Ja | `login` aus `users.csv` für die Projektmitgliedschaft |
| `application_submitted_date` | Ja | Datum der Antragseinreichung (`YYYY-MM-DD`), im Workshop `2026-12-07`; die Abgabe liegt 63 Kalendertage später. Das Datum muss zum globalen `SCENARIO_CURRENT_DATE` passen. |

### Spaltenschema `work_packages.csv` (Beispiel: `scripts/examples/work_packages.example.csv`)

| Spalte | Pflicht | Beschreibung |
|---|---|---|
| `project_identifier` | Ja | Verweis auf genau ein Projekt aus `projects.csv` |
| `wp_ref` | Ja | Eindeutige Referenz-ID innerhalb des Projekts, z. B. `WP-01` |
| `wp_title` | Ja* | Titel des Arbeitspakets |
| `wp_type` | Ja | `Task` oder `Milestone` |
| `wp_status` | Ja | Statusname in OpenProject (`Closed`, `In progress`, `New`) |
| `effort_days` | Ja | Aufwand in Arbeitstagen (alternativ `effort_hours`; `0` bei Meilensteinen) |
| `wp_description` | Ja | Beschreibung des Arbeitspakets (kann leer sein) |
| `depends_on` | Ja | Vorgänger-Ref(s), z. B. `WP-01` oder `WP-01;WP-02` (leer falls ohne Vorgänger) |
| `comment` | Ja | Optionaler initialer Betreuerkommentar (kann leer sein; mehrere kommentierte AP pro Person sind möglich) |

Die `wp_ref` bleibt als technische Referenz in der AP-Beschreibung erhalten. Der sichtbare Titel (`wp_title`) enthält kein `[WP-XX]`-Präfix.

Die personalisierten CSV-Projekte enthalten jeweils `WP-01` bis `WP-10`: `WP-01` bis `WP-03` sind abgeschlossen, `WP-05` bis `WP-07` bilden die Interviewplanung und -auswertung ab, und `WP-10` ist der Abgabemeilenstein am **08.02.2027**. Die Antragseinreichung am 07.12.2026 steht in `projects.csv` als `application_submitted_date`. Die allgemeine Stage-1-Vorlage ohne personalisierte CSV-Dateien enthält weiterhin 16 Arbeitspakete.

### Beispiel-Aufrufe

```bash
# 1. Vorabprüfung (Schema, Referenzen, Zyklenfreiheit) ohne Schreibzugriffe:
python scripts/provision_from_csv.py \
  --users-csv scripts/examples/users.example.csv \
  --projects-csv scripts/examples/projects.example.csv \
  --work-packages-csv scripts/examples/work_packages.example.csv \
  --dry-run --sync-server-db

# 2. Live-Provisionierung + automatische Übernahme in server.sqlite:
openproject-chain provision-csv \
  --users-csv scripts/examples/users.example.csv \
  --projects-csv scripts/examples/projects.example.csv \
  --work-packages-csv scripts/examples/work_packages.example.csv \
  --sync-server-db
```

Bereits existierende Benutzer (`login` / `email`), Projekte (`identifier`), Mitgliedschaften, Arbeitspakete (Referenz in der Beschreibung oder Titel), Relationen und Kommentare werden bei Wiederholung sauber übersprungen.

---

## 5. Funktionsübersicht des Workshop-Servers

### Instructor-Webinterface (`/instructor`)

Beim Anlegen und Bearbeiten von Teilnehmern lädt die Oberfläche alle mit dem serverseitigen OpenProject-API-Key sichtbaren Projekte in ein Dropdown. Bereits zugewiesene Projekte bleiben sichtbar, sind aber für andere Teilnehmer gesperrt. Projektname und Identifier werden direkt aus OpenProject übernommen. Auch direkte API-Anfragen erhalten bei einer Doppelzuweisung HTTP 409. Falls die Projektliste nicht geladen werden kann, zeigt die Oberfläche den Fehler an und sperrt die Zuweisung bis zur erneuten Aktualisierung.

- **Teilnehmer manuell verwalten:** Anzeigenamen (`display_name`) und zugewiesene `openproject_project_id` anlegen, bearbeiten, löschen oder bei einem Gerätewechsel einen einmaligen Wiederherstellungscode ausgeben. Weisen Sie neu angelegten Client-Profilen das Projekt nach der ersten Anmeldung zu.
- **Aufgaben-Freischaltung (`1A`–`2C`):** Jede Stufe einzeln freischalten oder sperren – alle verbundenen Clients erhalten die Änderung sofort per SSE.
- **OpenProject-Szenario-Steuerung:** **Seed Stage 1**, **Seed Stage 2** (Eskalationskommentar auf `WP-06`) und **Reset** für alle Projekte oder einzelne Teilnehmer.
- **Live-Fortschrittsmatrix:** Echtzeit-Übersicht aller Teilnehmer, deren Session-Status (`Aktiv` / `Offen`) und des Status jeder Aufgabenstufe (`Gesperrt`, `Bereit`, `Läuft`, `Validierungsfehler`, `Wartet auf HITL`, `Abgeschlossen`, `Abgebrochen`).
- **Lernfortschritt und Hilfenutzung:** In der Teilnehmer-Matrix sind Tipp- und Lösungszähler sowie Details je Aufgabe sichtbar. Die Seite erhält Fortschrittsmeldungen über `/api/v1/instructor/events` und aktualisiert sich automatisch. Alle fünf Aufgaben (`1A`–`2C`) besitzen vier gestufte Tipps (Stufen 1–3 sowie Tipp 4 als Musterlösung).

Die Programmieraufgaben werden ausschließlich im lokalen Teilnehmer-Client aus `workspace/` ausgeführt. Der Workshop-Server führt keinen Teilnehmercode aus. Er liefert die drei Tipps und die Musterlösung pro freigeschalteter Aufgabe erst nach authentifizierter Freischaltung aus `server_resources/help.py`. Diese Datei wird nur in das Server-Image kopiert. Die Freischaltung ist idempotent und bleibt nach Gerätewechsel erhalten.

Beim Start ergänzt die Datenbankmigration `task_progress`, `counted_runs`, `task_hints` und `task_solutions`, ohne bestehende Teilnehmerdaten zu löschen. `counted_runs` verhindert doppelte Zählung derselben `run_id`; die Tabellen für Tipps und Lösungen besitzen eindeutige Schlüssel pro Teilnehmer und Aufgabe. Die vollständigen Ausführungsergebnisse und SQLite-Checkpoints bleiben lokal beim Teilnehmer. Bei Aufgabe 2C prüft der Client vor einer bestätigten Schreiboperation den Projektstand und die Arbeitspaketzugehörigkeit erneut und protokolliert angewendete Änderungen in `side_effects.sqlite`.

### Live-Umfragen (Mentimeter-ähnlich)

Unter **`/instructor/polls`** verwalten Sie Fragen mit Live-Auswertung. Daten liegen additiv in `server.sqlite` (Tabellen `polls`, `poll_responses`); die Aufgaben 1A–2C sind nicht betroffen.

**Fragen erstellen:** Formular „Neue Frage anlegen“ – Titel, Fragetext und Typ `single_choice`, `multiple_choice` (2–12 Optionen, eine pro Zeile), `scale` (Min/Max, höchstens 11 Stufen, optionale Endbeschriftungen) oder `open_text` (maximale Länge). Optionen: **anonym** (keine Teilnehmernamen in Anzeige und Export) und **Ergebnisse für Teilnehmende sichtbar**. Neue Fragen starten als `draft`; Typ und Optionen sind gesperrt, sobald Antworten vorliegen.

**Ablauf:** *Starten* (`open`, Teilnehmende sehen die Frage sofort) → *Schließen* (`closed`, keine Antworten mehr; bei freigegebenen Ergebnissen bleibt die Frage mit Ergebnis sichtbar) → *Zurücksetzen* (löscht alle Antworten, zurück auf `draft`; mit Bestätigung). Teilnehmende dürfen ihre Antwort bis zum Schließen ändern, pro Frage und Person existiert genau eine Antwort.

**Import:** Per Datei-Upload auf der Seite oder `POST /api/v1/instructor/polls/import` (JSON). Format: Liste oder `{"polls": [...]}` mit den Feldern `title`, `question`, `poll_type`, `options`, `scale`, `max_length`, `anonymous`, `show_results_to_clients`. Importierte Fragen sind Entwürfe. Beispiel mit allen vier Typen: `scripts/examples/polls.example.json` (max. 512 KB).

**Export:** Pro Frage als JSON oder CSV (`GET /api/v1/instructor/polls/{id}/export?format=json|csv`); CSV-Zellen sind gegen Tabellenkalkulations-Formeln geschützt.

**Präsentationsmodus (Beamer):** *Präsentieren* öffnet `/instructor/polls/{id}/present` – ohne Seitenleiste, mit großer Schrift, Live-Zähler `X / Y abgegeben` (Y = Teilnehmende mit aktiver Session, mindestens X) und Live-Balken bzw. Karten (Freitext). Steuerung: *Ergebnisse ein-/ausblenden* (gilt gleichzeitig für die Teilnehmenden), *Starten/Schließen*, *Vorherige/Nächste Frage* (wechselt nur die Ansicht, ändert keinen Status; Tastatur: Pfeil links/rechts, Esc beendet). Die Ansicht aktualisiert sich über den separaten Instructor-SSE-Stream `GET /api/v1/instructor/polls/events`.

### Server-CLI & Skripte

- `openproject-chain serve`: Startet den Workshop-Server (`--host`, `--port`).
- `openproject-chain provision-csv` / `scripts/provision_from_csv.py`: Idempotente CSV-Provisionierung.
- `scripts/seed_openproject.py`: Einzelnes Projekt direkt seeden oder zurücksetzen (`--project-id`, `--stage 1|2`, `--reset`).
- `scripts/check_connectivity.py`: Server-seitiger Konnektivitäts-Check für OpenProject REST v3, MCP und optional LLM.

### Wichtigste API-Endpunkte

| Methode & Pfad | Auth | Zweck |
|---|---|---|
| `GET /health` | Offen | Health-Check |
| `POST /api/v1/client/login` | Offen (Rate-Limit) | Erstes Anlegen eines isolierten Teilnehmerprofils mit freiem `display_name`; liefert `session_token` & Bootstrap (ohne OpenProject-API-Key) |
| `POST /api/v1/client/recover` | Offen (Rate-Limit) | Einmaligen Instructor-Code gegen ein neues Sitzungstoken für dasselbe Profil tauschen |
| `GET /api/v1/client/bootstrap` | Client Bearer | Aktuelle Projekt-/Szenario-Parameter & `unlocked_tasks` |
| `PUT /api/v1/client/openproject-identity` | Client Bearer | OpenProject-Identität, freigegebene Kursprojektinformationen und Berechtigungsstatus synchronisieren; optional ein freies Kursprojekt aus der Serverliste wählen oder Verknüpfung entfernen; kein API-Key |
| `GET /api/v1/client/events` | Client Bearer | SSE-Stream für Live-Freischaltungen (`task_unlocked` / `task_locked`) |
| `POST /api/v1/client/runs` | Client Bearer | Run-Status & Metriken für Matrix und Plenumsvergleich melden |
| `GET /api/v1/instructor/dashboard` | Instructor-Cookie | Aggregierte Matrix & Plenumsdaten |
| `GET /api/v1/instructor/events` | Instructor-Cookie | SSE für Lernfortschritt |
| `GET /api/v1/client/tasks/{task_id}/help` | Teilnehmer-Token | Bereits freigeschaltete Hilfen |
| `POST /api/v1/client/tasks/{task_id}/hints/{number}` | Teilnehmer-Token | Nächsten Tipp freischalten |
| `POST /api/v1/client/tasks/{task_id}/solution` | Teilnehmer-Token | Musterlösung freischalten |
| `POST /api/v1/instructor/participants` | Instructor-Cookie | Teilnehmer manuell anlegen |
| `PATCH /api/v1/instructor/participants/{id}` | Instructor-Cookie | Teilnehmer / Projektzuweisung bearbeiten |
| `POST /api/v1/instructor/participants/{id}/reset-session` | Instructor-Cookie | Alte Sitzung widerrufen und einmaligen Wiederherstellungscode ausgeben |
| `DELETE /api/v1/instructor/participants/{id}` | Instructor-Cookie | Teilnehmer löschen |
| `PATCH /api/v1/instructor/tasks/{task_id}` | Instructor-Cookie | Aufgabenstufe freischalten/sperren + SSE-Broadcast |
| `POST /api/v1/instructor/seed` | Instructor-Cookie | Stage 1, Stage 2 oder Reset ausführen |
| `GET /api/v1/client/polls` | Client Bearer | Offene Umfragen (und geschlossene mit freigegebenen Ergebnissen) inkl. eigener Antwort |
| `PUT /api/v1/client/polls/{id}/answer` | Client Bearer | Antwort senden/ändern (`409` wenn nicht `open`, `422` ungültig) |
| `GET /api/v1/client/polls/{id}/results` | Client Bearer | Freigegebene Ergebnisse (`403` sonst) |
| `GET/POST /api/v1/instructor/polls` | Instructor-Cookie | Fragen auflisten / anlegen |
| `GET/PATCH/DELETE /api/v1/instructor/polls/{id}` | Instructor-Cookie | Frage lesen / ändern / löschen |
| `POST /api/v1/instructor/polls/{id}/open\|close\|reset` | Instructor-Cookie | Statuswechsel bzw. Antworten löschen |
| `POST /api/v1/instructor/polls/import` | Instructor-Cookie | Bulk-Import (JSON) |
| `GET /api/v1/instructor/polls/{id}/results` / `…/export` | Instructor-Cookie | Auswertung / JSON- bzw. CSV-Export |
| `GET /api/v1/instructor/polls/events` | Instructor-Cookie | SSE-Stream für Präsentationsansicht |

Neue SSE-Events auf `/api/v1/client/events`: `poll_opened`, `poll_closed`, `poll_results_updated` (Ergebnis-Updates nur, wenn die Ergebnisse freigegeben sind).

---

## 6. Troubleshooting (Server)

- **OpenProject liefert `401` / `403` beim Seeding oder CSV-Provisioning:**
  Prüfen Sie, ob `OPENPROJECT_API_KEY` in `.env.server` einem Benutzer mit **Admin-Rechten** gehört (für User- und Projektanlage erforderlich).
- **Fehlermeldung „Rolle '...' unbekannt“ in CSV-Provisionierung:**
  Die zentral festgelegte Rolle `Project admin` muss in OpenProject unter *Administration → Rollen und Rechte* vorhanden sein.
- **Benutzeranlage liefert HTTP 422:**
  Die Provisionierung zeigt das von OpenProject abgelehnte Feld und die Fehlermeldung an. Prüfen Sie insbesondere die aktivierte Sprache (`language`, Standard `de`) und die Passwortregeln Ihrer Instanz.
- **OpenProject 18 MCP-Endpunkt antwortet nicht:**
  Prüfen Sie `OPENPROJECT_BASE_URL` (ohne nachgestellten Slash oder Pfad) und ob das MCP-Feature in OpenProject 18 unter `/mcp` aktiv ist.
- **Live-Freischaltung kommt im Client verzögert oder bricht ab:**
  Im Reverse Proxy `proxy_buffering off;` und ein ausreichendes `proxy_read_timeout` setzen, damit SSE-Streams nicht gepuffert oder nach 60 s geschlossen werden.
