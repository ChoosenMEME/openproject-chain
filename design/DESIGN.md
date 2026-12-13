# DESIGN.md – Verbindliches Designsystem

**Version:** 1.2 (Ergänzung Umfragen) · Freigegeben: Sand & Burgundy · 12.12.2026  
**Geltungsbereich:** alle Seiten, Komponenten und Zustände der Webanwendung  
**Technische Referenz:** `design.css` · **Referenzansicht:** `preview.html`

## 1. Verbindlichkeit und Ziel

Dieses Dokument definiert die verbindliche visuelle und interaktive Gestaltung der Anwendung. Es gilt für bestehende und neue Oberflächen. MUST bezeichnet zwingende Anforderungen, SHOULD begründbar abweichende Empfehlungen. Abweichungen von MUST-Regeln erfordern eine dokumentierte Änderung dieses Designsystems. Fachliche Funktionalität, Datenmodell und Berechtigungen bleiben von diesem Dokument unberührt.

Die Oberfläche ist funktional, ruhig, präzise und konsistent. Sie ist für daten- und aufgabenorientierte Anwendungen ausgelegt. Informationshierarchie entsteht durch Abstände, Typografie, Ausrichtung und sparsam eingesetzte Farbe, nicht durch Dekoration.

- MUST: zentrale CSS-Variablen und gemeinsame Komponenten verwenden; keine parallelen lokalen Designsysteme.
- MUST: neue Seiten aus den bestehenden Komponenten zusammensetzen. Neue Varianten zentral definieren.
- MUST: keine Verläufe, Glassmorphism, dekorativen Schatten, Emojis als Funktionssymbole oder unnötige Animationen.
- SHOULD: vorhandene Funktionen und Bezeichnungen bei rein visuellen Änderungen unverändert lassen.

## 2. Design-Tokens

`design.css` ist die maschinenlesbare Referenz. Die freigegebene Palette **Sand & Burgundy** ist verbindlich. Light Mode ist der Standard; Dark Mode verwendet die ebenfalls freigegebenen Farbwerte. Andere Akzentpaletten sind nicht zulässig. Die neun vorgegebenen Grundfarben je Modus werden unverändert übernommen.

| Token | Light | Dark | Zweck |
|---|---|---|---|
| `--bg` | #F3EEE8 | #21191A | Arbeitsfläche |
| `--surface` | #FDFBF8 | #2D2324 | Karten, Header, Eingabefelder |
| `--sidebar-bg` | #EAE1D8 | #191314 | Navigation / Seitenleiste |
| `--text` | #372D2B | #F3E9E6 | Primärtext |
| `--muted` | #84736C | #BDA8A6 | Freigegebener gedämpfter Grundton; nicht für normalen Text im Light Mode |
| `--border` | #DED2C8 | #493638 | Dekorative Trennlinien |
| `--accent` | #803F50 | #D79BAA | Primäre Aktion, Links, Auswahl |
| `--accent-soft` | #EEDDE1 | #4B2C37 | Aktive Navigation, dezente Akzentflächen |
| `--on-accent` | #FFFFFF | #28171C | Text auf Akzent |
| `--surface-alt` | #F3EEE8 | #21191A | Hover, Tabellenkopf, dezente Hintergründe |
| `--muted-text` | #6D5E58 | #BDA8A6 | Lesbarer Sekundärtext und Platzhalter |
| `--control-border` | #84736C | #BDA8A6 | Interaktive Konturen |
| `--accent-hover` | #693240 | #E6B4BF | Primärer Hover |
| `--success` | #17663C | #86DBAA | Erfolgszustand |
| `--success-bg` | #E7F5EC | #173829 | Erfolgshintergrund |
| `--warning` | #865500 | #F2C06B | Warnung |
| `--warning-bg` | #FFF3DB | #3D301B | Warnhintergrund |
| `--danger` | #B42332 | #FF9CA5 | Fehler, destruktive Aktion |
| `--danger-bg` | #FDECEF | #442631 | Fehlerhintergrund |

**Kontrastregeln:** Die ersten neun Tokens sind die unveränderte Freigabepalette. Ergänzende Funktions-Tokens sind zentral definiert. `--muted` (#84736C) erreicht im Light Mode auf `--bg` nur 3,92:1 und auf `--surface` 4,37:1. MUST: normaler Sekundärtext verwendet daher `--muted-text` (#6D5E58), das auf Hintergrund, Oberfläche, Sidebar und weicher Akzentfläche mindestens 4,74:1 erreicht. `--border` dient nur der dekorativen Abgrenzung; interaktive Konturen nutzen `--control-border`. Die bisherigen semantischen Statusfarben bleiben bestehen. Die ergänzenden Hover- und Kontrastwerte ersetzen keine freigegebenen Grundfarben.

**Abstände:** 4, 8, 12, 16, 20, 24, 32, 40, 48, 64 px (`--s1` bis `--s10`).

**Radien:** 6 px für Eingaben und Buttons; 10 px für Karten und Dialoge; Pill-Radius ausschließlich für Statuskennzeichen. Rahmen 1 px. Schatten nur für schwebende Elemente wie Menüs und Dialoge. Keine Schatten für normale Karten.

**Typografie:** lokale Systemschrift (`Inter` sofern installiert, sonst System-UI). Keine externe Font-Abhängigkeit. Basis 14 px / 1,5; 12 px für Metadaten; 16 px für Abschnittstitel; 20 px für Unterseiten; 28 px für Hauptüberschriften; 24 px für Kennzahlen. Gewichte 400, 500, 600, 700. Keine Versalien für Fließtext. Tabellarische Ziffern bei Kennzahlen.

**Bewegung:** 120–180 ms, ausschließlich Farb- und Zustandsübergänge; `prefers-reduced-motion` beachten. Keine animierten Seitenwechsel.

## 3. Layout und Navigation

| Element | Vorgabe |
|---|---|
| Desktop-Sidebar | 240 px, links, `--sidebar-bg`, dezenter Rahmen; Logo oben, Navigation gruppiert, Profil unten |
| Kopfzeile | 64 px Mindesthöhe, Seitenkontext links, globale Aktionen rechts |
| Hauptbereich | Fluid, maximal 1440 px, 32 px Innenabstand (kompakt 20 px) |
| Grid | 12 Spalten als konzeptionelle Basis, 24 px Abstand; Karten gleichmäßig ausrichten |
| Seitenkopf | Titel, optional kurze Beschreibung, rechts maximal eine primäre Aktion |
| Tablet | Unter 1024 px Sidebar als aufklappbares Menü; Karten umbrechen |
| Mobil | Unter 640 px einspaltig, 16 px Innenabstand; Aktionen bei Bedarf umbrechen |

MUST: Navigation hat einen eindeutig sichtbaren aktiven Zustand. Mobile Navigation muss per Tastatur und Touch erreichbar sein, beim Schließen Fokus zurückgeben und darf Inhalte nicht unzugänglich machen. Tabellen dürfen innerhalb eines eigenen Containers horizontal scrollen, nie die ganze Seite. Formulare sind auf etwa 720 px Breite begrenzt; Listen dürfen die gesamte Breite nutzen.

## 4. Komponenten

| Komponente | Verbindliche Ausführung |
|---|---|
| Primärbutton | Akzentfläche, kontrastierende Schrift, 40 px Mindesthöhe, 6 px Radius; pro Aufgabenbereich höchstens ein primärer CTA |
| Sekundärbutton | Oberfläche, interaktiver Rahmen, Primärtext; keine konkurrierende Akzentfläche |
| Tertiärbutton | Text/Icon, dezenter Hover; gleiche zugängliche Fokusdarstellung |
| Destruktiv | Gefahrenfarbe, eindeutiges Verb; irreversible Aktionen bestätigen |
| Textfeld / Select | Sichtbares Label, mindestens 40 px hoch, interaktiver Rahmen, Fehlertext unter Feld; Placeholder ersetzt kein Label |
| Karte | Oberfläche, 1 px Rahmen, 10 px Radius, 20–24 px Padding; nur klickbar, wenn tatsächlich navigierbar |
| Tabelle | Kopfzeile mit Sekundärtext, horizontale Trennlinien, 48 px Zeilenhöhe als Richtwert; Sortierung und Auswahl explizit anzeigen |
| Status | Text + optional Symbol; dezenter semantischer Hintergrund; nie ausschließlich über Farbe kommunizieren |
| Tabs | Textbasiert, aktiver Tab eindeutig hervorgehoben, Tastatursteuerung gemäß Tab-Muster |
| Dialog | Max. 560 px (größer für komplexe Inhalte), Fokusmanagement, Titel, Beschreibung, Abbrechen/Bestätigen |
| Toast | Kurze nicht blockierende Rückmeldung, mit passender Live-Region; kritische Fehler dauerhaft im Kontext anzeigen |
| Umfrage-Balken (`.ds-poll-bars`) | Horizontale CSS-Balken: Füllung `--accent` auf Spur `--accent-soft` mit 1 px `--control-border`; Prozentwert und absolute Zahl immer als Text (tabellarische Ziffern), Balken nur ergänzend; ohne Chart-Framework |
| Auswahlfeld (`.ds-choice`) | Beschriftete Radio-/Checkbox-Zeile, 44 px hoch, ausgewählt = `--accent-soft` + `--accent`-Rahmen; Gruppen in `<fieldset>`/`<legend>` |
| Zähler-Badge (`.ds-badge`) | Pill in `--accent`/`--on-accent` für Anzahl offener, unbeantworteter Elemente in der Navigation; zusätzlich zugänglicher Text im Link |
| Präsentationsmodus (`.ds-present`) | Ausnahme für Beamer-Ansicht: ohne Sidebar, fluide große Typografie (`clamp`, Frage bis 64 px, Balken bis 48 px); nur Tokens, Kontraste unverändert |
| Icons | Einheitliche Outline-Symbole, 18–20 px, Strichstärke ca. 1,75; z. B. Lucide, lokal eingebunden; Icon-only-Aktionen benötigen zugängliche Namen |

## 5. Zustände und Interaktion

MUST: alle interaktiven Komponenten unterstützen Default, Hover, Focus-visible, Active und Disabled, sofern sinnvoll. Fokus: 2 px Akzent-Kontur mit 2 px Abstand. Disabled-Elemente dürfen nicht auslösen; Gründe bei Bedarf sichtbar erklären. Ladezustände reservieren Platz und verhindern doppelte Übermittlungen. Leere Listen enthalten eine konkrete Erklärung und, falls möglich, einen nächsten Schritt. Fehler benennen Problem und Lösung; Eingaben bleiben erhalten. Erfolgsfeedback bestätigt die tatsächlich abgeschlossene Aktion.

Dark Mode ist gleichwertig zu Light Mode. Default ist Light Mode unabhängig von der Systemeinstellung; eine explizite Nutzerauswahl für Dark Mode hat Vorrang und SHOULD persistent gespeichert werden. Kein hartkodierter Farbwert außerhalb der Token-Definitionen. Semantische Statusfarben bleiben unabhängig von der Akzentfarbe. Dichte ist standardmäßig komfortabel; kompakt ist optional und darf keine unzugänglichen Ziele erzeugen.

## 6. Barrierefreiheit und Sprache

Ziel: WCAG 2.2 AA. MUST: mindestens 4,5:1 Kontrast bei normalem Text, 3:1 bei großem Text und relevanten grafischen/interaktiven Konturen; tatsächliche Kombinationen bei Implementierung prüfen. Vollständige Tastaturbedienung, sichtbarer Fokus, semantisches HTML, sinnvolle Überschriften, programmatisch verknüpfte Labels und Fehlermeldungen, zugängliche Namen für Icons. Touch-Ziele grundsätzlich mindestens 44 × 44 px anstreben; Mindestanforderungen und Ausnahmen nach WCAG 2.2 AA beachten. Keine Information nur über Farbe. Zoom bis 200 % und Reflow bei 320 CSS-px ohne Verlust wesentlicher Inhalte; Datentabellen können separat scrollen. Sprache sachlich und direkt, konsistente Begriffe; keine unnötigen Anglizismen in einer deutschsprachigen Oberfläche.

## 7. Implementierung und Qualitätssicherung

1. `design.css` global einmal einbinden. Bei Frameworks dieselben Tokens als Theme-Quelle referenzieren.
2. Gemeinsame Komponenten für App-Shell, Sidebar, Seitenkopf, Buttons, Felder, Karten, Tabellen, Status und Dialoge erstellen; vorhandene Komponenten bevorzugt anpassen.
3. Light/Dark auf `html[data-theme="light"|"dark"]` setzen; ohne Attribut gilt Light Mode. Optionales `data-density="compact"` ist zulässig. Keine alternativen `data-accent`-Werte verwenden.
4. Keine Inline-Farben, lokalen Hexwerte, individuellen Abstände oder unnötigen Framework-Defaults in Produktkomponenten. Abweichungen fachlich begründen und zentral dokumentieren.
5. Änderungen am Designsystem gemeinsam in Markdown, CSS und Vorschau versionieren. Die Vorschau zeigt Beispielinhalte, keine Produktlogik.

### Abnahmekriterien (Definition of Done)

- [ ] Alle Seiten verwenden zentrale Tokens und wiederverwendbare Komponenten.
- [ ] Light/Dark, Desktop (1440 px), Tablet (768 px), Mobil (390 und 320 px) geprüft.
- [ ] Hover, Fokus, Disabled, Loading, Empty, Error und Success für betroffene Komponenten geprüft.
- [ ] Tastaturreihenfolge, Dialog-Fokus, mobile Navigation und Screenreader-Beschriftung geprüft.
- [ ] Text- und UI-Kontraste einschließlich Akzent- und Statusfarben geprüft.
- [ ] Kein unbeabsichtigtes horizontales Scrollen und kein Informationsverlust bei Zoom.
- [ ] Visuelle Änderungen beeinträchtigen keine fachliche Funktion oder Berechtigung.

## 8. Freigabe

Die Palette Sand & Burgundy mit Light Mode als Standard und optionalem Dark Mode wurde am 12.12.2026 ausdrücklich freigegeben. Diese Version ersetzt Version 1.0. Layout, Typografie, Komponenten und Dichte bleiben gegenüber Version 1.0 unverändert. Die ergänzenden Funktionsfarben für Hover, Kontrast und Status sind technische Festlegungen; sie verändern die freigegebenen Grundwerte nicht. Die Beispielinhalte und Navigationspunkte sind illustrativ. Das bestehende Repository wurde nicht geprüft oder geändert. Die Abnahmekriterien sind in der tatsächlichen Anwendung zu verifizieren; eine vollständige WCAG-Konformität ist damit nicht nachgewiesen.
