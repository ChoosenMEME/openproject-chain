"""Unit tests for Task 1B LCEL feedback chain and 1A vs 1B comparison."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import Runnable, RunnableLambda, RunnableSequence

from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.schemas.feedback import ChangeProposal, FeedbackAnalysisResult
from openproject_chain.workflows.task1a_mcp_agent import Task1AResult, TokenUsage
from openproject_chain.workflows.task1b_feedback_chain import (
    Task1BResult,
    build_feedback_chain,
    compare_task1a_task1b,
    run_task1b,
)


@dataclass
class _FakeTextContent:
    text: str


@dataclass
class _FakeCallToolResult:
    content: list[_FakeTextContent]
    isError: bool = False
    structuredContent: Any = None


class _FakeMCPSession:
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> _FakeCallToolResult:
        if name == "list_statuses":
            payload: dict[str, Any] = {
                "_embedded": {
                    "elements": [
                        {"id": 1, "name": "New", "isClosed": False},
                        {"id": 3, "name": "Closed", "isClosed": True},
                    ]
                }
            }
        elif name == "search_work_packages":
            payload = {
                "total": 2,
                "_embedded": {
                    "elements": [
                        {
                            "id": 103,
                            "subject": "[WP-03] Exposé erstellen",
                            "estimatedTime": "PT40H",
                            "_embedded": {"status": {"name": "Closed", "isClosed": True}},
                        },
                        {
                            "id": 104,
                            "subject": "[WP-04] Literaturanalyse",
                            "estimatedTime": "PT40H",
                            "_embedded": {"status": {"name": "In progress", "isClosed": False}},
                        },
                    ]
                },
            }
        elif name == "list_work_package_relations":
            payload = {"_embedded": {"elements": []}}
        elif name == "list_work_package_comments":
            if arguments["work_package_id"] == 103:
                payload = {
                    "_embedded": {
                        "elements": [{"id": 1, "comment": {"raw": "Forschungsfrage eingrenzen"}}]
                    }
                }
            else:
                payload = {
                    "_embedded": {"elements": [{"id": 2, "comment": {"raw": "EU AI Act (+1 AT)"}}]}
                }
        else:
            payload = {}
        return _FakeCallToolResult(content=[_FakeTextContent(text=json.dumps(payload))])


async def test_run_task1b_lcel_sequence_and_closed_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLIENT_DATA_DIR", str(tmp_path))
    settings = ClientSettings()

    fake_session = _FakeMCPSession()

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_FakeMCPSession]:
        yield fake_session

    mcp_client = OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "tok",
        assigned_project_id=42,
        session_factory=_factory,
    )

    fake_structured_llm: Runnable[Any, FeedbackAnalysisResult] = RunnableLambda(
        lambda _prompt: FeedbackAnalysisResult(
            summary="Kommentare ausgewertet.",
            proposals=[
                ChangeProposal(
                    action="update",
                    target_work_package_id=103,  # Closed -> TARGET_ALREADY_CLOSED warning
                    target_work_package_title="WP-03 Exposé",
                    source_comment_id=1,
                    source_comment_excerpt="Forschungsfrage eingrenzen",
                    change_description="Forschungsfrage nachziehen",
                    estimated_effort_hours=4.0,
                ),
                ChangeProposal(
                    action="update",
                    target_work_package_id=104,
                    target_work_package_title="WP-04 Literaturanalyse",
                    source_comment_id=2,
                    source_comment_excerpt="EU AI Act",
                    change_description="EU AI Act ergaenzen",
                    estimated_effort_hours=8.0,
                ),
            ],
        )
    )

    chain = build_feedback_chain(lambda _p: fake_session, fake_structured_llm)  # type: ignore[arg-type, return-value]
    assert isinstance(chain, RunnableSequence)

    result = await run_task1b(mcp_client, 42, settings, structured_llm=fake_structured_llm)
    assert isinstance(result, Task1BResult)
    assert result.validation_report.is_valid is True
    assert [i.code for i in result.validation_report.issues] == ["TARGET_ALREADY_CLOSED"]
    assert result.artifact_path is not None
    assert Path(result.artifact_path).is_file()

    res_1a = Task1AResult(
        project_id=42,
        model="gpt-4o",
        raw_text="Freitext Ergebnis",
        token_usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        duration_sec=1.2,
        created_at="2026-12-12T12:00:00Z",
    )
    comp = compare_task1a_task1b(res_1a, result)
    assert comp.task1b_proposal_count == 2
    assert comp.task1b_actions_breakdown["update"] == 2
    assert comp.task1b_warning_count == 1
    assert comp.task1b_error_count == 0
