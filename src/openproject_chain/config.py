"""Configuration models for OpenProject-Chain server and client."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from openproject_chain.schemas.api import validate_openproject_base_url

DEFAULT_SCENARIO_CURRENT_DATE = date(2026, 12, 15)
DEFAULT_REMAINING_WORKDAYS = 30
DEFAULT_HOURS_PER_WORKDAY = 8.0
DEFAULT_MAX_REVISIONS = 4
DEFAULT_LOG_LEVEL = "INFO"


class ServerSettings(BaseSettings):
    """Runtime settings for the central workshop server."""

    model_config = SettingsConfigDict(
        env_file=".env.server",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    server_host: str = "0.0.0.0"
    server_port: int = Field(default=8000, ge=1, le=65535)
    instructor_username: str = "instructor"
    instructor_password_hash: str = ""
    session_secret_key: str = ""

    openproject_base_url: str = "https://your-openproject18-instance.example.com"
    openproject_mcp_path: str = "/mcp"
    mcp_server_transport: Literal["streamable_http", "sse"] = "streamable_http"
    openproject_api_key: str = ""

    scenario_current_date: date = DEFAULT_SCENARIO_CURRENT_DATE
    remaining_workdays: int = Field(default=DEFAULT_REMAINING_WORKDAYS, ge=1)
    hours_per_workday: float = Field(default=DEFAULT_HOURS_PER_WORKDAY, gt=0.0)
    max_revisions: int = Field(default=DEFAULT_MAX_REVISIONS, ge=1)
    log_level: str = DEFAULT_LOG_LEVEL

    data_dir: Path = Path("./data")
    csv_projects_path: Path = Path("./csv/projects.csv")
    csv_work_packages_path: Path = Path("./csv/work_packages.csv")

    @field_validator("openproject_base_url")
    @classmethod
    def _valid_openproject_url(cls, value: str) -> str:
        return validate_openproject_base_url(value)

    @field_validator("openproject_mcp_path")
    @classmethod
    def _ensure_leading_slash(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("/"):
            return f"/{cleaned}"
        return cleaned

    @property
    def openproject_mcp_url(self) -> str:
        """Return the full OpenProject 18 MCP endpoint URL."""
        base = self.openproject_base_url.rstrip("/")
        return f"{base}{self.openproject_mcp_path}"

    @property
    def server_db_path(self) -> Path:
        """Path to the central workshop server SQLite database."""
        return self.data_dir / "server.sqlite"


class ClientSettings(BaseSettings):
    """Runtime settings for the local participant client."""

    model_config = SettingsConfigDict(
        env_file=".env.client",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    workshop_server_url: str = "https://dswvi.dynv6.net"
    client_ui_port: int = Field(default=8080, ge=1, le=65535)

    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o"
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    llm_structured_output_method: str = "json_schema"
    openproject_api_key: str = ""
    task_timeout_sec: float = Field(default=300.0, ge=10.0)
    log_level: str = DEFAULT_LOG_LEVEL

    data_dir: Path = Path("./data")
    csv_projects_path: Path = Path("./csv/projects.csv")
    csv_work_packages_path: Path = Path("./csv/work_packages.csv")
    workspace_dir: Path = Path("./workspace")

    @property
    def session_file_path(self) -> Path:
        """Path to persisted client session."""
        return self.data_dir / "client_session.json"

    @property
    def state_cache_path(self) -> Path:
        """Path to offline fallback cache of unlocked tasks and bootstrap config."""
        return self.data_dir / "client_state_cache.json"

    @property
    def checkpoints_db_path(self) -> Path:
        """Path to LangGraph SQLite checkpointer database."""
        return self.data_dir / "checkpoints.sqlite"

    @property
    def side_effects_db_path(self) -> Path:
        """Path to local side-effect audit log database."""
        return self.data_dir / "side_effects.sqlite"

    @property
    def runs_dir(self) -> Path:
        """Directory for saved workflow run artifacts."""
        return self.data_dir / "runs"


def get_server_settings() -> ServerSettings:
    """Load server settings from environment and .env.server."""
    return ServerSettings()


def get_client_settings() -> ClientSettings:
    """Load client settings from environment and .env.client."""
    return ClientSettings()
