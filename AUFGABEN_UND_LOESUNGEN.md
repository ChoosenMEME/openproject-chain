# OpenProject-Chain: Aufgaben und Musterlösungen

Dieses Dokument erklärt die fünf Workshop-Aufgaben 1A, 1B, 2A, 2B und 2C. Die Lösungen sind **Beispiele**: LLM-Antworten, OpenProject-IDs und Aufwände können je nach Projekt abweichen. Maßgeblich sind der tatsächliche Projektstand, die fachlichen Regeln und der Validierungsbericht. Das Dokument enthält Lösungen und eignet sich daher als Dozentenunterlage oder zur Nachbereitung.

## Gemeinsames Szenario

Eine Bachelorarbeit untersucht den Einsatz von KI in kommunalen Verwaltungsverfahren. Der initiale Plan enthält 16 Arbeitspakete (AP): `WP-01` bis `WP-12`, das AP `WP-13` für Datenzugang und Quellenlage sowie drei Kontrollmeilensteine `WP-14` bis `WP-16`. Der Antrag wird am **07.12.2026** eingereicht. Die Wartewoche dauert vom **08.12. bis 14.12.2026**, parallel zur abgeschlossenen Vorarbeit, und verursacht keinen Arbeitsaufwand. Das aktuelle Szenariodatum ist der **15.12.2026**. Die feste Abgabefrist liegt **63 Kalendertage nach Antragseinreichung**, am **08.02.2027**. Bis dahin liegen 40 Wochentage; das Planungsbudget für offene AP beträgt weiterhin 30 Arbeitstage (AT). Das Stage-1-Seeding legt Betreuerkommentare zu `WP-03`, `WP-04`, `WP-05` und `WP-09` an. Stage 2 ergänzt auf `WP-06` die Eskalation: Die zugesagten Interviewpartner fallen aus. Nicht jedes AP hat einen Kommentar; mehrere Kommentare pro Person sind möglich. Die CSV-Beispieldaten und ein tatsächlich genutztes Projekt können davon abweichen.

Für die Aufgaben 2A bis 2C gilt zusätzlich: Der Gesamtaufwand **und** der kritische Pfad der offenen AP dürfen jeweils höchstens 30 AT betragen. Abgeschlossene AP einschließlich `WP-11` und `WP-12` bleiben unverändert. Die Abgabe braucht den aktiven Meilenstein `WP-10`; weitere aktive Kontrollmeilensteine sind zulässig, `WP-11` ist bereits abgeschlossen. `WP-05` bis `WP-07` müssen für eine Methode ohne Interviews ausdrücklich storniert oder fachlich umgewidmet werden.

## Aufgabe 1A: Projekt mit einem MCP-Agenten untersuchen

**Auftrag.** Lassen Sie den Agenten das zugewiesene OpenProject-Projekt lesen und in freier Sprache zusammenfassen: Was ist erledigt, was steht aus und welche Änderungen legt das Betreuerfeedback nahe?

**So arbeitet die Anwendung.** Ein nativer Tool-Calling-Loop verbindet das LLM direkt mit den OpenProject-MCP-Lesetools. Er kann Arbeitspakete, Kommentare und Relationen abfragen, verwendet hier aber keine Schreibtools. Nach höchstens zehn Iterationen zeigt die Anwendung Freitext, Tool-Protokoll, Tokenverbrauch und Laufzeit.

**Musterlösung für Stage 1.** Eine gute Antwort nennt `WP-01` bis `WP-03` als abgeschlossen, beschreibt die noch offenen Schritte und ordnet die vorhandenen Kommentare ein: Forschungsfrage eingrenzen (`WP-03`), EU AI Act berücksichtigen (`WP-04`), ein Datenschutz- und Einwilligungskonzept als eigenes AP planen (`WP-05`) und das positive Feedback zu `WP-09` einordnen. Sie verwechselt einen **Vorschlag** nicht mit einer bereits erfolgten Änderung in OpenProject. Kommentare, die im konkreten Projekt fehlen, dürfen nicht erfunden werden.

**Prüfen.** Stimmen AP-Status und Kommentarwortlaut mit OpenProject überein? Ist im Tool-Protokoll zu sehen, dass die nötigen Daten gelesen wurden? Wurde nichts geschrieben?

## Aufgabe 1B: Betreuerfeedback strukturiert auswerten

**Auftrag.** Überführen Sie vorhandene Kommentare in überprüfbare Änderungsvorschläge und vergleichen Sie das Ergebnis mit der freien Antwort aus 1A.

**So arbeitet die Anwendung.** Die LangChain-Kette lädt den Projektkontext per MCP, erzeugt ein strukturiertes `FeedbackAnalysisResult` und prüft es anschließend mit einem fachlichen Validator. Ein Vorschlag enthält unter anderem `action` (`create`, `update`, `ignore`), die Quell-Kommentar-ID, Ziel-AP und Aufwand. Der Validator meldet zum Beispiel unbekannte IDs, nicht berücksichtigte Kommentare, Änderungen an geschlossenen AP oder zu hohe Aufwände.

**Musterlösung für die vier Stage-1-Kommentare.** Die folgende Zuordnung zeigt eine mögliche fachliche Entscheidung. Die IDs müssen immer aus dem tatsächlich gelesenen Projekt stammen.

| Kommentar | Möglicher Vorschlag | Begründung |
| --- | --- | --- |
| `WP-03`: Forschungsfrage zu breit | `ignore` für das abgeschlossene AP; die Eingrenzung bei der neuen Forschungsfrage berücksichtigen | Ein geschlossenes AP darf nicht geändert werden. |
| `WP-04`: EU AI Act ergänzen | `update` von `WP-04`, zum Beispiel mit 8 Stunden Zusatzaufwand | Der rechtliche Rahmen gehört in die offene Theoriearbeit. |
| `WP-05`: Datenschutzkonzept nötig | `create` eines eigenen AP mit Priorität `high`, zum Beispiel 16 Stunden | Das Konzept muss vor empirischer Arbeit eingeplant werden. |
| `WP-09`: positives Layoutfeedback | `ignore` mit 0 Stunden | Der Kommentar verlangt keine Änderung. |

Bei `create` bleibt `target_work_package_id` leer; bei `update` wird die echte ID des Ziel-AP verwendet. `source_comment_id` muss jeweils die echte ID des Quellkommentars sein. Falls ein Projekt andere oder keine Kommentare enthält, wird die Analyse entsprechend angepasst.

**Prüfen.** Jeder Vorschlag muss auf einen echten Kommentar zurückgehen. `create` hat keine Ziel-ID, `update` eine vorhandene Ziel-ID und `ignore` null Stunden. Vergleichen Sie 1A und 1B nach Nachvollziehbarkeit, Aufwand, Laufzeit und Validierungsbefunden. Die Anwendung schreibt auch in 1B noch nichts nach OpenProject.

## Aufgabe 2A: Den Projektplan linear neu erstellen

**Auftrag.** Reagieren Sie auf den Ausfall aller Interviewpartner: Wählen Sie eine durchführbare Alternative, formulieren Sie die Forschungsfrage passend um und erstellen Sie einen Plan bis zur unveränderten Abgabefrist.

**So arbeitet die Anwendung.** Die lineare Kette lädt den Ist-Plan, analysiert die Rahmenbedingungen, wählt eine Methode, formuliert die Forschungsfrage um, entwirft den Plan, berechnet Aufwände und Abhängigkeiten und validiert ihn. Ein ungültiger Plan wird mit konkreten Befunden abgebrochen; 2A führt keine automatische Korrekturschleife aus.

**Musterlösung: Dokumentenanalyse.** Forschungsfrage: „Welche Chancen und Grenzen zeigen öffentlich zugängliche Dokumente zum Einsatz von KI in kommunalen Verwaltungsverfahren?“ Als Datengrundlage kommen vorab festgelegte kommunale Strategiepapiere, Beschlüsse und Verfahrensbeschreibungen infrage. Die Auswahlkriterien, Zugänglichkeit und Grenzen der Aussagekraft gehören in die Begründung. Es werden keine neuen Interviews benötigt.

Die folgende Tabelle ist ein **Beispielplan**, keine Anweisung, bestehende AP ohne Prüfung zu ändern. `WP-01` bis `WP-03` sowie `WP-11` und `WP-12` bleiben mit ihren ursprünglichen Titeln, IDs und Aufwänden erhalten.

| AP | Aktion | Inhalt | Offener Aufwand | Abhängigkeit | Phase |
| --- | --- | --- | ---: | --- | --- |
| `WP-01` bis `WP-03` | `keep` | Abgeschlossene Vorarbeiten unverändert | nicht mitgezählt | wie bisher | Grundlage |
| `WP-11` | `keep` | Antrag eingereicht am 07.12.2026 | 0 AT | – | Grundlage |
| `WP-12` | `keep` | Genehmigungswoche 08.–14.12.2026 | 0 AT | `WP-11` | Grundlage |
| `WP-04` | `update` | Vertiefte Literaturanalyse mit EU AI Act | 6 AT | `WP-03`, `WP-12` | Literatur |
| `WP-13` | `keep` | Datenzugang und Quellenlage prüfen | 2 AT | `WP-04` | Methodik |
| `WP-17` | `create` | Datenschutz- und Einwilligungskonzept | 2 AT | `WP-13` | Methodik |
| `WP-05` | `update` | Kriterienraster für Dokumentenanalyse | 3 AT | `WP-17` | Methodik |
| `WP-14` | `update` | Methode und Dokumentenauswahl abgestimmt | 0 AT | `WP-05` | Methodik |
| `WP-06` | `cancel` | Entfallende Experteninterviews | 0 AT | – | – |
| `WP-07` | `update` | Auswertung des Dokumentenkorpus | 6 AT | `WP-14` | Datenanalyse |
| `WP-15` | `keep` | Datenerhebung und Auswertung abgeschlossen | 0 AT | `WP-07` | Datenanalyse |
| `WP-08` | `keep` | Diskussion und Handlungsempfehlungen | 4 AT | `WP-15` | Diskussion |
| `WP-09` | `keep` | Endredaktion und Lektorat | 3 AT | `WP-08` | Schreiben/Abgabe |
| `WP-16` | `keep` | Abgabefassung geprüft | 0 AT | `WP-09` | Schreiben/Abgabe |
| `WP-10` | `keep` | Finale Abgabe am 08.02.2027, aktiver Meilenstein | 0 AT | `WP-16` | Schreiben/Abgabe |

Der offene Aufwand beträgt **26 AT** (`6 + 2 + 2 + 3 + 6 + 4 + 3`). Bei dieser durchgehenden Abhängigkeitskette ist auch der kritische Pfad 26 AT; der **Kapazitätspuffer** beträgt **4 AT**. Der Abgabe-Meilenstein bleibt am 08.02.2027, unabhängig davon, ob die geplanten Arbeiten früher fertig sind. Das gilt nur, wenn die im Projekt vorhandenen AP, Titel und Status zum Beispiel passen und der Plan tatsächlich so validiert wird. Die abgeschlossenen AP zählen nicht erneut in die 30 AT hinein.

**Prüfen.** Der Bericht muss alle acht Regeln bestehen: geschlossene AP unverändert, gültige und zyklusfreie Abhängigkeiten, kritischer Pfad und Gesamtaufwand höchstens 30 AT, ein rechtzeitiger Abgabe-Meilenstein `WP-10`, alle Pflichtphasen und eine ausdrückliche Entscheidung für `WP-05` bis `WP-07`. Ein Fehler bei 2A ist ein fachlicher Befund und liefert den Ansatzpunkt für 2B.

## Aufgabe 2B: Den Plan mit LangGraph überarbeiten und freigeben

**Auftrag.** Bearbeiten Sie ungültige Pläne gezielt nach, beziehen Sie bei Bedarf den Menschen ein und prüfen Sie vor jeder möglichen OpenProject-Änderung den konkreten Diff.

**So arbeitet die Anwendung.** Der LangGraph-Workflow speichert Methode, Forschungsfrage, Plan, Validierungsbericht und Revisionshistorie als Zustand. Nach einem Validierungsfehler überarbeitet er den Plan bis zur konfigurierten Grenze (standardmäßig vier Revisionen). Bleibt der Plan ungültig, pausiert er zur Eskalation. Bei einem gültigen Plan pausiert er zur menschlichen Freigabe und zeigt `CREATE`-, `UPDATE`- und `CANCEL`-Einträge. Im Standardmodus `dry_run` werden keine Änderungen in OpenProject geschrieben.

**Musterlösung.** Fällt im ersten Entwurf der Aufwand beispielsweise mit 34 AT zu hoch aus, lesen Sie den Befund `TOTAL_EFFORT_EXCEEDED` und verlangen eine fachlich begründete Eingrenzung des Dokumentenkorpus. Danach kann ein Plan wie oben mit 26 AT und 4 AT Puffer validiert werden. Prüfen Sie vor der Freigabe, ob der Diff tatsächlich den EU AI Act in `WP-04` berücksichtigt, das Datenschutz-AP ergänzt, `WP-05` und `WP-07` sinnvoll umwidmet, `WP-06` storniert und die geschlossenen AP unangetastet lässt. Bei weiterhin ungültigem Plan geben Sie in der Eskalation konkrete Hinweise (`retry_with_guidance`), wählen eine andere Methode (`change_method`) oder brechen ab. Bei einem gültigen Plan können Sie freigeben, Änderungen verlangen oder ablehnen. `live_write` ist nur nach bewusster Wahl dieses Modus und menschlicher Freigabe für echte Schreibvorgänge vorgesehen.

**Prüfen.** Revisionszähler, Validierungsbefunde und Diff müssen zusammenpassen. Eine Freigabe im `dry_run` zeigt den Ablauf, erzeugt aber keine OpenProject-Schreibvorgänge.

## Aufgabe 2C: Checkpoints, Replay und Fork vergleichen

**Auftrag.** Untersuchen Sie, wie sich ein pausierter Lauf fortsetzen oder ab einem früheren Zustand mit einer anderen Methode neu durchspielen lässt.

**So arbeitet die Anwendung.** Checkpoints liegen lokal in `checkpoints.sqlite`. Die Historie zeigt frühere Zustände und IDs. `Resume` setzt einen pausierten Lauf fort. `Replay` wiederholt ab einem Checkpoint im `dry_run`. `Fork` startet vor der Methodenwahl mit einer erzwungenen Alternativmethode; der ursprüngliche Verlauf bleibt erhalten. Der Vergleich zeigt acht Kriterien.

**Musterlösung.** Nehmen Sie für den Originalplan die Dokumentenanalyse aus 2A. Erzeugen Sie vor der Methodenwahl einen Fork mit einer Literaturstudie als Alternative. Formulieren Sie dafür eine auf veröffentlichte Forschung begrenzte Frage und planen Sie Literaturauswahl, Auswertung, Diskussion und Abgabe innerhalb von 30 AT. Vergleichen Sie dann (1) Methode, (2) Forschungsfrage, (3) Datengrundlage, (4) aktive/neue/stornierte AP, (5) Aufwand samt kritischem Pfad, (6) Puffer, (7) wissenschaftliche Eignung und (8) Risiken. Eine Literaturstudie kann beispielsweise weniger Zugangsrisiko haben, aber die konkrete Praxis einzelner Kommunen schwächer abbilden. Die bessere Variante ergibt sich aus dem belegten Datenzugang und dem validierten Plan, nicht allein aus dem größten Puffer.

**Prüfen.** Original und Fork behalten unterschiedliche Checkpoint-Verläufe. Replay und Fork laufen ohne OpenProject-Schreibzugriff. Die wissenschaftliche Eignung ist eine begründete Bewertung; bei konfiguriertem LLM kann sie vom Modell stammen und muss fachlich geprüft werden.

## Startpunkte

- Weboberfläche: `/tasks/1a`, `/tasks/1b`, `/tasks/2a`, `/tasks/2b` und `/tasks/2c` nach Anmeldung und Freischaltung.
- CLI: `openproject-chain task1a`, `task1b`, `task2a`, `task2b-start`, `task2b-resume`, `task2c-history`, `task2c-replay` und `task2c-fork`.
- Details zu Einrichtung und CLI-Optionen: [README.md](README.md); Server und Seed-Daten: [SERVER_SETUP.md](SERVER_SETUP.md).
