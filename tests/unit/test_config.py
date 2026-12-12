"""Unit tests for configuration models, env examples, and design system assets."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from openproject_chain.config import (
    DEFAULT_HOURS_PER_WORKDAY,
    DEFAULT_LOG_LEVEL,
    DEFAULT_MAX_REVISIONS,
    DEFAULT_REMAINING_WORKDAYS,
    DEFAULT_SCENARIO_CURRENT_DATE,
    ClientSettings,
    ServerSettings,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _parse_env_keys(env_file: Path) -> set[str]:
    keys: set[str] = set()
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, _ = line.partition("=")
        keys.add(key.strip())
    return keys


def test_server_settings_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = ServerSettings()
    assert settings.server_port == 8000
    assert settings.scenario_current_date == DEFAULT_SCENARIO_CURRENT_DATE
    assert settings.remaining_workdays == DEFAULT_REMAINING_WORKDAYS
    assert settings.hours_per_workday == DEFAULT_HOURS_PER_WORKDAY
    assert settings.max_revisions == DEFAULT_MAX_REVISIONS
    assert settings.log_level == DEFAULT_LOG_LEVEL
    assert settings.mcp_server_transport == "streamable_http"
    assert settings.data_dir == Path("./data")
    assert settings.server_db_path == Path("./data/server.sqlite")


def test_server_settings_env_overrides_and_mcp_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SERVER_PORT", "9001")
    monkeypatch.setenv("OPENPROJECT_BASE_URL", "https://op.example.org/")
    monkeypatch.setenv("OPENPROJECT_MCP_PATH", "custom-mcp")
    monkeypatch.setenv("OPENPROJECT_API_KEY", "admin-secret")
    monkeypatch.setenv("SCENARIO_CURRENT_DATE", "2026-12-01")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "srvdata"))

    settings = ServerSettings()
    assert settings.server_port == 9001
    assert settings.openproject_mcp_path == "/custom-mcp"
    assert settings.openproject_mcp_url == "https://op.example.org/custom-mcp"
    assert settings.openproject_api_key == "admin-secret"
    assert settings.scenario_current_date == date(2026, 12, 1)
    assert settings.server_db_path == tmp_path / "srvdata" / "server.sqlite"


@pytest.mark.parametrize(
    ("env_key", "env_value"),
    [
        ("SERVER_PORT", "0"),
        ("SERVER_PORT", "70000"),
        ("REMAINING_WORKDAYS", "0"),
        ("HOURS_PER_WORKDAY", "-1.0"),
        ("MAX_REVISIONS", "0"),
        ("MCP_SERVER_TRANSPORT", "grpc"),
    ],
)
def test_server_settings_validation_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_key: str, env_value: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(env_key, env_value)
    with pytest.raises(ValidationError):
        ServerSettings()


def test_client_settings_defaults_and_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    default_settings = ClientSettings()
    assert default_settings.data_dir == Path("./data")
    assert default_settings.log_level == DEFAULT_LOG_LEVEL
    assert default_settings.session_file_path == Path("./data/client_session.json")

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CLIENT_UI_PORT", "8088")
    monkeypatch.setenv("LLM_MODEL", "gpt-4.1")
    monkeypatch.setenv("OPENPROJECT_API_KEY", "personal-key")

    settings = ClientSettings()
    assert settings.client_ui_port == 8088
    assert settings.llm_model == "gpt-4.1"
    assert settings.openproject_api_key == "personal-key"
    assert settings.session_file_path == tmp_path / "client_session.json"
    assert settings.state_cache_path == tmp_path / "client_state_cache.json"
    assert settings.checkpoints_db_path == tmp_path / "checkpoints.sqlite"
    assert settings.side_effects_db_path == tmp_path / "side_effects.sqlite"
    assert settings.runs_dir == tmp_path / "runs"


@pytest.mark.parametrize(
    ("env_key", "env_value"),
    [
        ("CLIENT_UI_PORT", "0"),
        ("CLIENT_UI_PORT", "65536"),
        ("LLM_TEMPERATURE", "-0.1"),
        ("LLM_TEMPERATURE", "2.5"),
    ],
)
def test_client_settings_validation_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_key: str, env_value: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(env_key, env_value)
    with pytest.raises(ValidationError):
        ClientSettings()


def test_env_examples_minimal_and_clean() -> None:
    server_raw = (REPO_ROOT / ".env.server.example").read_text(encoding="utf-8")
    server_keys = _parse_env_keys(REPO_ROOT / ".env.server.example")
    assert server_keys == {
        "OPENPROJECT_BASE_URL",
        "OPENPROJECT_API_KEY",
        "INSTRUCTOR_USERNAME",
        "INSTRUCTOR_PASSWORD_HASH",
        "SESSION_SECRET_KEY",
    }

    client_raw = (REPO_ROOT / ".env.client.example").read_text(encoding="utf-8")
    client_keys = _parse_env_keys(REPO_ROOT / ".env.client.example")
    assert client_keys == {
        "WORKSHOP_SERVER_URL",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
    }

    obsolete = (
        "PROJECT_ASSIGNMENT_MODE",
        "AUTO_SEED_STAGE_1_ON_REGISTER",
        "OPENPROJECT_ADMIN_API_KEY",
        "OPENPROJECT_CLIENT_API_KEY",
        "SERVER_DB_PATH",
        "CLIENT_DATA_DIR",
        "SERVER_PUBLIC_URL",
        "HOURS_PER_WORKDAY",
        "MAX_REVISIONS",
        "CLIENT_UI_PORT",
        "LOG_LEVEL",
    )
    for key in obsolete:
        assert key not in server_raw
        assert key not in client_raw


def test_design_system_assets_exist_and_match() -> None:
    design_md = REPO_ROOT / "design" / "DESIGN.md"
    design_css = REPO_ROOT / "design" / "design.css"
    packaged_css = REPO_ROOT / "src" / "openproject_chain" / "ui" / "static" / "design.css"

    assert design_md.is_file()
    assert design_css.is_file()
    assert packaged_css.is_file()
    assert packaged_css.read_bytes() == design_css.read_bytes()
