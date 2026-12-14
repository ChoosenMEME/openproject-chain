"""Task 1A: Autonomous OpenProject-18 MCP agent loop without LangChain or LangGraph."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any, Literal

from openai import OpenAI
from pydantic import BaseModel, Field

from openproject_chain.clients.openproject_mcp import OpenProjectMCPClient
from openproject_chain.config import ClientSettings
from openproject_chain.workflows.artifacts import save_run_artifact

READ_ONLY_TOOL_PREFIXES: tuple[str, ...] = ("search_", "list_", "get_")

TASK1A_SYSTEM_PROMPT = (
    "Du bist ein präziser Projektmanagement-Assistent. Analysiere das zugewiesene "
    "OpenProject-Projekt ausschließlich mit den bereitgestellten Lese-Tools. "
    "Rufe zuerst alle Arbeitspakete des Projekts ohne Titel- oder Textfilter ab. "
    "Das individuelle Thema steht möglicherweise nur im Projektnamen oder in Beschreibungen. "
    "Nutze für Kommentare ausschließlich IDs aus der abgerufenen Paketliste. "
    "Lies alle Arbeitspakete und Betreuerkommentare vollständig aus, fasse den aktuellen "
    "Projektstand zusammen und benenne konkret, welche Änderungen erforderlich sind."
)


def is_read_only_mcp_tool(tool_name: str) -> bool:
    """Strict allowlist: only search_*, list_*, and get_* tools are permitted in Task 1A."""
    return tool_name.strip().lower().startswith(READ_ONLY_TOOL_PREFIXES)


def filter_read_only_openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter OpenAI tool definitions to strictly read-only MCP tools."""
    filtered: list[dict[str, Any]] = []
    for tool in tools:
        fn = tool.get("function")
        if isinstance(fn, dict):
            name = str(fn.get("name") or "")
            if is_read_only_mcp_tool(name):
                filtered.append(tool)
    return filtered


class ToolCallLogEntry(BaseModel):
    """Single logged MCP tool invocation during Task 1A."""

    iteration: int
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_preview: str = ""
    result_data: Any | None = None
    error: str | None = None
    duration_sec: float = 0.0


class TokenUsage(BaseModel):
    """Aggregated OpenAI token consumption across all agent iterations."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class Task1AResult(BaseModel):
    """Structured output and persisted artifact schema for Task 1A."""

    task_id: Literal["1A"] = "1A"
    project_id: int | str
    model: str
    raw_text: str
    tool_calls_log: list[ToolCallLogEntry] = Field(default_factory=list)
    available_tools: list[str] = Field(default_factory=list)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    iterations: int = 0
    duration_sec: float = 0.0
    created_at: str
    artifact_path: str | None = None


def _build_openai_client(settings: ClientSettings) -> OpenAI:
    api_key = settings.llm_api_key.strip()
    if not api_key or api_key == "your_llm_api_key":
        raise ValueError("LLM_API_KEY is not configured. Set a valid API key in .env.client.")
    return OpenAI(api_key=api_key, base_url=settings.llm_base_url)


def _accumulate_usage(usage_acc: TokenUsage, response: Any) -> None:
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    usage_acc.prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
    usage_acc.completion_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
    usage_acc.total_tokens += int(getattr(usage, "total_tokens", 0) or 0)


async def run_task1a(
    mcp_client: OpenProjectMCPClient,
    project_id: int | str,
    client_settings: ClientSettings,
    *,
    openai_client: Any | None = None,
    max_iterations: int = 10,
    save_artifact: bool = True,
    prompt: str | None = None,
    allowed_tool_names: set[str] | None = None,
) -> Task1AResult:
    """Run the autonomous OpenAI + MCP tool-calling loop without LangChain."""
    if max_iterations < 1:
        raise ValueError("max_iterations must be >= 1.")

    started = time.perf_counter()
    llm = openai_client if openai_client is not None else _build_openai_client(client_settings)

    all_tools = await mcp_client.tools_as_openai_functions()
    read_only_tools = filter_read_only_openai_tools(all_tools)
    if allowed_tool_names is not None:
        read_only_tools = [
            tool for tool in read_only_tools if tool["function"]["name"] in allowed_tool_names
        ]

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": TASK1A_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Analysiere ausschließlich das OpenProject-Projekt mit der ID {project_id!r}. "
                + (
                    prompt
                    or "Lies alle Arbeitspakete und Kommentare und fasse den Projektstand zusammen."
                )
            ),
        },
    ]

    tool_calls_log: list[ToolCallLogEntry] = []
    usage_acc = TokenUsage()
    raw_text = ""
    iterations_used = 0
    known_work_packages: list[dict[str, Any]] | None = None

    for iteration in range(1, max_iterations + 1):
        iterations_used = iteration
        kwargs: dict[str, Any] = {
            "model": client_settings.llm_model,
            "temperature": client_settings.llm_temperature,
            "messages": messages,
        }
        if read_only_tools:
            kwargs["tools"] = read_only_tools

        response = llm.chat.completions.create(**kwargs)
        _accumulate_usage(usage_acc, response)
        message = response.choices[0].message
        tool_calls = list(getattr(message, "tool_calls", None) or [])

        if not tool_calls:
            raw_text = str(getattr(message, "content", None) or "").strip()
            break

        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": getattr(message, "content", None) or "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in tool_calls
            ],
        }
        messages.append(assistant_msg)

        for tc in tool_calls:
            tool_name = str(tc.function.name)
            raw_args = tc.function.arguments or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                if not isinstance(parsed_args, dict):
                    parsed_args = {"value": parsed_args}
            except json.JSONDecodeError:
                parsed_args = {}

            tc_started = time.perf_counter()
            if not is_read_only_mcp_tool(tool_name) or (
                allowed_tool_names is not None and tool_name not in allowed_tool_names
            ):
                error_msg = (
                    f"Blocked non-read-only tool {tool_name!r}: "
                    "only search_*, list_*, get_* allowed."
                )
                tool_calls_log.append(
                    ToolCallLogEntry(
                        iteration=iteration,
                        tool_name=tool_name,
                        arguments=parsed_args,
                        error=error_msg,
                        duration_sec=round(time.perf_counter() - tc_started, 4),
                    )
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps({"error": error_msg}),
                    }
                )
                continue

            try:
                if tool_name == "search_work_packages":
                    # Task 1A is a project overview. Model-selected title filters
                    # silently hide CSV-provisioned projects with individual topics.
                    parsed_args = {"project_id": project_id}
                    known_work_packages = await mcp_client.search_work_packages(project_id)
                    tool_output = known_work_packages
                elif tool_name == "list_work_package_comments":
                    wp_id = parsed_args.get("work_package_id")
                    if not isinstance(wp_id, int):
                        raise ValueError("Eine gültige Arbeitspaket-ID ist erforderlich.")
                    if known_work_packages is None:
                        known_work_packages = await mcp_client.search_work_packages(project_id)
                    if wp_id not in {wp.get("id") for wp in known_work_packages}:
                        raise PermissionError("Arbeitspaket gehört nicht zum zugewiesenen Projekt.")
                    tool_output = await mcp_client.list_work_package_comments(wp_id)
                else:
                    tool_output = await mcp_client.call_tool(tool_name, parsed_args, is_write=False)
                serialized_output = json.dumps(tool_output, ensure_ascii=False, default=str)
                tool_calls_log.append(
                    ToolCallLogEntry(
                        iteration=iteration,
                        tool_name=tool_name,
                        arguments=parsed_args,
                        result_preview=serialized_output[:400],
                        result_data=tool_output,
                        duration_sec=round(time.perf_counter() - tc_started, 4),
                    )
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": serialized_output,
                    }
                )
            except Exception as exc:
                error_msg = str(exc)
                tool_calls_log.append(
                    ToolCallLogEntry(
                        iteration=iteration,
                        tool_name=tool_name,
                        arguments=parsed_args,
                        error=error_msg,
                        duration_sec=round(time.perf_counter() - tc_started, 4),
                    )
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps({"error": error_msg}),
                    }
                )

    if not raw_text:
        final_messages: list[Any] = [
            *messages,
            {
                "role": "user",
                "content": (
                    "Fasse deine bisherigen Erkenntnisse jetzt abschließend als Text zusammen."
                ),
            },
        ]
        final_response = llm.chat.completions.create(
            model=client_settings.llm_model,
            temperature=client_settings.llm_temperature,
            messages=final_messages,
        )
        _accumulate_usage(usage_acc, final_response)
        raw_text = str(getattr(final_response.choices[0].message, "content", None) or "").strip()

    duration_sec = round(time.perf_counter() - started, 4)
    result = Task1AResult(
        project_id=project_id,
        model=client_settings.llm_model,
        raw_text=raw_text,
        available_tools=[str(tool["function"]["name"]) for tool in read_only_tools],
        tool_calls_log=tool_calls_log,
        token_usage=usage_acc,
        iterations=iterations_used,
        duration_sec=duration_sec,
        created_at=datetime.now(UTC).isoformat(),
    )

    if save_artifact:
        artifact_path = save_run_artifact(client_settings.runs_dir, "task1a", result)
        result.artifact_path = str(artifact_path)

    return result
