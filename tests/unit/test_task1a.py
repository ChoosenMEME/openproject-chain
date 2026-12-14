"""Unit tests for Task 1A autonomous MCP agent (no LangChain, strict read-only allowlist)."""

from __future__ import annotations

import ast
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.workflows.task1a_mcp_agent import (
    filter_read_only_openai_tools,
    is_read_only_mcp_tool,
    run_task1a,
)


@dataclass
class _FakeTool:
    name: str
    description: str
    inputSchema: dict[str, Any]


@dataclass
class _FakeListToolsResult:
    tools: list[_FakeTool]


@dataclass
class _FakeTextContent:
    text: str


@dataclass
class _FakeCallToolResult:
    content: list[_FakeTextContent]
    isError: bool = False
    structuredContent: Any = None


class _FakeSession:
    def __init__(self, tools: list[_FakeTool]) -> None:
        self._tools = tools
        self.called_tools: list[str] = []
        self.called_arguments: list[dict[str, Any]] = []

    async def list_tools(self) -> _FakeListToolsResult:
        return _FakeListToolsResult(tools=self._tools)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> _FakeCallToolResult:
        self.called_tools.append(name)
        self.called_arguments.append(arguments)
        payload = {"tool": name, "args": arguments, "items": [{"id": 104, "subject": "WP-04"}]}
        return _FakeCallToolResult(content=[_FakeTextContent(text=json.dumps(payload))])


@dataclass
class _FakeUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass
class _FakeFn:
    name: str
    arguments: str


@dataclass
class _FakeToolCall:
    id: str
    function: _FakeFn


@dataclass
class _FakeMessage:
    content: str | None
    tool_calls: list[_FakeToolCall] | None = None


@dataclass
class _FakeChoice:
    message: _FakeMessage


@dataclass
class _FakeCompletion:
    choices: list[_FakeChoice]
    usage: _FakeUsage


class _FakeOpenAIClient:
    def __init__(self, responses: list[_FakeCompletion]) -> None:
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.chat = self
        self.completions = self

    def create(self, **kwargs: Any) -> _FakeCompletion:
        self.requests.append(kwargs)
        return self._responses.pop(0)


def test_task1a_has_zero_langchain_or_langgraph_imports() -> None:
    src_path = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "openproject_chain"
        / "workflows"
        / "task1a_mcp_agent.py"
    )
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)

    assert not any(
        mod.startswith(("langchain", "langgraph", "openproject_chain.clients.llm_factory"))
        for mod in imported_modules
    )


def test_task1a_read_only_allowlist_blocks_write_tools() -> None:
    assert is_read_only_mcp_tool("search_work_packages") is True
    assert is_read_only_mcp_tool("list_work_package_comments") is True
    assert is_read_only_mcp_tool("get_work_package_form") is True

    for forbidden in (
        "create_work_package",
        "update_work_package",
        "delete_work_package_relation",
        "remove_work_package_relation",
        "create_work_package_comment",
    ):
        assert is_read_only_mcp_tool(forbidden) is False

    openai_tools = [
        {"type": "function", "function": {"name": "search_work_packages", "parameters": {}}},
        {"type": "function", "function": {"name": "create_work_package", "parameters": {}}},
        {"type": "function", "function": {"name": "update_work_package", "parameters": {}}},
        {
            "type": "function",
            "function": {"name": "delete_work_package_relation", "parameters": {}},
        },
        {"type": "function", "function": {"name": "list_statuses", "parameters": {}}},
    ]
    filtered = filter_read_only_openai_tools(openai_tools)
    assert [t["function"]["name"] for t in filtered] == ["search_work_packages", "list_statuses"]


async def test_run_task1a_tool_loop_blocks_rogue_write_and_saves_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    settings = ClientSettings()

    tools = [
        _FakeTool(
            name="search_work_packages", description="Search", inputSchema={"type": "object"}
        ),
        _FakeTool(name="create_work_package", description="Write", inputSchema={"type": "object"}),
        _FakeTool(name="update_work_package", description="Write", inputSchema={"type": "object"}),
        _FakeTool(
            name="delete_work_package_relation", description="Write", inputSchema={"type": "object"}
        ),
    ]
    fake_session = _FakeSession(tools)

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_FakeSession]:
        yield fake_session

    mcp_client = OpenProjectMCPClient(
        "https://op.example.com/mcp",
        "tok",
        assigned_project_id=42,
        session_factory=_factory,
    )

    fake_openai = _FakeOpenAIClient(
        responses=[
            _FakeCompletion(
                choices=[
                    _FakeChoice(
                        message=_FakeMessage(
                            content=None,
                            tool_calls=[
                                _FakeToolCall(
                                    id="tc-1",
                                    function=_FakeFn(
                                        name="search_work_packages",
                                        arguments=(
                                            '{"project_id": 42, '
                                            '"filters": [{"subject": "Bachelorarbeit"}]}'
                                        ),
                                    ),
                                ),
                                _FakeToolCall(
                                    id="tc-2",
                                    function=_FakeFn(
                                        name="create_work_package",
                                        arguments='{"subject": "Should be blocked"}',
                                    ),
                                ),
                            ],
                        )
                    )
                ],
                usage=_FakeUsage(prompt_tokens=100, completion_tokens=25, total_tokens=125),
            ),
            _FakeCompletion(
                choices=[
                    _FakeChoice(
                        message=_FakeMessage(
                            content="Zusammenfassung: WP-04 benoetigt EU AI Act Ergaenzung.",
                            tool_calls=None,
                        )
                    )
                ],
                usage=_FakeUsage(prompt_tokens=150, completion_tokens=40, total_tokens=190),
            ),
        ]
    )

    result = await run_task1a(mcp_client, 42, settings, openai_client=fake_openai)

    # Only read-only tools were exposed to OpenAI
    exposed_names = [t["function"]["name"] for t in fake_openai.requests[0]["tools"]]
    assert exposed_names == ["search_work_packages"]

    # Rogue write call was NEVER dispatched to MCP
    assert fake_session.called_tools == ["search_work_packages"]
    assert fake_session.called_arguments[0] == {
        "project_id": 42,
        "expanded": True,
        "page_size": 100,
        "offset": 1,
    }
    assert result.tool_calls_log[0].arguments == {"project_id": 42}
    assert len(result.tool_calls_log) == 2
    assert result.tool_calls_log[1].error is not None
    assert "Blocked non-read-only tool" in result.tool_calls_log[1].error

    assert result.token_usage.total_tokens == 315
    assert "EU AI Act" in result.raw_text
    assert result.artifact_path is not None
    artifact_data = json.loads(Path(result.artifact_path).read_text(encoding="utf-8"))
    assert "raw_text" in artifact_data
    assert "tool_calls_log" in artifact_data
    assert "token_usage" in artifact_data
    assert "duration_sec" in artifact_data


@pytest.mark.asyncio
async def test_scoped_agent_overrides_project_and_blocks_foreign_comments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = [
        _FakeTool(
            name="search_work_packages", description="Search", inputSchema={"type": "object"}
        ),
        _FakeTool(
            name="list_work_package_comments",
            description="Comments",
            inputSchema={"type": "object"},
        ),
    ]
    session = _FakeSession(tools)

    @asynccontextmanager
    async def factory() -> AsyncIterator[_FakeSession]:
        yield session

    mcp = OpenProjectMCPClient(
        "https://op.example.com/mcp", "tok", assigned_project_id=42, session_factory=factory
    )

    async def known_packages(_project_id: int) -> list[dict[str, int]]:
        return [{"id": 104}]

    monkeypatch.setattr(mcp, "search_work_packages", known_packages)
    llm = _FakeOpenAIClient(
        [
            _FakeCompletion(
                choices=[
                    _FakeChoice(
                        message=_FakeMessage(
                            content=None,
                            tool_calls=[
                                _FakeToolCall(
                                    id="search",
                                    function=_FakeFn(
                                        name="search_work_packages", arguments='{"project_id": 99}'
                                    ),
                                ),
                                _FakeToolCall(
                                    id="comments",
                                    function=_FakeFn(
                                        name="list_work_package_comments",
                                        arguments='{"work_package_id": 999}',
                                    ),
                                ),
                            ],
                        )
                    )
                ],
                usage=_FakeUsage(1, 1, 2),
            ),
            _FakeCompletion(
                choices=[_FakeChoice(message=_FakeMessage(content="Fertig"))],
                usage=_FakeUsage(1, 1, 2),
            ),
        ]
    )
    settings = ClientSettings(_env_file=None, data_dir=tmp_path)  # type: ignore[call-arg]
    result = await run_task1a(
        mcp,
        42,
        settings,
        openai_client=llm,
        allowed_tool_names={"search_work_packages", "list_work_package_comments"},
        save_artifact=False,
    )
    assert result.tool_calls_log[0].arguments["project_id"] == 42
    assert session.called_tools == []
    error = result.tool_calls_log[1].error
    assert error is not None and "zugewiesenen Projekt" in error
