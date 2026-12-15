"""MCP-first client for OpenProject 18 (/mcp) with tenant isolation and read-only retries."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import date
from typing import Any, Literal

import httpx2
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from openproject_chain.domain.calendar_utils import hours_to_iso8601, iso8601_to_hours
from openproject_chain.domain.side_effect_guard import assert_project_scope
from openproject_chain.domain.work_package_refs import extract_ref
from openproject_chain.schemas.feedback import (
    CommentSummary,
    ProjectContext,
    WorkPackageSummary,
)

AuthScheme = Literal["bearer", "basic"]
MCPTransport = Literal["streamable_http", "sse"]
SessionFactory = Callable[[], AbstractAsyncContextManager[Any]]


def build_openproject_auth_headers(
    api_key: str,
    auth_scheme: AuthScheme = "bearer",
) -> dict[str, str]:
    """Build Authorization headers for OpenProject 18 (Bearer default, Basic fallback)."""
    cleaned_key = api_key.strip()
    if not cleaned_key:
        raise ValueError("OpenProject API key must not be empty.")
    if auth_scheme == "bearer":
        return {"Authorization": f"Bearer {cleaned_key}"}
    if auth_scheme == "basic":
        raw_token = f"apikey:{cleaned_key}".encode()
        encoded = base64.b64encode(raw_token).decode("ascii")
        return {"Authorization": f"Basic {encoded}"}
    raise ValueError(f"Unsupported auth_scheme: {auth_scheme!r}")


def _extract_ref_id(title: str, description: str = "") -> str | None:
    return extract_ref(title, description)


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return date.fromisoformat(value.strip()[:10])


def _extract_id_from_href(href: Any) -> int | None:
    if not isinstance(href, str) or not href.strip():
        return None
    tail = href.rstrip("/").rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _extract_elements(payload: Any) -> tuple[list[dict[str, Any]], int | None]:
    if isinstance(payload, list):
        items = [item for item in payload if isinstance(item, dict)]
        return items, len(items)
    if isinstance(payload, dict):
        embedded = payload.get("_embedded")
        if isinstance(embedded, dict) and isinstance(embedded.get("elements"), list):
            items = [item for item in embedded["elements"] if isinstance(item, dict)]
            total_raw = payload.get("total")
            total = int(total_raw) if isinstance(total_raw, int) else None
            return items, total
        for key in ("items", "results", "workPackages", "work_packages", "comments", "relations"):
            val = payload.get(key)
            if isinstance(val, list):
                items = [item for item in val if isinstance(item, dict)]
                total_raw = payload.get("total")
                total = int(total_raw) if isinstance(total_raw, int) else None
                return items, total
    return [], None


def _extract_tool_payload(call_result: Any) -> Any:
    """Normalize an MCP CallToolResult into Python dict/list/str data."""
    if isinstance(call_result, (dict, list, str, int, float, bool)) or call_result is None:
        return call_result

    if getattr(call_result, "is_error", False) or getattr(call_result, "isError", False):
        content = getattr(call_result, "content", [])
        error_texts = [
            str(getattr(item, "text", item))
            for item in (content or [])
            if getattr(item, "text", None) is not None
        ]
        detail = " ".join(error_texts) or "MCP tool returned an error."
        raise RuntimeError(detail)

    structured = getattr(call_result, "structured_content", None)

    if structured is None:
        structured = getattr(call_result, "structuredContent", None)
    if structured is not None:
        return structured

    content = getattr(call_result, "content", None) or []
    texts: list[str] = []
    for item in content:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            texts.append(text)
    if not texts:
        return {}
    joined = "\n".join(texts).strip()
    if not joined:
        return {}
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return joined


class OpenProjectMCPClient:
    """Async MCP client for OpenProject 18 with tenant scope and read-only retries."""

    def __init__(
        self,
        mcp_url: str,
        api_key: str,
        *,
        assigned_project_id: int | str | None = None,
        transport: MCPTransport = "streamable_http",
        auth_scheme: AuthScheme = "bearer",
        max_read_retries: int = 3,
        retry_base_delay: float = 0.5,
        timeout_seconds: float = 30.0,
        session_factory: SessionFactory | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if max_read_retries < 1:
            raise ValueError("max_read_retries must be >= 1.")
        self.mcp_url = mcp_url.rstrip("/")
        self.api_key = api_key
        self.assigned_project_id = assigned_project_id
        self.transport = transport
        self.auth_scheme = auth_scheme
        self.max_read_retries = max_read_retries
        self.retry_base_delay = retry_base_delay
        self.timeout_seconds = timeout_seconds
        self._session_factory = session_factory
        self._sleep_fn = sleep_fn
        self._active_session: Any | None = None
        self._session_cm: Any | None = None
        self._wp_project_cache: dict[int, int | str] = {}
        self._cached_tool_names: set[str] | None = None

    @property
    def auth_headers(self) -> dict[str, str]:
        """Return Authorization headers for the configured auth_scheme."""
        return build_openproject_auth_headers(self.api_key, self.auth_scheme)

    @asynccontextmanager
    async def _open_session(self) -> AsyncIterator[Any]:
        if self._session_factory is not None:
            async with self._session_factory() as session:
                yield session
            return

        headers = self.auth_headers
        if self.transport == "streamable_http":
            http_client = create_mcp_http_client(
                headers=headers,
                timeout=httpx2.Timeout(self.timeout_seconds),
            )
            async with (
                http_client,
                streamable_http_client(self.mcp_url, http_client=http_client) as (
                    read_stream,
                    write_stream,
                ),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()
                yield session
            return

        if self.transport == "sse":
            async with (
                sse_client(self.mcp_url, headers=headers) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()
                yield session
            return

        raise ValueError(f"Unsupported MCP transport: {self.transport!r}")

    async def __aenter__(self) -> OpenProjectMCPClient:
        self._session_cm = self._open_session()
        self._active_session = await self._session_cm.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._session_cm is not None:
            await self._session_cm.__aexit__(exc_type, exc, tb)
        self._session_cm = None
        self._active_session = None

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[Any]:
        if self._active_session is not None:
            yield self._active_session
            return
        async with self._open_session() as session:
            yield session

    async def _run_read(self, operation: Callable[[Any], Awaitable[Any]]) -> Any:
        last_exc: Exception | None = None
        for attempt in range(self.max_read_retries):
            try:
                async with self._session() as session:
                    return await operation(session)
            except Exception as exc:
                last_exc = exc
                if attempt + 1 >= self.max_read_retries:
                    raise
                delay = self.retry_base_delay * (2**attempt)
                await self._sleep_fn(delay)
        if last_exc is not None:  # pragma: no cover
            raise last_exc
        raise RuntimeError("Read operation failed unexpectedly.")  # pragma: no cover

    def _enforce_project_scope(self, project_id: int | str) -> None:
        if self.assigned_project_id is not None:
            assert_project_scope(project_id, self.assigned_project_id)

    def _enforce_wp_scope(
        self,
        work_package_id: int,
        project_id: int | str | None = None,
    ) -> None:
        if self.assigned_project_id is None:
            return
        if project_id is not None:
            assert_project_scope(project_id, self.assigned_project_id)
            return
        cached_project_id = self._wp_project_cache.get(work_package_id)
        if cached_project_id is not None:
            assert_project_scope(cached_project_id, self.assigned_project_id)
            return
        raise PermissionError(
            f"Cannot verify project ownership for work package {work_package_id} "
            f"(assigned_project_id={self.assigned_project_id!r})."
        )

    async def list_tools(self) -> list[dict[str, Any]]:
        """List available MCP tools on the OpenProject 18 server."""

        async def _op(session: Any) -> list[dict[str, Any]]:
            result = await session.list_tools()
            raw_tools = getattr(result, "tools", result) or []
            tools: list[dict[str, Any]] = []
            for tool in raw_tools:
                if isinstance(tool, dict):
                    tools.append(tool)
                else:
                    tools.append(
                        {
                            "name": str(getattr(tool, "name", "")),
                            "description": str(getattr(tool, "description", "") or ""),
                            "inputSchema": getattr(tool, "input_schema", None)
                            or getattr(tool, "inputSchema", None)
                            or {"type": "object"},
                        }
                    )
            self._cached_tool_names = {str(t["name"]) for t in tools if t.get("name")}
            return tools

        return list(await self._run_read(_op))

    async def tools_as_openai_functions(self) -> list[dict[str, Any]]:
        """Convert MCP tool definitions to OpenAI chat completions tool schema."""
        tools = await self.list_tools()
        return [
            {
                "type": "function",
                "function": {
                    "name": str(tool["name"]),
                    "description": str(tool.get("description") or ""),
                    "parameters": tool.get("inputSchema") or {"type": "object", "properties": {}},
                },
            }
            for tool in tools
            if tool.get("name")
        ]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        is_write: bool = False,
    ) -> Any:
        """Invoke an MCP tool. Read calls retry up to 3x; write calls never retry."""
        args = arguments or {}
        if is_write:
            async with self._session() as session:
                raw_result = await session.call_tool(name, args)
            return _extract_tool_payload(raw_result)

        async def _op(session: Any) -> Any:
            raw_result = await session.call_tool(name, args)
            return _extract_tool_payload(raw_result)

        return await self._run_read(_op)

    async def search_work_packages(
        self,
        project_id: int | str,
        *,
        expanded: bool = True,
    ) -> list[dict[str, Any]]:
        """Fetch all work packages in a project using OpenProject MCP page pagination."""
        self._enforce_project_scope(project_id)
        collected: list[dict[str, Any]] = []
        page = 1
        while True:
            args: dict[str, Any] = {
                "project_id": project_id,
                "level_of_detail": "full" if expanded else "reduced",
                "page": page,
            }
            payload = await self.call_tool(
                "search_work_packages",
                args,
                is_write=False,
            )
            batch, total = _extract_elements(payload)
            if not batch:
                if total is not None and len(collected) < total:
                    raise RuntimeError("MCP-Suche lieferte nicht alle Arbeitspakete des Projekts.")
                break
            for item in batch:
                wp_id = item.get("id")
                if isinstance(wp_id, int):
                    self._wp_project_cache[wp_id] = project_id
            collected.extend(batch)
            if total is not None and len(collected) >= total:
                break
            if total is None and len(batch) < 40:
                break
            page += 1
        return collected

    async def list_work_package_comments(self, work_package_id: int) -> list[dict[str, Any]]:
        """List comments/activities for a work package."""
        payload = await self.call_tool(
            "list_work_package_comments",
            {"work_package_id": work_package_id},
            is_write=False,
        )
        items, _ = _extract_elements(payload)
        return items

    async def list_work_package_relations(self, work_package_id: int) -> list[dict[str, Any]]:
        """List relations for a work package."""
        payload = await self.call_tool(
            "list_work_package_relations",
            {"work_package_id": work_package_id},
            is_write=False,
        )
        items, _ = _extract_elements(payload)
        return items

    async def list_statuses(self) -> list[dict[str, Any]]:
        """List configured OpenProject work package statuses."""
        payload = await self.call_tool("list_statuses", {}, is_write=False)
        items, _ = _extract_elements(payload)
        return items

    async def list_types(self) -> list[dict[str, Any]]:
        """List configured OpenProject work package types."""
        payload = await self.call_tool("list_types", {}, is_write=False)
        items, _ = _extract_elements(payload)
        return items

    async def load_project_context(
        self,
        project_id: int | str,
        project_name: str = "",
    ) -> ProjectContext:
        """Load and normalize a complete read-only ProjectContext via MCP."""
        statuses = await self.list_statuses()
        closed_status_names = {
            str(status.get("name", "")).strip().lower()
            for status in statuses
            if bool(status.get("isClosed"))
        }

        raw_wps = await self.search_work_packages(project_id, expanded=True)
        work_packages: list[WorkPackageSummary] = []
        comments: list[CommentSummary] = []
        seen_comment_ids: set[int] = set()

        for raw_wp in raw_wps:
            wp_id = int(raw_wp["id"])
            self._wp_project_cache[wp_id] = project_id

            title = str(raw_wp.get("subject") or raw_wp.get("title") or f"WP-{wp_id}")
            raw_links = raw_wp.get("_links")
            links: dict[str, Any] = raw_links if isinstance(raw_links, dict) else {}
            raw_embedded = raw_wp.get("_embedded")
            embedded: dict[str, Any] = raw_embedded if isinstance(raw_embedded, dict) else {}

            emb_status = embedded.get("status")
            emb_status_dict: dict[str, Any] = emb_status if isinstance(emb_status, dict) else {}
            link_status = links.get("status")
            link_status_dict: dict[str, Any] = link_status if isinstance(link_status, dict) else {}
            emb_type = embedded.get("type")
            emb_type_dict: dict[str, Any] = emb_type if isinstance(emb_type, dict) else {}
            link_type = links.get("type")
            link_type_dict: dict[str, Any] = link_type if isinstance(link_type, dict) else {}

            status_name = str(
                emb_status_dict.get("name")
                or link_status_dict.get("title")
                or raw_wp.get("status")
                or "New"
            )
            is_closed = bool(
                emb_status_dict.get("isClosed")
                or status_name.strip().lower() in closed_status_names
                or status_name.strip().lower() == "closed"
            )
            wp_type = str(
                emb_type_dict.get("name")
                or link_type_dict.get("title")
                or raw_wp.get("type")
                or "Task"
            )

            estimated_hours = iso8601_to_hours(raw_wp.get("estimatedTime"))
            start_date = _parse_iso_date(raw_wp.get("startDate") or raw_wp.get("date"))
            due_date = _parse_iso_date(raw_wp.get("dueDate") or raw_wp.get("date"))

            desc_raw = raw_wp.get("description")
            if isinstance(desc_raw, dict):
                description = str(desc_raw.get("raw") or desc_raw.get("html") or "")
            else:
                description = str(desc_raw or "")

            raw_relations = await self.list_work_package_relations(wp_id)
            depends_on_ids: list[int] = []
            for rel in raw_relations:
                rel_type = str(rel.get("type") or "").strip().lower()
                if rel_type != "follows":
                    continue
                raw_rel_links = rel.get("_links")
                rel_links: dict[str, Any] = raw_rel_links if isinstance(raw_rel_links, dict) else {}
                rel_from = rel_links.get("from")
                rel_from_dict: dict[str, Any] = rel_from if isinstance(rel_from, dict) else {}
                rel_to = rel_links.get("to")
                rel_to_dict: dict[str, Any] = rel_to if isinstance(rel_to, dict) else {}
                from_id = rel.get("from_id") or _extract_id_from_href(rel_from_dict.get("href"))
                to_id = rel.get("to_id") or _extract_id_from_href(rel_to_dict.get("href"))
                if from_id == wp_id and isinstance(to_id, int) and to_id not in depends_on_ids:
                    depends_on_ids.append(to_id)

            work_packages.append(
                WorkPackageSummary(
                    id=wp_id,
                    ref_id=_extract_ref_id(title, description),
                    title=title,
                    status=status_name,
                    is_closed=is_closed,
                    work_package_type=wp_type,
                    estimated_hours=estimated_hours,
                    start_date=start_date,
                    due_date=due_date,
                    depends_on_ids=depends_on_ids,
                    description=description,
                )
            )

            raw_comments = await self.list_work_package_comments(wp_id)
            for raw_comment in raw_comments:
                comment_id = raw_comment.get("id")
                if not isinstance(comment_id, int) or comment_id in seen_comment_ids:
                    continue
                comment_field = raw_comment.get("comment")
                if isinstance(comment_field, dict):
                    body = str(comment_field.get("raw") or comment_field.get("html") or "").strip()
                else:
                    body = str(raw_comment.get("body") or comment_field or "").strip()
                if not body:
                    continue
                seen_comment_ids.add(comment_id)
                raw_comment_links = raw_comment.get("_links")
                comment_links: dict[str, Any] = (
                    raw_comment_links if isinstance(raw_comment_links, dict) else {}
                )
                comment_user = comment_links.get("user")
                comment_user_dict: dict[str, Any] = (
                    comment_user if isinstance(comment_user, dict) else {}
                )
                author = str(raw_comment.get("author") or comment_user_dict.get("title") or "")
                comments.append(
                    CommentSummary(
                        id=comment_id,
                        work_package_id=wp_id,
                        work_package_title=title,
                        author=author,
                        body=body,
                        created_at=raw_comment.get("createdAt"),
                    )
                )

        return ProjectContext(
            project_id=project_id,
            project_name=project_name,
            work_packages=work_packages,
            comments=comments,
        )

    async def get_work_package_form(
        self,
        work_package_id: int | None = None,
        project_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Fetch an OpenProject work package create/update form via MCP (no retry)."""
        if project_id is not None:
            self._enforce_project_scope(project_id)
        elif work_package_id is not None:
            self._enforce_wp_scope(work_package_id)

        args: dict[str, Any] = {}
        if work_package_id is not None:
            args["work_package_id"] = work_package_id
        if project_id is not None:
            args["project_id"] = project_id
        result = await self.call_tool("get_work_package_form", args, is_write=True)
        return dict(result) if isinstance(result, dict) else {"result": result}

    async def create_work_package(
        self,
        project_id: int | str,
        subject: str,
        *,
        description: str = "",
        work_package_type: str = "Task",
        estimated_hours: float | None = None,
        start_date: date | None = None,
        due_date: date | None = None,
        priority: str | None = None,
    ) -> dict[str, Any]:
        """Create a work package in the assigned project via MCP (no retry)."""
        self._enforce_project_scope(project_id)
        types = await self.list_types()
        selected_type = next(
            (
                item
                for item in types
                if str(item.get("name", "")).casefold() == work_package_type.casefold()
            ),
            None,
        )
        if selected_type is None or not isinstance(selected_type.get("id"), int):
            raise ValueError(f"OpenProject-Typ nicht gefunden: {work_package_type}")
        data: dict[str, Any] = {
            "subject": subject,
            "description": {"format": "markdown", "raw": description},
            "_links": {
                "project": {"href": f"/api/v3/projects/{project_id}"},
                "type": {"href": f"/api/v3/types/{selected_type['id']}"},
            },
        }
        if estimated_hours is not None:
            data["estimatedTime"] = hours_to_iso8601(estimated_hours)
        if start_date is not None and work_package_type.casefold() != "milestone":
            data["startDate"] = start_date.isoformat()
        if due_date is not None:
            date_key = "date" if work_package_type.casefold() == "milestone" else "dueDate"
            data[date_key] = due_date.isoformat()
        if priority is not None:
            data["priority"] = priority

        result = await self.call_tool("create_work_package", {"data": data}, is_write=True)
        if isinstance(result, dict) and isinstance(result.get("id"), int):
            self._wp_project_cache[result["id"]] = project_id
        return dict(result) if isinstance(result, dict) else {"result": result}

    async def update_work_package(
        self,
        work_package_id: int,
        *,
        project_id: int | str | None = None,
        subject: str | None = None,
        description: str | None = None,
        status_id: int | None = None,
        status: str | None = None,
        estimated_hours: float | None = None,
        start_date: date | None = None,
        due_date: date | None = None,
        lock_version: int | None = None,
        work_package_type: str = "Task",
    ) -> dict[str, Any]:
        """Update a work package in the assigned project via MCP (no retry)."""
        self._enforce_wp_scope(work_package_id, project_id=project_id)
        if lock_version is None:
            raise ValueError("lock_version is required for OpenProject updates.")
        data: dict[str, Any] = {"lockVersion": lock_version}
        if subject is not None:
            data["subject"] = subject
        if description is not None:
            data["description"] = {"format": "markdown", "raw": description}
        if status_id is not None:
            data.setdefault("_links", {})["status"] = {"href": f"/api/v3/statuses/{status_id}"}
        if status is not None:
            statuses = await self.list_statuses()
            selected_status = next(
                (
                    item
                    for item in statuses
                    if str(item.get("name", "")).casefold() == status.casefold()
                ),
                None,
            )
            if selected_status is None or not isinstance(selected_status.get("id"), int):
                raise ValueError(f"OpenProject-Status nicht gefunden: {status}")
            data.setdefault("_links", {})["status"] = {
                "href": f"/api/v3/statuses/{selected_status['id']}"
            }
        if estimated_hours is not None:
            data["estimatedTime"] = hours_to_iso8601(estimated_hours)
        if start_date is not None and work_package_type.casefold() != "milestone":
            data["startDate"] = start_date.isoformat()
        if due_date is not None:
            date_key = "date" if work_package_type.casefold() == "milestone" else "dueDate"
            data[date_key] = due_date.isoformat()

        result = await self.call_tool(
            "update_work_package", {"id": work_package_id, "data": data}, is_write=True
        )
        return dict(result) if isinstance(result, dict) else {"result": result}

    async def create_work_package_relation(
        self,
        from_id: int,
        to_id: int,
        *,
        relation_type: str = "follows",
        project_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Create a work package relation via MCP (no retry)."""
        self._enforce_wp_scope(from_id, project_id=project_id)
        args: dict[str, Any] = {
            "from_work_package_id": from_id,
            "to_work_package_id": to_id,
            "type": relation_type,
        }
        result = await self.call_tool("create_work_package_relation", args, is_write=True)
        return dict(result) if isinstance(result, dict) else {"result": result}

    async def update_work_package_relation(
        self,
        relation_id: int,
        *,
        relation_type: str | None = None,
        lag: int | None = None,
        project_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Update a work package relation via MCP (no retry)."""
        if self.assigned_project_id is not None:
            if project_id is None:
                raise PermissionError(
                    "project_id is required for relation updates when assigned_project_id is set."
                )
            self._enforce_project_scope(project_id)
        args: dict[str, Any] = {"id": relation_id}
        if relation_type is not None:
            args["type"] = relation_type
        if lag is not None:
            args["lag"] = lag
        result = await self.call_tool("update_work_package_relation", args, is_write=True)
        return dict(result) if isinstance(result, dict) else {"result": result}

    async def delete_work_package_relation(
        self,
        relation_id: int,
        *,
        project_id: int | str | None = None,
    ) -> Any:
        """Delete a work package relation via MCP (no retry)."""
        if self.assigned_project_id is not None:
            if project_id is None:
                raise PermissionError(
                    "project_id is required for relation deletion when assigned_project_id is set."
                )
            self._enforce_project_scope(project_id)

        tool_name = "delete_work_package_relation"
        if self._cached_tool_names is None:
            await self.list_tools()
        if self._cached_tool_names is not None:
            for candidate in (
                "delete_work_package_relation",
                "remove_work_package_relation",
                "delete_relation",
            ):
                if candidate in self._cached_tool_names:
                    tool_name = candidate
                    break

        return await self.call_tool(tool_name, {"id": relation_id}, is_write=True)

    async def create_work_package_comment(
        self,
        work_package_id: int,
        comment: str,
        *,
        project_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Post a comment on a work package via MCP (no retry)."""
        self._enforce_wp_scope(work_package_id, project_id=project_id)
        result = await self.call_tool(
            "create_work_package_comment",
            {"work_package_id": work_package_id, "comment": comment},
            is_write=True,
        )
        return dict(result) if isinstance(result, dict) else {"result": result}
