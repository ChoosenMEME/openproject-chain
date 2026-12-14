"""Shared Jinja2 templating, static mounting, and design-system status helpers."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from markupsafe import Markup

from openproject_chain.schemas.api import TaskId
from openproject_chain.schemas.polls import POLL_STATUS_LABELS, POLL_TYPE_LABELS

UI_DIR = Path(__file__).resolve().parent
STATIC_DIR = UI_DIR / "static"
TEMPLATES_DIR = UI_DIR / "templates"
_markdown = MarkdownIt("commonmark", {"html": False})


def render_markdown(value: str) -> Markup:
    return Markup(_markdown.render(value or ""))


TASK_LABELS: dict[TaskId, str] = {
    "1A": "1A · LangChain Agent & @tool",
    "1B": "1B · Prompt-Pipeline & Pydantic",
    "2A": "2A · LangGraph State & Node",
    "2B": "2B · LangGraph Zyklus & Limit",
    "2C": "2C · Interrupt & Checkpointer",
}

TASK_PATHS: dict[TaskId, str] = {
    "1A": "/tasks/1a",
    "1B": "/tasks/1b",
    "2A": "/tasks/2a",
    "2B": "/tasks/2b",
    "2C": "/tasks/2c",
}

# Maps RunStatus -> (German label, .ds-status CSS variant, Outline SVG icon name)
STATUS_META: dict[str, tuple[str, str, str]] = {
    "locked": ("Gesperrt", "", "lock"),
    "ready": ("Bereit", "progress", "unlock"),
    "running": ("Läuft", "progress", "refresh"),
    "validation_error": ("Validierungsfehler", "danger", "alert"),
    "waiting_hitl": ("Wartet auf HITL", "warning", "alert"),
    "completed": ("Abgeschlossen", "success", "check"),
    "aborted": ("Abgebrochen", "danger", "x"),
}


def get_status_meta(status_value: str) -> tuple[str, str, str]:
    """Return (label, css_variant, icon_name) for a RunStatus."""
    return STATUS_META.get(status_value, (status_value, "", "alert"))


def get_templates() -> Jinja2Templates:
    """Create a configured Jinja2Templates instance for shared UI templates."""
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["TASK_LABELS"] = TASK_LABELS
    templates.env.globals["TASK_PATHS"] = TASK_PATHS
    templates.env.globals["get_status_meta"] = get_status_meta
    templates.env.globals["POLL_TYPE_LABELS"] = POLL_TYPE_LABELS
    templates.env.globals["POLL_STATUS_LABELS"] = POLL_STATUS_LABELS
    templates.env.filters["render_markdown"] = render_markdown
    return templates


def mount_ui_static(app: FastAPI) -> None:
    """Mount design.css and app.js under /static if not already mounted."""
    if any(getattr(route, "path", None) == "/static" for route in app.routes):
        return
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
