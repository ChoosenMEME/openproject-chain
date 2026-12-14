"""Unit tests validating GitHub Actions CI and GHCR publish workflows."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

WORKFLOWS_DIR = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _load_workflow(filename: str) -> dict[Any, Any]:
    path = WORKFLOWS_DIR / filename
    assert path.is_file(), f"Missing workflow file: {path}"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _get_triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict)
    return {str(k): v for k, v in triggers.items()}


def test_ci_workflow_structure() -> None:
    wf = _load_workflow("ci.yml")
    triggers = _get_triggers(wf)

    assert "push" in triggers
    assert "pull_request" in triggers
    assert triggers["pull_request"]["branches"] == ["main"]
    assert wf["permissions"] == {"contents": "read"}

    jobs = wf["jobs"]
    assert set(jobs) == {"lint", "unit-tests", "docker-build-check"}
    for job in jobs.values():
        uses_list = [str(step.get("uses", "")) for step in job["steps"]]
        assert "actions/checkout@v6" in uses_list
    for name in ("lint", "unit-tests"):
        uses_list = [str(step.get("uses", "")) for step in jobs[name]["steps"]]
        assert "astral-sh/setup-uv@v7" in uses_list

    lint_runs = [step["run"] for step in jobs["lint"]["steps"] if "run" in step]
    assert "uv run ruff check ." in lint_runs
    assert "uv run ruff format --check ." in lint_runs
    assert "uv run mypy src tests" in lint_runs

    unit_runs = [step["run"] for step in jobs["unit-tests"]["steps"] if "run" in step]
    assert "uv run pytest tests/unit --cov=openproject_chain --cov-report=term-missing" in unit_runs

    docker_job = jobs["docker-build-check"]
    assert docker_job["strategy"]["matrix"]["target"] == ["server", "client"]
    docker_uses = [str(step.get("uses", "")) for step in docker_job["steps"]]
    assert "docker/setup-buildx-action@v4" in docker_uses
    assert "docker/build-push-action@v7" in docker_uses
    build_step = next(
        step
        for step in docker_job["steps"]
        if str(step.get("uses", "")).startswith("docker/build-push-action@")
    )
    assert build_step["with"]["file"] == "docker/Dockerfile"
    assert build_step["with"]["push"] is False


def test_docker_publish_workflow_structure() -> None:
    wf = _load_workflow("docker-publish.yml")
    triggers = _get_triggers(wf)

    assert "push" in triggers
    assert triggers["push"]["branches"] == ["main"]
    assert triggers["push"]["tags"] == ["v*.*.*"]
    assert "workflow_dispatch" in triggers
    assert wf["permissions"] == {"contents": "read", "packages": "write"}
    assert wf["env"]["REGISTRY"] == "ghcr.io"

    publish_job = wf["jobs"]["publish"]
    assert publish_job["strategy"]["matrix"]["include"] == [
        {"target": "server", "image_name": "openproject-chain-server"},
        {"target": "client", "image_name": "openproject-chain-client"},
    ]

    steps = publish_job["steps"]
    uses_list = [str(step.get("uses", "")) for step in steps]
    assert "actions/checkout@v6" in uses_list
    assert "docker/setup-qemu-action@v4" in uses_list
    assert "docker/setup-buildx-action@v4" in uses_list
    assert "docker/login-action@v4" in uses_list
    assert "docker/metadata-action@v6" in uses_list
    assert "docker/build-push-action@v7" in uses_list

    meta_step = next(
        step for step in steps if str(step.get("uses", "")).startswith("docker/metadata-action@")
    )
    tags_cfg = meta_step["with"]["tags"]
    assert "type=raw,value=latest,enable={{is_default_branch}}" in tags_cfg
    assert "type=sha,prefix=sha-" in tags_cfg
    assert "type=semver,pattern=v{{version}}" in tags_cfg
    assert "type=semver,pattern={{major}}.{{minor}}" in tags_cfg

    build_step = next(
        step for step in steps if str(step.get("uses", "")).startswith("docker/build-push-action@")
    )
    assert build_step["with"]["file"] == "docker/Dockerfile"
    assert build_step["with"]["platforms"] == "linux/amd64,linux/arm64"
    assert build_step["with"]["push"] is True
