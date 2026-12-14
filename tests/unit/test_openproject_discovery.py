"""Read-only OpenProject discovery and server-controlled course assignment."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi.testclient import TestClient

from openproject_chain.client_web.app import create_client_app
from openproject_chain.client_web.session_store import (
    WorkshopServerClient,
    verify_openproject_access,
)
from openproject_chain.config import ClientSettings
from openproject_chain.schemas.api import CourseProject
from tests.unit.test_client_web import _FakeWorkflowRunner
from tests.unit.test_server_api import _make_test_client


def _project(project_id: int, *, create: bool) -> dict[str, Any]:
    links: dict[str, Any] = {"self": {"href": f"/api/v3/projects/{project_id}"}}
    if create:
        links["createWorkPackageImmediate"] = {
            "href": f"/api/v3/projects/{project_id}/work_packages",
            "method": "post",
        }
    return {
        "_type": "Project",
        "id": project_id,
        "identifier": f"course-{project_id}",
        "name": f"Course {project_id}",
        "_links": links,
    }


def _course(project_id: int) -> CourseProject:
    return CourseProject(
        project_id=project_id,
        project_identifier=f"course-{project_id}",
        project_name=f"Course {project_id}",
    )


def test_discovery_filters_projects_and_never_uses_write_requests() -> None:
    seen: list[tuple[str, str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.host, request.url.path))
        path = request.url.path
        if path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "status": "active", "id": 7, "login": "alice.op"}
            )
        if path == "/api/v3/projects":
            return httpx.Response(
                200,
                json={
                    "total": 3,
                    "_embedded": {
                        "elements": [
                            _project(101, create=True),
                            _project(202, create=False),
                            _project(999, create=True),
                        ]
                    },
                },
            )
        if path == "/api/v3/capabilities":
            return httpx.Response(404)
        if path == "/api/v3/projects/101/work_packages":
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "_embedded": {
                        "elements": [
                            {
                                "id": 1,
                                "_links": {
                                    "update": {
                                        "href": "/api/v3/work_packages/1",
                                        "method": "patch",
                                    },
                                    "delete": {
                                        "href": "/api/v3/work_packages/1",
                                        "method": "delete",
                                    },
                                },
                            }
                        ]
                    },
                },
            )
        if path == "/api/v3/projects/202/work_packages":
            return httpx.Response(200, json={"total": 0, "_embedded": {"elements": []}})
        raise AssertionError(f"Unexpected OpenProject request: {path}")

    status = verify_openproject_access(
        "https://op.example.com",
        "personal-key",
        0,
        course_projects=[_course(101), _course(202)],
        transport=httpx.MockTransport(handle),
    )
    assert status.ok
    assert status.selected_project_id == 101
    assert status.openproject_login == "alice.op"
    assert [p.project_id for p in status.projects] == [101, 202]
    assert status.projects[0].permissions.model_dump() == {
        "read": True,
        "create": True,
        "edit": True,
        "delete": True,
    }
    assert status.projects[1].permissions.read
    assert not status.projects[1].permissions.create
    assert not status.projects[1].permissions.edit
    assert all(method == "GET" and host == "op.example.com" for method, host, _ in seen)
    assert all("/999/work_packages" not in path for _, _, path in seen)


def test_readable_project_does_not_imply_write_access() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "status": "active", "id": 8, "login": "bob.op"}
            )
        if path == "/api/v3/projects":
            return httpx.Response(
                200, json={"total": 1, "_embedded": {"elements": [_project(202, create=False)]}}
            )
        if path == "/api/v3/capabilities":
            return httpx.Response(404)
        if path == "/api/v3/projects/202/work_packages":
            return httpx.Response(200, json={"total": 0, "_embedded": {"elements": []}})
        raise AssertionError(path)

    course_projects = [_course(202)]
    transport = httpx.MockTransport(handle)

    full = verify_openproject_access(
        "https://op.example.com",
        "key",
        202,
        course_projects=course_projects,
        transport=transport,
    )

    assert not full.ok
    assert full.missing_permissions == ["create", "edit"]
    assert full.projects[0].permissions.read

    read_only = verify_openproject_access(
        "https://op.example.com",
        "key",
        202,
        course_projects=course_projects,
        required_permissions=("read",),
        transport=transport,
    )

    assert read_only.ok


def test_multiple_eligible_projects_require_selection() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "status": "active", "id": 9, "login": "multi"}
            )
        if path == "/api/v3/projects":
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "_embedded": {
                        "elements": [_project(101, create=True), _project(202, create=True)]
                    },
                },
            )
        if path == "/api/v3/capabilities":
            return httpx.Response(404)
        if path.endswith("/work_packages"):
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "_embedded": {
                        "elements": [
                            {"id": 1, "_links": {"update": {"href": "/api/v3/work_packages/1"}}}
                        ]
                    },
                },
            )
        raise AssertionError(path)

    result = verify_openproject_access(
        "https://op.example.com",
        "key",
        0,
        course_projects=[_course(101), _course(202)],
        transport=httpx.MockTransport(handle),
    )
    assert not result.ok
    assert result.selected_project_id is None
    assert len([p for p in result.projects if p.eligible]) == 2
    assert "auswählen" in result.message


def test_capabilities_confirm_write_permissions_without_a_write_probe() -> None:
    seen_methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen_methods.append(request.method)
        path = request.url.path
        if path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "status": "active", "id": 7, "login": "alice.op"}
            )
        if path == "/api/v3/projects":
            return httpx.Response(
                200, json={"total": 1, "_embedded": {"elements": [_project(101, create=False)]}}
            )
        if path == "/api/v3/capabilities":
            entries = [
                {
                    "_links": {
                        "principal": {"href": "/api/v3/users/7"},
                        "context": {"href": "/api/v3/projects/101"},
                        "action": {"href": f"/api/v3/actions/work_packages/{action}"},
                    }
                }
                for action in ("create", "edit", "delete")
            ]
            entries[1]["_links"]["context"]["href"] = "/api/v3/workspaces/101"
            return httpx.Response(200, json={"total": 3, "_embedded": {"elements": entries}})
        if path == "/api/v3/projects/101/work_packages":
            return httpx.Response(200, json={"total": 0, "_embedded": {"elements": []}})
        raise AssertionError(path)

    result = verify_openproject_access(
        "https://op.example.com",
        "key",
        101,
        course_projects=[_course(101)],
        transport=httpx.MockTransport(handle),
    )
    assert result.ok
    assert result.projects[0].permissions.model_dump() == {
        "read": True,
        "create": True,
        "edit": True,
        "delete": True,
    }
    assert set(seen_methods) == {"GET"}


def test_server_restricts_assignment_to_known_unclaimed_course_projects(tmp_path: Any) -> None:
    client, db, _ = _make_test_client(tmp_path)
    placeholder = db.create_participant("Prepared", project_id=101, project_name="Course 101")
    db.create_participant("Second", project_id=202, project_name="Course 202")
    alice = client.post("/api/v1/client/login", json={"display_name": "Alice"}).json()
    auth = {"Authorization": f"Bearer {alice['session_token']}"}
    bootstrap = client.get("/api/v1/client/bootstrap", headers=auth).json()
    assert {p["project_id"] for p in bootstrap["openproject"]["course_projects"]} == {101, 202}
    project = {
        "project_id": 101,
        "project_identifier": "spoofed",
        "project_name": "Spoofed",
        "permissions": {"read": True, "create": True, "edit": True, "delete": False},
        "eligible": True,
    }
    report = client.put(
        "/api/v1/client/openproject-identity",
        headers=auth,
        json={"user_id": 7, "login": "alice.op", "projects": [project], "selected_project_id": 101},
    )
    assert report.status_code == 200
    assert report.json()["project_id"] == 101
    assert db.get_participant_by_id(placeholder.id) is None
    assert report.json()["access_projects"][0]["project_name"] == "Course 101"
    assert (
        client.get("/api/v1/client/bootstrap", headers=auth).json()["openproject"]["project_id"]
        == 101
    )
    assert (
        client.put(
            "/api/v1/client/openproject-identity",
            headers=auth,
            json={
                "user_id": 7,
                "login": "alice.op",
                "projects": [{**project, "project_id": 202}],
                "selected_project_id": 202,
            },
        ).status_code
        == 409
    )
    bob = client.post("/api/v1/client/login", json={"display_name": "Bob"}).json()
    bob_auth = {"Authorization": f"Bearer {bob['session_token']}"}
    assert (
        client.put(
            "/api/v1/client/openproject-identity",
            headers=bob_auth,
            json={
                "user_id": 8,
                "login": "bob.op",
                "projects": [project],
                "selected_project_id": 101,
            },
        ).status_code
        == 409
    )
    bob_projects = client.get("/api/v1/client/bootstrap", headers=bob_auth).json()["openproject"][
        "course_projects"
    ]
    assert {p["project_id"] for p in bob_projects} == {202}


def test_admin_assignment_cannot_be_claimed_by_another_client(tmp_path: Any) -> None:
    client, db, _ = _make_test_client(tmp_path)
    assert (
        client.post(
            "/api/v1/instructor/login",
            json={"username": "instructor", "password": "super-secret-pw"},
        ).status_code
        == 200
    )
    assigned = client.post(
        "/api/v1/instructor/participants",
        json={"display_name": "Prepared", "project_id": 101},
    )
    assert assigned.status_code == 201
    alice = client.post("/api/v1/client/login", json={"display_name": "Alice"}).json()
    auth = {"Authorization": f"Bearer {alice['session_token']}"}
    projects = client.get("/api/v1/client/bootstrap", headers=auth).json()["openproject"][
        "course_projects"
    ]
    assert projects == []
    assert db.get_participant_by_id(assigned.json()["id"]).project_id == 101  # type: ignore[union-attr]


def test_client_auto_assigns_one_project_and_rechecks_before_write(tmp_path: Any) -> None:
    server, db, _ = _make_test_client(tmp_path)
    db.create_participant(
        "Prepared", project_id=101, project_identifier="course-101", project_name="Course 101"
    )
    write_allowed = True

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "status": "active", "id": 7, "login": "alice.op"}
            )
        if path == "/api/v3/projects":
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "_embedded": {"elements": [_project(101, create=write_allowed)]},
                },
            )
        if path == "/api/v3/capabilities":
            return httpx.Response(404)
        if path == "/api/v3/projects/101/work_packages":
            links = {"update": {"href": "/api/v3/work_packages/1"}} if write_allowed else {}
            return httpx.Response(
                200, json={"total": 1, "_embedded": {"elements": [{"id": 1, "_links": links}]}}
            )
        raise AssertionError(path)

    transport = httpx.MockTransport(handle)

    def checker(base_url: str, api_key: str, project_id: int | str, **kwargs: Any) -> Any:
        return verify_openproject_access(
            base_url, api_key, project_id, transport=transport, **kwargs
        )

    cfg = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://server.test",
        data_dir=tmp_path / "client",
    )
    app = create_client_app(
        cfg,
        server_client=WorkshopServerClient(
            "http://server.test", transport=httpx.ASGITransport(app=server.app)
        ),
        workflow_runner=_FakeWorkflowRunner(),
        access_checker=checker,
    )
    client = TestClient(app)
    assert client.post("/login", data={"display_name": "Alice"}).status_code == 200
    verified = client.post("/settings/api-key", data={"openproject_api_key": "personal-key"})
    assert verified.status_code == 200
    assert 'href="https://op.example.com/projects/course-101"' in verified.text
    participant = db.get_participant_by_display_name("Alice")
    assert participant is not None
    assert participant.project_id == 101
    assert participant.access_projects[0].permissions.edit
    assert "personal-key" not in db.db_path.read_bytes().decode("utf-8", errors="ignore")

    db.set_task_unlocked("2B", True)
    write_allowed = False
    blocked = client.post(
        "/tasks/2b/start",
        data={"thread_id": "check-rights", "execution_mode": "live_write"},
    )
    assert blocked.status_code == 400
    assert "Berechtigungen fehlen" in blocked.text
    latest = db.get_participant_by_display_name("Alice")
    assert latest is not None
    assert not latest.access_projects[0].permissions.create
    assert not latest.access_projects[0].permissions.edit
    assert (
        server.post(
            "/api/v1/instructor/login",
            json={"username": "instructor", "password": "super-secret-pw"},
        ).status_code
        == 200
    )
    instructor_page = server.get("/instructor")
    assert "Course 101" in instructor_page.text
    assert "Erstellen: Nein" in instructor_page.text


def test_client_limits_multiple_choice_to_course_projects(tmp_path: Any) -> None:
    server, db, _ = _make_test_client(tmp_path)
    for pid in (101, 202):
        db.create_participant(
            f"Prepared {pid}",
            project_id=pid,
            project_identifier=f"course-{pid}",
            project_name=f"Course {pid}",
        )

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "status": "active", "id": 9, "login": "multi"}
            )
        if path == "/api/v3/projects":
            return httpx.Response(
                200,
                json={
                    "total": 3,
                    "_embedded": {
                        "elements": [
                            _project(101, create=True),
                            _project(202, create=True),
                            _project(999, create=True),
                        ]
                    },
                },
            )
        if path == "/api/v3/capabilities":
            return httpx.Response(404)
        if path.endswith("/work_packages"):
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "_embedded": {
                        "elements": [
                            {"id": 1, "_links": {"update": {"href": "/api/v3/work_packages/1"}}}
                        ]
                    },
                },
            )
        raise AssertionError(path)

    transport = httpx.MockTransport(handle)

    def checker(base_url: str, api_key: str, project_id: int | str, **kwargs: Any) -> Any:
        return verify_openproject_access(
            base_url, api_key, project_id, transport=transport, **kwargs
        )

    cfg = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://server.test",
        data_dir=tmp_path / "client",
    )
    app = create_client_app(
        cfg,
        server_client=WorkshopServerClient(
            "http://server.test", transport=httpx.ASGITransport(app=server.app)
        ),
        workflow_runner=_FakeWorkflowRunner(),
        access_checker=checker,
    )
    client = TestClient(app)
    client.post("/login", data={"display_name": "Multi"})
    checked = client.post("/settings/api-key", data={"openproject_api_key": "personal-key"})
    assert checked.status_code == 400
    assert checked.text.count('action="/settings/project"') == 2
    assert 'value="999"' not in checked.text
    assert client.post("/settings/project", data={"project_id": 999}).status_code == 400
    selected = client.post("/settings/project", data={"project_id": 202}, follow_redirects=True)
    assert selected.status_code == 200
    assert db.get_participant_by_display_name("Multi").project_id == 202  # type: ignore[union-attr]
    assert 'href="https://op.example.com/projects/course-202"' in selected.text
