"""Shared run artifact persistence and OpenProject target resolution for CLI/UI."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel

from openproject_chain.clients.openproject_mcp import AuthScheme, MCPTransport
from openproject_chain.config import (
    DEFAULT_HOURS_PER_WORKDAY,
    DEFAULT_REMAINING_WORKDAYS,
    DEFAULT_SCENARIO_CURRENT_DATE,
    ClientSettings,
)


class ResolvedOpenProjectTarget(BaseModel):
    """Resolved OpenProject 18 and scenario parameters for workflow execution."""

    mcp_url: str
    api_key: str
    project_id: int | str
    project_name: str = ""
    transport: MCPTransport = "streamable_http"
    auth_scheme: AuthScheme = "bearer"
    current_date: date = DEFAULT_SCENARIO_CURRENT_DATE
    remaining_workdays: int = DEFAULT_REMAINING_WORKDAYS
    hours_per_workday: float = DEFAULT_HOURS_PER_WORKDAY


def _load_session_file(session_path: Path) -> dict[str, Any]:
    if not session_path.is_file():
        return {}
    raw = json.loads(session_path.read_text(encoding="utf-8"))
    return dict(raw) if isinstance(raw, dict) else {}


def _parse_project_id(raw_value: int | str | None) -> int | str | None:
    if raw_value is None:
        return None
    if isinstance(raw_value, int):
        return raw_value
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    return int(cleaned) if cleaned.isdigit() else cleaned


def resolve_openproject_target(
    client_settings: ClientSettings,
    *,
    project_id: str | None = None,
    mcp_url: str | None = None,
    api_key: str | None = None,
    transport: MCPTransport | None = None,
    auth_scheme: AuthScheme = "bearer",
    current_date: date | None = None,
) -> ResolvedOpenProjectTarget:
    """Resolve OpenProject connection with priority: CLI flags > local session > Env."""
    session = _load_session_file(client_settings.session_file_path)
    from openproject_chain.client_web.session_store import ClientSessionStore

    local_session = ClientSessionStore(client_settings).load_session()
    op_session_raw = session.get("openproject")
    op_session: dict[str, Any] = op_session_raw if isinstance(op_session_raw, dict) else {}
    sc_session_raw = session.get("scenario")
    sc_session: dict[str, Any] = sc_session_raw if isinstance(sc_session_raw, dict) else {}

    env_mcp_url = os.environ.get("OPENPROJECT_MCP_URL", "").strip()
    if not env_mcp_url:
        env_base = os.environ.get("OPENPROJECT_BASE_URL", "").strip().rstrip("/")
        env_path = os.environ.get("OPENPROJECT_MCP_PATH", "/mcp").strip() or "/mcp"
        if not env_path.startswith("/"):
            env_path = f"/{env_path}"
        if env_base:
            env_mcp_url = f"{env_base}{env_path}"

    resolved_mcp_url = (
        (mcp_url or "").strip() or str(op_session.get("mcp_url") or "").strip() or env_mcp_url
    )
    if not resolved_mcp_url:
        raise ValueError(
            "OpenProject MCP URL is missing. Pass --mcp-url, register a client session, "
            "or set OPENPROJECT_BASE_URL / OPENPROJECT_MCP_URL."
        )

    env_api_key = (
        os.environ.get("OPENPROJECT_API_KEY", "").strip()
        or client_settings.openproject_api_key.strip()
    )
    resolved_api_key = (
        (api_key or "").strip()
        or (local_session.openproject_api_key.strip() if local_session else "")
        or str(op_session.get("api_key") or "").strip()
        or env_api_key
    )
    if not resolved_api_key:
        raise ValueError(
            "OpenProject API key is missing. Pass --api-key, save it in client_session.json, "
            "or set OPENPROJECT_API_KEY."
        )

    resolved_project_id = (
        _parse_project_id(project_id)
        or _parse_project_id(op_session.get("project_id"))
        or _parse_project_id(os.environ.get("OPENPROJECT_PROJECT_ID"))
    )
    if resolved_project_id is None:
        raise ValueError(
            "OpenProject project_id is missing. Pass --project-id, register a client session, "
            "or set OPENPROJECT_PROJECT_ID."
        )

    raw_transport = (
        transport
        or op_session.get("mcp_transport")
        or os.environ.get("MCP_SERVER_TRANSPORT")
        or "streamable_http"
    )
    if raw_transport not in {"streamable_http", "sse"}:
        raise ValueError(f"Unsupported MCP transport: {raw_transport!r}")
    resolved_transport = cast(MCPTransport, raw_transport)

    raw_date = (
        current_date
        or sc_session.get("current_date")
        or os.environ.get("SCENARIO_CURRENT_DATE")
        or DEFAULT_SCENARIO_CURRENT_DATE
    )
    resolved_date = (
        raw_date if isinstance(raw_date, date) else date.fromisoformat(str(raw_date).strip())
    )

    remaining_workdays = int(sc_session.get("remaining_workdays") or DEFAULT_REMAINING_WORKDAYS)
    hours_per_workday = float(sc_session.get("hours_per_workday") or DEFAULT_HOURS_PER_WORKDAY)
    project_name = str(op_session.get("project_name") or "")

    return ResolvedOpenProjectTarget(
        mcp_url=resolved_mcp_url,
        api_key=resolved_api_key,
        project_id=resolved_project_id,
        project_name=project_name,
        transport=resolved_transport,
        auth_scheme=auth_scheme,
        current_date=resolved_date,
        remaining_workdays=remaining_workdays,
        hours_per_workday=hours_per_workday,
    )


def save_run_artifact(
    runs_dir: Path,
    prefix: str,
    payload: BaseModel | dict[str, Any],
) -> Path:
    """Persist a workflow run artifact as timestamped JSON under runs_dir."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    artifact_path = runs_dir / f"{prefix}_{timestamp}.json"
    if isinstance(payload, BaseModel):
        serialized = payload.model_dump_json(indent=2)
    else:
        serialized = json.dumps(payload, indent=2, ensure_ascii=False, default=str)
    artifact_path.write_text(serialized, encoding="utf-8")
    return artifact_path


def load_latest_artifact(runs_dir: Path, prefix: str) -> Path | None:
    """Return the newest JSON artifact path matching <prefix>_*.json, or None."""
    if not runs_dir.is_dir():
        return None
    candidates = sorted(runs_dir.glob(f"{prefix}_*.json"), reverse=True)
    return candidates[0] if candidates else None
