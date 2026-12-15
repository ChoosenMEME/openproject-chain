"""Unit tests for idempotent CSV provisioning (users, projects, WPs, dry-run, server DB sync)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from openproject_chain.clients.csv_provisioning import (
    parse_projects_csv,
    parse_users_csv,
    provision_from_csv,
)
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.domain.work_package_refs import extract_ref
from openproject_chain.server.database import ServerDatabase

REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakeOpenProjectServer:
    def __init__(self) -> None:
        self.users: list[dict[str, Any]] = []
        self.projects: list[dict[str, Any]] = []
        self.memberships: list[dict[str, Any]] = []
        self.work_packages: dict[int, list[dict[str, Any]]] = {}
        self.relations: set[tuple[int, int, str]] = set()
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self._next_id = 100

    def _alloc_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method

        if method == "GET" and path == "/api/v3/users":
            return httpx.Response(
                200, json={"total": len(self.users), "_embedded": {"elements": self.users}}
            )

        if method == "POST" and path == "/api/v3/users":
            body = json.loads(request.content)
            assert body["language"] == "de"
            uid = self._alloc_id()
            user = {"id": uid, "login": body["login"], "email": body["email"]}
            self.users.append(user)
            return httpx.Response(201, json=user)

        if method == "GET" and path == "/api/v3/roles":
            if not self.projects:
                return httpx.Response(403, json={"message": "No project membership"})
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "_embedded": {
                        "elements": [
                            {"id": 3, "name": "Member"},
                            {"id": 4, "name": "Project admin"},
                        ]
                    },
                },
            )

        if method == "GET" and path == "/api/v3/statuses":
            if not self.projects:
                return httpx.Response(403, json={"message": "No project membership"})
            return httpx.Response(
                200,
                json={
                    "total": 3,
                    "_embedded": {
                        "elements": [
                            {
                                "id": 1,
                                "name": "New",
                                "_links": {"self": {"href": "/api/v3/statuses/1"}},
                            },
                            {
                                "id": 7,
                                "name": "In progress",
                                "_links": {"self": {"href": "/api/v3/statuses/7"}},
                            },
                            {
                                "id": 12,
                                "name": "Closed",
                                "_links": {"self": {"href": "/api/v3/statuses/12"}},
                            },
                        ]
                    },
                },
            )

        if method == "GET" and path == "/api/v3/projects":
            return httpx.Response(
                200,
                json={"total": len(self.projects), "_embedded": {"elements": self.projects}},
            )

        if method == "POST" and path == "/api/v3/projects":
            body = json.loads(request.content)
            pid = self._alloc_id()
            proj = {"id": pid, "identifier": body["identifier"], "name": body["name"]}
            self.projects.append(proj)
            self.work_packages[pid] = []
            return httpx.Response(201, json=proj)

        if method == "GET" and path == "/api/v3/memberships":
            return httpx.Response(
                200,
                json={"total": len(self.memberships), "_embedded": {"elements": self.memberships}},
            )

        if method == "POST" and path == "/api/v3/memberships":
            body = json.loads(request.content)
            mid = self._alloc_id()
            item = {"id": mid, "_links": body["_links"]}
            self.memberships.append(item)
            return httpx.Response(201, json=item)

        if method == "GET" and path.startswith("/api/v3/projects/") and path.endswith("/types"):
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "_embedded": {
                        "elements": [
                            {
                                "id": 1,
                                "name": "Task",
                                "_links": {"self": {"href": "/api/v3/types/1"}},
                            },
                            {
                                "id": 2,
                                "name": "Milestone",
                                "_links": {"self": {"href": "/api/v3/types/2"}},
                            },
                        ]
                    },
                },
            )

        if (
            method == "GET"
            and path.startswith("/api/v3/projects/")
            and path.endswith("/work_packages")
        ):
            pid = int(path.split("/")[4])
            wps = self.work_packages.get(pid, [])
            return httpx.Response(200, json={"total": len(wps), "_embedded": {"elements": wps}})

        if (
            method == "POST"
            and path.startswith("/api/v3/projects/")
            and path.endswith("/work_packages")
        ):
            pid = int(path.split("/")[4])
            body = json.loads(request.content)
            wp_id = self._alloc_id()
            created_wp = {"id": wp_id, "lockVersion": 0, **body}
            self.work_packages.setdefault(pid, []).append(created_wp)
            return httpx.Response(201, json=created_wp)

        if path.startswith("/api/v3/work_packages/") and path.rsplit("/", 1)[-1].isdigit():
            wp_id = int(path.rsplit("/", 1)[-1])
            wp = next(
                (
                    item
                    for items in self.work_packages.values()
                    for item in items
                    if item["id"] == wp_id
                ),
                None,
            )
            if wp is None:
                return httpx.Response(404)
            if method == "GET":
                return httpx.Response(200, json=wp)
            if method == "PATCH":
                body = json.loads(request.content)
                if body.pop("lockVersion") != wp["lockVersion"]:
                    return httpx.Response(409)
                wp.update(body)
                wp["lockVersion"] += 1
                return httpx.Response(200, json=wp)

        if (
            method == "POST"
            and path.startswith("/api/v3/work_packages/")
            and path.endswith("/relations")
        ):
            from_id = int(path.split("/")[4])
            body = json.loads(request.content)
            to_id = int(str(body["_links"]["to"]["href"]).rsplit("/", 1)[-1])
            key = (from_id, to_id, str(body["type"]))
            if key in self.relations:
                return httpx.Response(422, json={"message": "Relation already exists"})
            self.relations.add(key)
            return httpx.Response(201, json={"id": self._alloc_id()})

        if (
            method == "GET"
            and path.startswith("/api/v3/work_packages/")
            and path.endswith("/activities")
        ):
            wp_id = int(path.split("/")[4])
            acts = self.comments.get(wp_id, [])
            return httpx.Response(200, json={"total": len(acts), "_embedded": {"elements": acts}})

        if (
            method == "POST"
            and path.startswith("/api/v3/work_packages/")
            and path.endswith("/activities")
        ):
            wp_id = int(path.split("/")[4])
            body = json.loads(request.content)
            act = {"id": self._alloc_id(), "comment": body["comment"]}
            self.comments.setdefault(wp_id, []).append(act)
            return httpx.Response(201, json=act)

        return httpx.Response(404, json={"message": f"Unhandled {method} {path}"})


def test_example_csvs_dry_run_validates_cleanly() -> None:
    users_csv = REPO_ROOT / "scripts" / "examples" / "users.example.csv"
    projects_csv = REPO_ROOT / "scripts" / "examples" / "projects.example.csv"

    users, u_errs = parse_users_csv(users_csv)
    assert not u_errs
    assert len(users) == 2

    projects, p_errs = parse_projects_csv(
        projects_csv, known_user_logins={u.login.casefold() for u in users}
    )
    assert not p_errs
    assert len(projects) == 2
    assert len(projects[0].work_packages) == 16
    assert projects[0].application_submitted_date is not None
    assert projects[0].application_submitted_date.isoformat() == "2026-12-07"

    report = provision_from_csv(
        users_csv=users_csv,
        projects_csv=projects_csv,
        dry_run=True,
        sync_server_db=True,
    )
    assert report.ok
    assert report.validation_errors == []
    assert any(a.entity_type == "server_db" and a.status == "planned" for a in report.actions)
    assert any(
        a.entity_type == "work_package"
        and a.identifier.endswith("/WP-10")
        and "2027-02-08" in a.detail
        for a in report.actions
    )

    mismatched_date = provision_from_csv(
        users_csv=users_csv,
        projects_csv=projects_csv,
        dry_run=True,
        scenario_current_date=date(2026, 12, 16),
    )
    assert not mismatched_date.ok
    assert any("globalen Szenariodatum" in error for error in mismatched_date.validation_errors)


def test_csv_validation_catches_missing_refs_and_cycles(tmp_path: Path) -> None:
    users_csv = tmp_path / "users.csv"
    users_csv.write_text(
        "login,first_name,last_name,email,password,display_name\n"
        "ada,Ada,Lovelace,ada@example.org,pw123,Ada Lovelace\n",
        encoding="utf-8",
    )
    projects_csv = tmp_path / "projects.csv"
    projects_csv.write_text(
        "project_identifier,project_name,project_description,member_login,application_submitted_date\n"
        "p1,Proj 1,Desc,unknown.user,2026-12-07\n",
        encoding="utf-8",
    )
    (tmp_path / "work_packages.csv").write_text(
        "project_identifier,wp_ref,wp_title,wp_type,wp_status,effort_days,wp_description,depends_on,comment\n"
        "p1,WP-01,Task 1,Task,New,2,,WP-02,\n"
        "p1,WP-02,Task 2,Task,New,2,,WP-01,\n",
        encoding="utf-8",
    )

    report = provision_from_csv(users_csv=users_csv, projects_csv=projects_csv, dry_run=True)
    assert not report.ok
    joined = "\n".join(report.validation_errors)
    assert "unknown.user" in joined
    assert "Zyklische Abhängigkeit" in joined


def test_csv_live_provisioning_is_idempotent_and_syncs_server_db(tmp_path: Path) -> None:
    users_csv = REPO_ROOT / "scripts" / "examples" / "users.example.csv"
    projects_csv = REPO_ROOT / "scripts" / "examples" / "projects.example.csv"
    fake = _FakeOpenProjectServer()
    server_db = ServerDatabase(tmp_path / "server.sqlite")

    with OpenProjectRESTClient(
        base_url="https://op.example.org",
        api_key="admin-key",
        transport=httpx.MockTransport(fake.handle),
    ) as client:
        first = provision_from_csv(
            users_csv=users_csv,
            projects_csv=projects_csv,
            rest_client=client,
            dry_run=False,
            sync_server_db=True,
            server_db=server_db,
        )
        assert first.ok
        assert first.created_count > 0
        assert first.synced_participants == 2
        for work_packages in fake.work_packages.values():
            by_ref = {
                extract_ref(wp["subject"], wp["description"]["raw"]): wp for wp in work_packages
            }
            assert all(not wp["subject"].startswith("[WP-") for wp in work_packages)
            assert by_ref["WP-11"]["date"] == "2026-12-07"
            assert by_ref["WP-12"]["startDate"] == "2026-12-08"
            assert by_ref["WP-12"]["dueDate"] == "2026-12-14"
            assert by_ref["WP-01"]["startDate"] == "2026-11-24"
            assert by_ref["WP-01"]["dueDate"] == "2026-11-30"
            assert by_ref["WP-04"]["startDate"] == "2026-12-15"
            assert all(
                by_ref[f"WP-{number:02d}"].get("startDate")
                and by_ref[f"WP-{number:02d}"].get("dueDate")
                for number in range(1, 10)
            )
            assert by_ref["WP-10"]["date"] == "2027-02-08"
            assert all(by_ref[ref]["date"] for ref in ("WP-14", "WP-15", "WP-16"))
            assert all(
                by_ref[ref]["scheduleManually"] is True
                for ref in ("WP-10", "WP-14", "WP-15", "WP-16")
            )

        # Activate a session for Ada to verify 2nd sync preserves active session
        ada = server_db.get_participant_by_display_name("Ada Lovelace")
        assert ada is not None
        server_db.activate_participant_session(ada.id, "hash-ada-session")

        # Second run must skip existing users, projects, memberships, WPs, relations, comments
        second = provision_from_csv(
            users_csv=users_csv,
            projects_csv=projects_csv,
            rest_client=client,
            dry_run=False,
            sync_server_db=True,
            server_db=server_db,
        )
        assert second.ok
        assert second.created_count == 0
        assert second.skipped_count > 0
        assert second.updated_count == 2

        ada_project = next(p for p in fake.projects if p["identifier"] == "ws-ada-lovelace")
        ada_milestone = next(
            wp
            for wp in fake.work_packages[ada_project["id"]]
            if extract_ref(wp["subject"], wp["description"]["raw"]) == "WP-10"
        )
        ada_milestone["date"] = "2027-01-01"
        ada_first_task = next(
            wp
            for wp in fake.work_packages[ada_project["id"]]
            if extract_ref(wp["subject"], wp["description"]["raw"]) == "WP-01"
        )
        ada_first_task.pop("startDate")
        ada_first_task["dueDate"] = "2026-12-01"
        third = provision_from_csv(
            users_csv=users_csv,
            projects_csv=projects_csv,
            rest_client=client,
            server_db=server_db,
        )
        assert third.ok
        assert third.updated_count == 2
        assert ada_milestone["date"] == "2027-02-08"
        assert ada_first_task["startDate"] == "2026-11-24"
        assert ada_first_task["dueDate"] == "2026-12-01"

        ada_after = server_db.get_participant_by_display_name("Ada Lovelace")
        assert ada_after is not None
        assert ada_after.has_active_session is True


def test_user_creation_reports_openproject_validation_reason() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v3/users":
            return httpx.Response(200, json={"total": 0, "_embedded": {"elements": []}})
        if request.method == "POST" and request.url.path == "/api/v3/users":
            body = json.loads(request.content)
            assert body["language"] == "de"
            return httpx.Response(
                422,
                json={
                    "message": "Password does not meet requirements",
                    "_embedded": {"details": {"attribute": "password"}},
                },
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url.path}")

    with OpenProjectRESTClient(
        base_url="https://op.example.org",
        api_key="admin-key",
        transport=httpx.MockTransport(handle),
    ) as client:
        report = provision_from_csv(
            users_csv=REPO_ROOT / "scripts" / "examples" / "users.example.csv",
            projects_csv=None,
            rest_client=client,
        )
    assert not report.ok
    assert report.failed_count == 2
    assert all(
        "HTTP 422: Password does not meet requirements (Feld: password)" in action.detail
        for action in report.actions
    )
