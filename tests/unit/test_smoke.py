"""Smoke tests for package imports, FastAPI health endpoints, and CLI."""

from __future__ import annotations

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from openproject_chain import __version__
from openproject_chain.cli import app as cli_app
from openproject_chain.client_web.app import app as client_app
from openproject_chain.server.app import app as server_app


def test_server_health_endpoint() -> None:
    client = TestClient(server_app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "server",
        "version": __version__,
    }


def test_client_health_endpoint() -> None:
    client = TestClient(client_app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "client",
        "version": __version__,
    }


def test_cli_version_command() -> None:
    runner = CliRunner()
    result = runner.invoke(cli_app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout
