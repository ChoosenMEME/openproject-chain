# Regieplan für den Dozenten – OpenProject-Chain (180-Minuten-Seminar)

**Veranstaltung:** KI-Agenten mit LangChain und LangGraph – *Von Tool Calling zu kontrollierten agentischen Workflows am Beispiel OpenProject*<br>
**Hochschule Bremen · Wirtschaftsinformatik · Gesamtdauer:** 180 Minuten (00:00–03:00)<br>
**Repository:** `https://github.com/ChoosenMEME/openproject-chain`<br>
**Zentraler Workshop-Server:** `https://dswvi.dynv6.net` (`/instructor`, `/instructor/polls`)<br>
**Lokaler Teilnehmer-Client:** `http://localhost:8080`

---

## Checkliste vor Seminarbeginn (T−15 Min.)

1. **Server & OpenProject prüfen:** `https://dswvi.dynv6.net/instructor` im Browser öffnen und anmelden.
2. **Stage 1 sicherstellen:** Alle Teilnehmer-Kursprojekte müssen auf **Stage 1** stehen (**10 Arbeitspakete `WP-01`–`WP-10`**: 3 `Closed`, 1 `In progress` [`WP-04`], 6 `New` [`WP-05`–`WP-10`]; Abgabemeilenstein `WP-10` am `08.02.2027`).
3. **Aufgabenstatus prüfen:** Alle Aufgaben (`1A`–`2C`) sind zu Beginn **gesperrt** (`locked`).
4. **Umfragen importieren:** Unter `/instructor/polls` die Datei `docs/OpenProject-Chain_Umfragen.json` importieren. Alle 7 Umfragen liegen als `draft` (Entwurf) bereit.
5. **Beamer-Test:** `docs/OpenProject-Chain_Workshop_HSB.pptx` öffnen und zweites Browserfenster mit `/instructor/polls` für die Beamer-Präsentationsansicht (`/present`) bereithalten.

---

## Zeitlicher Ablaufplan (180 Minuten exakt)

| Zeit | Dauer | Folien | Thema & Dozenten-Aktionen |
|---|---:|---|---|
| **00:00–00:20** | 20 Min. | F1–F7 | **Kapitel 1 – Anwendungsfall & Einrichtung:** Begrüßung & Agenda (F1–F3), Bachelorarbeits-Szenario (`10 APs: WP-01..10`) & roter Faden (F4–F5), gemeinsames Setup mit **Docker Compose** als Hauptweg oder Python `.venv` als Alternative → `http://localhost:8080` (F6), OpenProject-API-Key unter `/settings` & Projektzuordnung prüfen (F7). **Support-Phase:** Bei lokalen Problemen kurz unterstützen oder Pair-Work bilden. |
| **00:20–00:35** | 15 Min. | F8–F14 | **Kapitel 2 – Was ist ein AI-Agent?:** **Umfrage 1** („Was ist ein AI-Agent?“, `open_text`) öffnen & auswerten (F9), Agenten-Definition & Abgrenzung zu RAG/MCP (F10–F11), Agent Loop & `days_until` (F12), **Umfrage 2** (`single_choice`, **Lösung: C**) (F13) & 7 zentrale Risiken (F14). |
| **00:35–00:50** | 15 Min. | F15–F23 | **Kapitel 3 – LangChain (Theorie):** Unternehmen & Open-Core (F16), Entwicklung von LangChain v0.1 bis v1.0 (F17), LangChain & LangSmith (4 Säulen) (F18), Chat Models & Message-Typen (F19), Tool Calling unter der Haube (F20), `@tool` Best Practices (F21), `create_agent()` (F22), MCP-Werkzeuge im Agenten (F23). |
| **00:50–01:05** | 15 Min. | F24–F26 | **Kapitel 3 – Praxisaufgabe 1A:** **Aufgabe `1A` im Cockpit freischalten!** Briefing (F24), Arbeitsphase `workspace/task_1a.py` mit TODO-Folie (F25, 10 Min.), Auswertung & Grenzen von Tool Traces (F26). *(Optional nach Arbeitsphase: Reserve R2 / F65)* |
| **01:05–01:15** | 10 Min. | F27–F31 | **Kapitel 4 – Structured Output, Pydantic & LCEL:** Anwendungsfall 1B (F28), `BaseModel` & Validierungsebenen (F29), `ChatPromptTemplate` & `with_structured_output()` (F30), LCEL-Pipeline & **Umfrage 3** (`single_choice`, **Lösung: B**) (F31). |
| **01:15–01:30** | 15 Min. | F32–F34 | **Kapitel 4 – Praxisaufgabe 1B:** **Aufgabe `1B` im Cockpit freischalten!** Briefing (F32), Arbeitsphase `workspace/task_1b.py` (F33, 9 Min.), Auswertung & Überleitung zur Projektplanung (F34). *(Optional nach Arbeitsphase: Reserve R3 / F66)* |
| **01:30–01:40** | 10 Min. | F35 | **Pause (10 Minuten, Uhrzeit `XX:XX` auf Folie mündlich ansagen):** Fortschrittsmatrix prüfen, Nachzügler bei `1A`/`1B` unterstützen. `2A` erst nach der Pause freischalten! |
| **01:40–01:55** | 15 Min. | F36–F41 | **Kapitel 5 – LangGraph Grundlagen & State:** Krise auf `WP-06` & Einführung LangGraph (F37), `StateGraph`/Super-Steps (F38), `PlanState` (`TypedDict`) (F39), State-Deltas & Reducer „für Dummies“ (F40), 8 deterministische Planungsregeln (`WP-01..03` Closed) & Zyklen-Abgrenzung (F41). |
| **01:55–02:10** | 15 Min. | F42–F45 | **Kapitel 5 – Praxisaufgabe 2A:** **Aufgabe `2A` im Cockpit freischalten!** *(Löst automatisch das Einspielen von **Stage 2** aus; im Cockpit prüfen bzw. bei Bedarf „Seed Stage 2“ manuell nachstoßen.)* Briefing (F42), Arbeitsphase `workspace/task_2a.py` (F43, 8 Min.), Auswertung & didaktisches Validierungsbeispiel (F44), **Umfrage 4** (`single_choice`, **Lösung: C**) (F45). *(Optional nach Arbeitsphase: Reserve R4 / F67)* |
| **02:10–02:30** | 20 Min. | F46–F51 | **Kapitel 6 – Conditional Edges, Zyklen & Aufgabe 2B:** Evaluator-Optimizer (F47), LangGraph Workflow-Muster (F48), `revisions >= 4` vs. `recursion_limit = 12` (F49). **Aufgabe `2B` im Cockpit freischalten!** Arbeitsphase `workspace/task_2b.py` (F50, 8 Min.), Auswertung & **Umfrage 5** (`single_choice`, **Lösung: B**) (F51). *(Optional nach Arbeitsphase: Reserve R5 / F68)* |
| **02:30–02:50** | 20 Min. | F52–F57 | **Kapitel 7 – Persistenz, HITL & Aufgabe 2C:** Checkpoints & `thread_id` (F53), `interrupt()` & `Command(resume=...)` (F54), Gesamtworkflow & Defense-in-Depth für Schreibzugriffe (F55). **Aufgabe `2C` im Cockpit freischalten!** Arbeitsphase `workspace/task_2c.py` inkl. Ablehnen/Freigeben-Test (F56, 6 Min.), reale Ergebnisse & Grenzen von Schreibserien (F57). *(Optional nach Arbeitsphase: Reserve R6 / F69)* |
| **02:50–03:00** | 10 Min. | F58–F63 | **Kapitel 8 – Risiken, Evaluation & Abschluss:** Indirect Prompt Injection & **Umfrage 6** (`single_choice`, **Lösung: C**) (F59), Fehlerfortpflanzung $P = p^n$ (F60), Evaluation (F61), Kritik & Ausblick (F62), **Umfrage 7** (`open_text` Reflexion) & Abschlussfazit (F63). |

---

## Übersicht der 7 Live-Umfragen (`/instructor/polls`)

| Nr. | Folie | Typ | Richtige Antwort | Zeitfenster |
|---:|---|---|---|---:|
| 1 | F9 | `open_text` (anonym) | Freitext (Cluster: Ziel, Tools, Entscheidungs-Loop) | 00:21–00:24 |
| 2 | F13 | `single_choice` | **C** (Kontextabhängige Auswahl & Nachsteuerung) | 00:31–00:33 |
| 3 | F31 | `single_choice` | **B** (Gültiges Schema ≠ fachliche Korrektheit) | 01:13–01:15 |
| 4 | F45 | `single_choice` | **C** (Regelverstöße ermitteln & begrenzt überarbeiten) | 02:08–02:10 |
| 5 | F51 | `single_choice` | **B** (Angemessenheit, Rechte & Auswirkungen prüfen) | 02:28–02:30 |
| 6 | F59 | `single_choice` | **C** (Kommentar als externe Daten behandeln) | 02:52–02:54 |
| 7 | F63 | `open_text` (anonym) | Freitext (Reflexion zur Verantwortungsgrenze) | 02:59–03:00 |

---

## Technische Ausweichmöglichkeiten (Notfallplan)

- **Einzelne Laptops kommen beim Setup nicht weiter:** Vorübergehend Pair-Work am Nachbar-Laptop nutzen; Umfragen laufen unabhängig vom OpenProject-Key auf `http://localhost:8080/polls`.
- **LLM-Endpunkt (z. B. GWDG SAIA) hat Rate-Limits oder Aussetzer:** Aufgaben-Ausführung im Client einzeln zeitversetzt starten; im Notfall zeigt der Dozent die Ausführung live am Beamer.
- **Stage 2 wurde bei `2A`-Unlock für ein Projekt übersprungen:** Im Instructor-Cockpit unter Szenario-Steuerung manuell auf **„Seed Stage 2“** klicken.
- **Versehentlich falsche Schreiboperation in `2C`:** Teilnehmende klicken auf `/dashboard` auf **„OpenProject-Projekt-Reset anfragen“**; Dozent bestätigt den Reset im Cockpit per Klick.
- **Zeitknappheit vor `2C`:** Folien F48 (Workflow-Muster) und F61–F62 auf Kernaussagen raffen; die vollständige Bearbeitung aller 5 Aufgaben (`1A`–`2C`) hat Vorrang.
