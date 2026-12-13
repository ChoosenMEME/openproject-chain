# OpenProject-Chain – Workshop-Server & Administration

Diese Anleitung richtet sich an **Dozenten und Administratoren**, die den zentralen Workshop-Server betreiben, Teilnehmer und Projekte in OpenProject 18 per CSV provisionieren und den Workshop live steuern.

*(Für die Teilnehmer-Dokumentation siehe [README.md](README.md).)*

---

## 1. Voraussetzungen

- Eine laufende **OpenProject-18-Instanz** mit aktiviertem MCP-Endpunkt (`/mcp`)
- Ein **OpenProject-Admin-API-Key** (oder Benutzer mit Rechten zum Anlegen von Benutzern, Projekten, Mitgliedschaften und Arbeitspaketen)
- **Weg A (empfohlen für Server):** Docker & Docker Compose sowie ein Reverse Proxy mit TLS (z. B. Nginx / Caddy für `https://dswvi.dynv6.net`)
- **Weg B (ohne Docker):** Python **3.12+**

---

## 2. Installation & Betrieb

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
  Stellen Sie sicher, dass unter `/mcp` das Streamable-HTTP-Transportprotokoll erreichbar ist (`OPENPROJECT_MCP_PATH=/mcp`, `MCP_SERVER_TRANSPORT=streamable_http` sind als Defaults im Code hinterlegt) und Teilnehmer ihre persönlichen API-Keys unter *Mein Konto → Zugriffstoken* anlegen dürfen.

---

## 3. CSV-Provisionierung (OpenProject-Benutzer, Projekte & Arbeitspakete)

Das idempotente Provisionierungs-Skript `scripts/provision_from_csv.py` (auch als `openproject-chain provision-csv` verfügbar) legt Benutzer, Projekte, Projektmitgliedschaften, Arbeitspakete, Abhängigkeiten und Betreuerkommentare über den Server-Admin-`OPENPROJECT_API_KEY` in OpenProject 18 an – und übernimmt optional mit `--sync-server-db` die Zuordnung direkt in `server.sqlite`.

### Spaltenschema `users.csv` (Beispiel: `scripts/examples/users.example.csv`)

| Spalte | Pflicht | Beschreibung |
|---|---|---|
| `login` | Ja | Eindeutiger OpenProject-Benutzername (z. B. `ada.lovelace`) |
| `first_name` | Ja | Vorname |
| `last_name` | Ja | Nachname |
| `email` | Ja | Eindeutige E-Mail-Adresse |
| `password` | Ja | Initialpasswort in OpenProject |
| `display_name` | Ja | Anzeigename für die Anmeldung im Client-Webinterface |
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

Im Workshop ist `WP-11` der abgeschlossene Meilenstein **„Antrag eingereicht“** am 07.12.2026. `WP-12` bildet die Genehmigungswoche vom 08.12. bis 14.12.2026 ohne Arbeitsaufwand ab. `WP-13` prüft Datenzugang und Quellenlage; `WP-14` bis `WP-16` sind Kontrollmeilensteine für Methodik, Auswertung und Abgabefassung. Die CSV-Provisionierung setzt den Abgabemeilenstein `WP-10` auf den **08.02.2027** und ergänzt fehlende Termine bei bereits vorhandenen `WP-10` bis `WP-12` beim erneuten Lauf.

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

## 4. Funktionsübersicht des Workshop-Servers

### Instructor-Webinterface (`/instructor`)

- **Teilnehmer manuell verwalten:** Anzeigenamen (`display_name`) und zugewiesene `openproject_project_id` anlegen, bearbeiten, löschen oder bei einem Gerätewechsel die aktive Client-Session mit **„Session zurücksetzen“** freigeben.
- **Aufgaben-Freischaltung (`1A`–`2C`):** Jede Stufe einzeln freischalten oder sperren – alle verbundenen Clients erhalten die Änderung sofort per SSE.
- **OpenProject-Szenario-Steuerung:** **Seed Stage 1**, **Seed Stage 2** (Eskalationskommentar auf `WP-06`) und **Reset** für alle Projekte oder einzelne Teilnehmer.
- **Live-Fortschrittsmatrix:** Echtzeit-Übersicht aller Teilnehmer, deren Session-Status (`Aktiv` / `Offen`) und des Status jeder Aufgabenstufe (`Gesperrt`, `Bereit`, `Läuft`, `Validierungsfehler`, `Wartet auf HITL`, `Abgeschlossen`, `Abgebrochen`).
- **Plenums-Vergleichsansicht:** Aggregiert gewählte Forschungsmethode, Gesamtaufwand (AT) und zeitlichen Puffer (AT) aus den Aufgaben `2B` / `2C` für die Diskussion im Plenum.

### Server-CLI & Skripte

- `openproject-chain serve`: Startet den Workshop-Server (`--host`, `--port`).
- `openproject-chain provision-csv` / `scripts/provision_from_csv.py`: Idempotente CSV-Provisionierung.
- `scripts/seed_openproject.py`: Einzelnes Projekt direkt seeden oder zurücksetzen (`--project-id`, `--stage 1|2`, `--reset`).
- `scripts/check_connectivity.py`: Server-seitiger Konnektivitäts-Check für OpenProject REST v3, MCP und optional LLM.

### Wichtigste API-Endpunkte

| Methode & Pfad | Auth | Zweck |
|---|---|---|
| `GET /health` | Offen | Health-Check |
| `POST /api/v1/client/login` | Offen (Rate-Limit) | Login mit vorab angelegtem `display_name` (`404` unbekannt, `409` aktive Session); liefert `session_token` & Bootstrap (ohne OpenProject-API-Key) |
| `GET /api/v1/client/bootstrap` | Client Bearer | Aktuelle Projekt-/Szenario-Parameter & `unlocked_tasks` |
| `GET /api/v1/client/events` | Client Bearer | SSE-Stream für Live-Freischaltungen (`task_unlocked` / `task_locked`) |
| `POST /api/v1/client/runs` | Client Bearer | Run-Status & Metriken für Matrix und Plenumsvergleich melden |
| `GET /api/v1/instructor/dashboard` | Instructor-Cookie | Aggregierte Matrix & Plenumsdaten |
| `POST /api/v1/instructor/participants` | Instructor-Cookie | Teilnehmer manuell anlegen |
| `PATCH /api/v1/instructor/participants/{id}` | Instructor-Cookie | Teilnehmer / Projektzuweisung bearbeiten |
| `POST /api/v1/instructor/participants/{id}/reset-session` | Instructor-Cookie | Aktive Client-Session für Gerätewechsel zurücksetzen |
| `DELETE /api/v1/instructor/participants/{id}` | Instructor-Cookie | Teilnehmer löschen |
| `PATCH /api/v1/instructor/tasks/{task_id}` | Instructor-Cookie | Aufgabenstufe freischalten/sperren + SSE-Broadcast |
| `POST /api/v1/instructor/seed` | Instructor-Cookie | Stage 1, Stage 2 oder Reset ausführen |

---

## 5. Troubleshooting (Server)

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
