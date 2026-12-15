"""Complementary OpenProject 18 REST API v3 client for project setup and hard resets."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import httpx

from openproject_chain.clients.openproject_mcp import (
    AuthScheme,
    build_openproject_auth_headers,
)
from openproject_chain.domain.side_effect_guard import assert_project_scope


class OpenProjectRESTClient:
    """Synchronous OpenProject 18 REST API v3 client with GET-only retries."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        assigned_project_id: int | str | None = None,
        auth_scheme: AuthScheme = "bearer",
        max_get_retries: int = 3,
        retry_base_delay: float = 0.5,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_get_retries < 1:
            raise ValueError("max_get_retries must be >= 1.")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.assigned_project_id = assigned_project_id
        self.auth_scheme = auth_scheme
        self.max_get_retries = max_get_retries
        self.retry_base_delay = retry_base_delay
        self._sleep_fn = sleep_fn

        headers = {
            **build_openproject_auth_headers(api_key, auth_scheme),
            "Accept": "application/hal+json, application/json",
            "Content-Type": "application/json",
        }
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout_seconds,
            transport=transport,
        )

    def __enter__(self) -> OpenProjectRESTClient:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close underlying HTTP client."""
        self._client.close()

    def _enforce_project_scope(self, project_id: int | str | None) -> None:
        if self.assigned_project_id is None:
            return
        if project_id is None:
            raise PermissionError(
                f"project_id is required when assigned_project_id={self.assigned_project_id!r}."
            )
        assert_project_scope(project_id, self.assigned_project_id)

    def _request_get(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(self.max_get_retries):
            try:
                response = self._client.get(path, params=params)
                if response.status_code >= 500:
                    response.raise_for_status()
                response.raise_for_status()
                return dict(response.json()) if response.content else {}
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_exc = exc
                is_retryable_status = (
                    isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500
                )
                is_transport = isinstance(exc, httpx.TransportError)
                if (not is_retryable_status and not is_transport) or (
                    attempt + 1 >= self.max_get_retries
                ):
                    raise
                self._sleep_fn(self.retry_base_delay * (2**attempt))
        if last_exc is not None:  # pragma: no cover
            raise last_exc
        raise RuntimeError("GET request failed unexpectedly.")  # pragma: no cover

    def _request_write(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = self._client.request(method, path, json=json_body)
        response.raise_for_status()
        if not response.content:
            return {}
        return dict(response.json())

    def get_root(self) -> dict[str, Any]:
        """Fetch /api/v3 root metadata."""
        return self._request_get("/api/v3")

    def get_current_user(self) -> dict[str, Any]:
        """Fetch /api/v3/users/me for connectivity and auth verification."""
        return self._request_get("/api/v3/users/me")

    def _collect_paginated(
        self,
        path: str,
        page_size: int = 100,
        extra_params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        elements: list[dict[str, Any]] = []
        offset = 1
        while True:
            payload = self._request_get(
                path,
                params={"pageSize": page_size, "offset": offset, **(extra_params or {})},
            )
            embedded = payload.get("_embedded")
            batch = (
                [item for item in embedded.get("elements", []) if isinstance(item, dict)]
                if isinstance(embedded, dict)
                else []
            )
            if not batch:
                break
            elements.extend(batch)
            total = payload.get("total")
            if isinstance(total, int) and len(elements) >= total:
                break
            if len(batch) < page_size:
                break
            offset += 1
        return elements

    def list_projects(self, page_size: int = 100) -> list[dict[str, Any]]:
        """List accessible OpenProject projects."""
        return self._collect_paginated("/api/v3/projects", page_size=page_size)

    def list_capabilities(self, user_id: int) -> list[dict[str, Any]]:
        """List capabilities visible for one principal without changing resources."""
        filters = [{"principal": {"operator": "=", "values": [str(user_id)]}}]
        return self._collect_paginated(
            "/api/v3/capabilities", extra_params={"filters": json.dumps(filters)}
        )

    def get_project(self, project_id_or_identifier: int | str) -> dict[str, Any]:
        """Fetch a single project by numeric ID or identifier."""
        return self._request_get(f"/api/v3/projects/{project_id_or_identifier}")

    def create_project(
        self,
        name: str,
        identifier: str,
        description: str = "",
    ) -> dict[str, Any]:
        """Create a new OpenProject project (admin/workshop setup only)."""
        if self.assigned_project_id is not None:
            raise PermissionError("Cannot create new projects under tenant-scoped client.")
        payload: dict[str, Any] = {
            "name": name,
            "identifier": identifier,
        }
        if description:
            payload["description"] = {"format": "markdown", "raw": description}
        return self._request_write("POST", "/api/v3/projects", json_body=payload)

    def list_statuses(self) -> list[dict[str, Any]]:
        """List all work package statuses."""
        return self._collect_paginated("/api/v3/statuses")

    def list_types(self, project_id: int | str) -> list[dict[str, Any]]:
        """List available work package types for a project."""
        return self._collect_paginated(f"/api/v3/projects/{project_id}/types")

    def list_work_packages(
        self,
        project_id: int | str,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        """List open and closed work packages in a project with full pagination."""
        return self._collect_paginated(
            f"/api/v3/projects/{project_id}/work_packages",
            page_size=page_size,
            extra_params={"filters": "[]"},
        )

    def get_work_package(self, work_package_id: int) -> dict[str, Any]:
        """Fetch one work package, including its current lock version."""
        return self._request_get(f"/api/v3/work_packages/{work_package_id}")

    def create_work_package(
        self,
        project_id: int | str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Create a work package in a project (no retry)."""
        self._enforce_project_scope(project_id)
        return self._request_write(
            "POST",
            f"/api/v3/projects/{project_id}/work_packages",
            json_body=payload,
        )

    def update_work_package(
        self,
        work_package_id: int,
        payload: dict[str, Any],
        *,
        project_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Patch a work package by ID (no retry)."""
        self._enforce_project_scope(project_id)
        return self._request_write(
            "PATCH",
            f"/api/v3/work_packages/{work_package_id}",
            json_body=payload,
        )

    def delete_work_package(
        self,
        work_package_id: int,
        *,
        project_id: int | str | None = None,
    ) -> None:
        """Hard-delete a work package by ID (used by project reset; no retry)."""
        self._enforce_project_scope(project_id)
        self._request_write("DELETE", f"/api/v3/work_packages/{work_package_id}")

    def create_relation(
        self,
        from_id: int,
        to_id: int,
        relation_type: str = "follows",
        *,
        project_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Create a work package relation (no retry)."""
        self._enforce_project_scope(project_id)
        payload = {
            "type": relation_type,
            "_links": {
                "to": {"href": f"/api/v3/work_packages/{to_id}"},
            },
        }
        return self._request_write(
            "POST",
            f"/api/v3/work_packages/{from_id}/relations",
            json_body=payload,
        )

    def delete_relation(
        self,
        relation_id: int,
        *,
        project_id: int | str | None = None,
    ) -> None:
        """Delete a work package relation by ID (no retry)."""
        self._enforce_project_scope(project_id)
        self._request_write("DELETE", f"/api/v3/relations/{relation_id}")

    def list_comments(self, work_package_id: int) -> list[dict[str, Any]]:
        """List activities containing comments for a work package."""
        activities = self._collect_paginated(f"/api/v3/work_packages/{work_package_id}/activities")
        comments: list[dict[str, Any]] = []
        for activity in activities:
            comment = activity.get("comment")
            if isinstance(comment, dict) and str(comment.get("raw") or "").strip():
                comments.append(activity)
        return comments

    def create_comment(
        self,
        work_package_id: int,
        comment: str,
        *,
        project_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Post a comment activity on a work package (no retry)."""
        self._enforce_project_scope(project_id)
        payload = {"comment": {"raw": comment}}
        return self._request_write(
            "POST",
            f"/api/v3/work_packages/{work_package_id}/activities",
            json_body=payload,
        )

    def list_users(self, page_size: int = 100) -> list[dict[str, Any]]:
        """List OpenProject users (admin only)."""
        return self._collect_paginated("/api/v3/users", page_size=page_size)

    def create_user(
        self,
        *,
        login: str,
        first_name: str,
        last_name: str,
        email: str,
        password: str,
        admin: bool = False,
        status: str = "active",
        language: str = "de",
    ) -> dict[str, Any]:
        """Create a new OpenProject user (admin only, refuses tenant-scoped client)."""
        if self.assigned_project_id is not None:
            raise PermissionError("Cannot create users under tenant-scoped client.")
        payload: dict[str, Any] = {
            "login": login,
            "firstName": first_name,
            "lastName": last_name,
            "email": email,
            "password": password,
            "admin": admin,
            "status": status,
            "language": language,
        }
        return self._request_write("POST", "/api/v3/users", json_body=payload)

    def list_roles(self, page_size: int = 100) -> list[dict[str, Any]]:
        """List available OpenProject project roles."""
        return self._collect_paginated("/api/v3/roles", page_size=page_size)

    def list_memberships(
        self,
        project_id: int | str,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        """List memberships belonging to a specific OpenProject project."""
        all_memberships = self._collect_paginated("/api/v3/memberships", page_size=page_size)
        expected_suffix = f"/projects/{project_id}"
        matched: list[dict[str, Any]] = []
        for item in all_memberships:
            links = item.get("_links")
            if isinstance(links, dict):
                proj_link = links.get("project")
                if isinstance(proj_link, dict):
                    href = str(proj_link.get("href") or "")
                    if href.rstrip("/").endswith(expected_suffix):
                        matched.append(item)
        return matched

    def create_membership(
        self,
        project_id: int | str,
        user_id: int,
        role_ids: list[int],
    ) -> dict[str, Any]:
        """Assign a user to an OpenProject project with given role IDs."""
        if self.assigned_project_id is not None:
            raise PermissionError("Cannot create memberships under tenant-scoped client.")
        payload: dict[str, Any] = {
            "_links": {
                "project": {"href": f"/api/v3/projects/{project_id}"},
                "principal": {"href": f"/api/v3/users/{user_id}"},
                "roles": [{"href": f"/api/v3/roles/{rid}"} for rid in role_ids],
            }
        }
        return self._request_write("POST", "/api/v3/memberships", json_body=payload)
