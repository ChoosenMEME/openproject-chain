---
description: Setzt genau einen Meilenstein aus openproject_chain_anforderungen.md um
---

1. Lies `openproject_chain_anforderungen.md`, `DESIGN.md`, `design.css` sowie den aktuellen Stand über `git status` und `git log -n 5`.
2. Identifiziere den angeforderten Meilenstein und erstelle zuerst einen konkreten Implementation Plan (betroffene Dateien, Tests, Commit-Nachricht).
3. Warte auf Freigabe des Plans, bevor du Code schreibst.
4. Setze ausschließlich diesen einen Meilenstein vollständig um.
5. Prüfe alle betroffenen UI-Komponenten gegen `DESIGN.md` und `design.css`.
6. Führe `pytest tests/unit` sowie Linter/Typecheck aus und behebe alle Fehler.
7. Erstelle einen sauberen Conventional Commit für diesen Meilenstein, fasse Änderungen und Testergebnisse im Walkthrough zusammen und stoppe danach.