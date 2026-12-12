# OpenProject-Chain Projektregeln

- Verbindliche Gesamtspezifikation: `openproject_chain_anforderungen.md`.
- Verbindliches UI-Designsystem: `DESIGN.md` und `design.css` (Sand & Burgundy, Light Mode als Standard, optionaler Dark Mode über `data-theme="dark"`, `.ds-*`-Klassen, keine fremden CSS-Frameworks wie Tailwind oder Bootstrap, keine Inline-Farben).
- Arbeite strikt nach dem 9-Schritte-Meilensteinplan in `openproject_chain_anforderungen.md`.
- Bearbeite pro Auftrag immer nur genau den angeforderten Meilenstein.
- Führe vor jedem Commit alle passenden Unit-Tests (`pytest tests/unit`) sowie Linter und Typechecks aus.
- Erstelle am Ende jedes Meilensteins genau einen sauberen Conventional Commit und stoppe danach zur Prüfung.
- Niemals reale API-Keys, Passwörter oder `.env`-Dateien committen.