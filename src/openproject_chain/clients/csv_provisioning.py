"""CLI-free idempotent CSV provisioning service for OpenProject 18 and ServerDatabase."""

from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx
import networkx as nx
from pydantic import BaseModel, Field

from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.clients.seeding import (
    SeedResult,
    build_work_package_schedule,
    reset_project,
)
from openproject_chain.config import (
    DEFAULT_HOURS_PER_WORKDAY,
    DEFAULT_REMAINING_WORKDAYS,
    DEFAULT_SCENARIO_CURRENT_DATE,
)
from openproject_chain.domain.calendar_utils import (
    add_workdays,
    compute_application_date,
    hours_to_iso8601,
)
from openproject_chain.domain.work_package_refs import (
    add_ref_marker,
    clean_subject,
    extract_ref,
)
from openproject_chain.server.database import DuplicateDisplayNameError, ServerDatabase

USERS_REQUIRED_COLUMNS: tuple[str, ...] = (
    "login",
    "first_name",
    "last_name",
    "email",
    "password",
    "display_name",
)
PROJECTS_REQUIRED_COLUMNS: tuple[str, ...] = (
    "project_identifier",
    "project_name",
    "project_description",
    "member_login",
    "application_submitted_date",
)
WORK_PACKAGES_REQUIRED_COLUMNS: tuple[str, ...] = (
    "project_identifier",
    "wp_ref",
    "wp_title",
    "wp_type",
    "wp_status",
    "effort_days",
    "wp_description",
    "depends_on",
    "comment",
)
DEFAULT_PROJECT_ROLE = "Project admin"
CANONICAL_TASK_REFS = frozenset(f"WP-{number:02d}" for number in range(1, 10))


class CsvUserSpec(BaseModel):
    """Parsed user row from users.csv."""

    login: str
    first_name: str
    last_name: str
    email: str
    password: str
    display_name: str
    admin: bool = False
    status: Literal["active", "locked", "invited"] = "active"
    language: str = "de"


class CsvWorkPackageSpec(BaseModel):
    """Parsed work package row from work_packages.csv."""

    wp_ref: str
    wp_title: str
    wp_type: Literal["Task", "Milestone"]
    wp_status: str
    effort_days: float = Field(ge=0.0)
    wp_description: str = ""
    depends_on: list[str] = Field(default_factory=list)
    comment: str = ""


class CsvMemberSpec(BaseModel):
    """Unique (member_login, role) assignment for a project."""

    member_login: str
    role: str


class CsvProjectSpec(BaseModel):
    """Grouped project specification from projects.csv."""

    project_identifier: str
    project_name: str
    project_description: str = ""
    application_submitted_date: date | None = None
    members: list[CsvMemberSpec] = Field(default_factory=list)
    work_packages: list[CsvWorkPackageSpec] = Field(default_factory=list)


class ProvisioningAction(BaseModel):
    """Single planned or executed provisioning action."""

    entity_type: Literal[
        "user",
        "project",
        "membership",
        "work_package",
        "relation",
        "comment",
        "server_db",
    ]
    identifier: str
    status: Literal["planned", "created", "skipped", "updated", "failed"]
    detail: str = ""


class ProvisioningReport(BaseModel):
    """Structured summary returned by CSV provisioning."""

    dry_run: bool
    validation_errors: list[str] = Field(default_factory=list)
    actions: list[ProvisioningAction] = Field(default_factory=list)
    created_count: int = 0
    skipped_count: int = 0
    updated_count: int = 0
    failed_count: int = 0
    synced_participants: int = 0

    @property
    def ok(self) -> bool:
        """Return True when no validation errors or failed actions occurred."""
        return not self.validation_errors and self.failed_count == 0


def _parse_bool(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "ja", "y"}


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = [h.strip() for h in (reader.fieldnames or []) if h]
        rows: list[dict[str, str]] = []
        for raw_row in reader:
            cleaned = {
                (k.strip() if k else ""): (v.strip() if v is not None else "")
                for k, v in raw_row.items()
                if k is not None
            }
            if any(cleaned.values()):
                rows.append(cleaned)
        return headers, rows


def parse_users_csv(path: Path) -> tuple[list[CsvUserSpec], list[str]]:
    """Parse and validate users.csv, returning (users, errors)."""
    errors: list[str] = []
    if not path.is_file():
        return [], [f"Benutzer-CSV nicht gefunden: {path}"]

    headers, rows = _read_csv_rows(path)
    missing = [col for col in USERS_REQUIRED_COLUMNS if col not in headers]
    if missing:
        return [], [f"Fehlende Spalten in {path.name}: {', '.join(missing)}"]

    users: list[CsvUserSpec] = []
    seen_logins: set[str] = set()
    seen_emails: set[str] = set()
    seen_names: set[str] = set()

    for idx, row in enumerate(rows, start=2):
        missing_vals = [col for col in USERS_REQUIRED_COLUMNS if not row.get(col, "").strip()]
        if missing_vals:
            errors.append(
                f"{path.name} Zeile {idx}: Leere Pflichtfelder ({', '.join(missing_vals)})."
            )
            continue

        login = row["login"]
        email = row["email"]
        display_name = row["display_name"]

        if login.casefold() in seen_logins:
            errors.append(f"{path.name} Zeile {idx}: Doppeltes login '{login}'.")
            continue
        if email.casefold() in seen_emails:
            errors.append(f"{path.name} Zeile {idx}: Doppelte E-Mail '{email}'.")
            continue
        if display_name.casefold() in seen_names:
            errors.append(f"{path.name} Zeile {idx}: Doppelter display_name '{display_name}'.")
            continue

        seen_logins.add(login.casefold())
        seen_emails.add(email.casefold())
        seen_names.add(display_name.casefold())

        raw_status = (row.get("status") or "active").lower()
        if raw_status not in {"active", "locked", "invited"}:
            errors.append(
                f"{path.name} Zeile {idx}: Ungültiger status '{raw_status}' "
                "(active|locked|invited)."
            )
            continue

        users.append(
            CsvUserSpec(
                login=login,
                first_name=row["first_name"],
                last_name=row["last_name"],
                email=email,
                password=row["password"],
                display_name=display_name,
                admin=_parse_bool(row.get("admin", "")),
                status=raw_status,  # type: ignore[arg-type]
                language=row.get("language", "").strip() or "de",
            )
        )

    return users, errors


def parse_projects_csv(
    path: Path,
    *,
    work_packages_csv: Path | None = None,
    known_user_logins: set[str] | None = None,
    hours_per_workday: float = DEFAULT_HOURS_PER_WORKDAY,
) -> tuple[list[CsvProjectSpec], list[str]]:
    """Parse one row per project and attach work packages from a separate CSV."""
    errors: list[str] = []
    if not path.is_file():
        return [], [f"Projekt-CSV nicht gefunden: {path}"]

    headers, rows = _read_csv_rows(path)
    missing = [col for col in PROJECTS_REQUIRED_COLUMNS if col not in headers]
    if missing:
        return [], [f"Fehlende Spalten in {path.name}: {', '.join(missing)}"]

    grouped: dict[str, CsvProjectSpec] = {}

    for idx, row in enumerate(rows, start=2):
        ident = row.get("project_identifier", "")
        pname = row.get("project_name", "")
        if not ident or not pname:
            errors.append(
                f"{path.name} Zeile {idx}: project_identifier und project_name sind Pflichtfelder."
            )
            continue

        if ident in grouped:
            errors.append(f"{path.name} Zeile {idx}: Doppeltes Projekt '{ident}'.")
            continue
        raw_application_date = row.get("application_submitted_date", "").strip()
        parsed_application_date: date | None = None
        if raw_application_date:
            try:
                parsed_application_date = date.fromisoformat(raw_application_date)
            except ValueError:
                errors.append(
                    f"{path.name} Zeile {idx}: Ungültiges application_submitted_date "
                    f"'{raw_application_date}' (YYYY-MM-DD)."
                )
                continue
        member_login = row.get("member_login", "")
        if not member_login:
            errors.append(f"{path.name} Zeile {idx}: member_login ist Pflichtfeld.")
        elif known_user_logins is not None and member_login.casefold() not in known_user_logins:
            errors.append(
                f"{path.name} Zeile {idx}: member_login '{member_login}' fehlt in users.csv."
            )
        grouped[ident] = CsvProjectSpec(
            project_identifier=ident,
            project_name=pname,
            project_description=row.get("project_description", ""),
            application_submitted_date=parsed_application_date,
            members=[CsvMemberSpec(member_login=member_login, role=DEFAULT_PROJECT_ROLE)]
            if member_login
            else [],
        )

    if work_packages_csv is None:
        work_packages_csv = path.with_name(path.name.replace("projects", "work_packages", 1))
    if not work_packages_csv.is_file():
        errors.append(f"Arbeitspaket-CSV nicht gefunden: {work_packages_csv}")
        return list(grouped.values()), errors
    wp_headers, wp_rows = _read_csv_rows(work_packages_csv)
    wp_missing = [
        col
        for col in WORK_PACKAGES_REQUIRED_COLUMNS
        if col not in wp_headers and not (col == "effort_days" and "effort_hours" in wp_headers)
    ]
    if wp_missing:
        errors.append(f"Fehlende Spalten in {work_packages_csv.name}: {', '.join(wp_missing)}")
        return list(grouped.values()), errors
    wp_seen: dict[str, set[str]] = {ident: set() for ident in grouped}
    for idx, row in enumerate(wp_rows, start=2):
        ident = row.get("project_identifier", "")
        proj = grouped.get(ident)
        if proj is None:
            errors.append(f"{work_packages_csv.name} Zeile {idx}: Unbekanntes Projekt '{ident}'.")
            continue
        wp_ref = row.get("wp_ref", "")
        wp_title = row.get("wp_title", "")
        if not wp_ref or not wp_title:
            errors.append(
                f"{work_packages_csv.name} Zeile {idx}: wp_ref und wp_title sind Pflichtfelder."
            )
            continue
        if wp_ref in wp_seen[ident]:
            errors.append(
                f"{work_packages_csv.name} Zeile {idx}: Doppelte wp_ref '{wp_ref}' "
                f"in Projekt '{ident}'."
            )
            continue
        wp_seen[ident].add(wp_ref)

        wp_type = row.get("wp_type", "") or "Task"
        if wp_type not in {"Task", "Milestone"}:
            errors.append(
                f"{path.name} Zeile {idx}: Ungültiger wp_type '{wp_type}' (Task|Milestone)."
            )
            continue

        effort_days = 0.0
        raw_days = row.get("effort_days", "")
        raw_hours = row.get("effort_hours", "")
        try:
            if raw_days:
                effort_days = float(raw_days)
            elif raw_hours:
                effort_days = float(raw_hours) / hours_per_workday
        except ValueError:
            errors.append(f"{path.name} Zeile {idx}: Ungültiger Aufwandswert.")
            continue
        if effort_days < 0:
            errors.append(f"{path.name} Zeile {idx}: Negativer Aufwand ({effort_days}).")
            continue

        raw_deps = row.get("depends_on", "")
        deps = [d.strip() for d in raw_deps.split(";") if d.strip()] if raw_deps else []

        proj.work_packages.append(
            CsvWorkPackageSpec(
                wp_ref=wp_ref,
                wp_title=wp_title,
                wp_type=wp_type,  # type: ignore[arg-type]
                wp_status=row.get("wp_status", "") or "New",
                effort_days=effort_days,
                wp_description=row.get("wp_description", ""),
                depends_on=deps,
                comment=row.get("comment", ""),
            )
        )

    for ident, proj in grouped.items():
        refs = {wp.wp_ref for wp in proj.work_packages}
        graph: nx.DiGraph[str] = nx.DiGraph()
        for wp in proj.work_packages:
            graph.add_node(wp.wp_ref)
            for dep in wp.depends_on:
                if dep not in refs:
                    errors.append(
                        f"Projekt '{ident}': wp_ref '{wp.wp_ref}' referenziert "
                        f"unbekanntes depends_on '{dep}'."
                    )
                else:
                    graph.add_edge(dep, wp.wp_ref)
        if not nx.is_directed_acyclic_graph(graph):
            errors.append(f"Projekt '{ident}': Zyklische Abhängigkeit in depends_on erkannt.")

    return list(grouped.values()), errors


def _wp_subject(wp: CsvWorkPackageSpec) -> str:
    return clean_subject(wp.wp_title)


def _schedule_fields(wp: CsvWorkPackageSpec, application_date: date) -> dict[str, str | bool]:
    """Set dates for the fixed application timeline and canonical milestones."""
    if wp.wp_type == "Task" and wp.wp_ref in CANONICAL_TASK_REFS:
        scenario_date = add_workdays(application_date, 6)
        start_date, due_date = build_work_package_schedule(scenario_date)[wp.wp_ref]
        return {"startDate": start_date.isoformat(), "dueDate": due_date.isoformat()}
    if wp.wp_ref == "WP-11" and wp.wp_type == "Milestone":
        return {"date": application_date.isoformat()}
    if wp.wp_ref == "WP-12" and wp.wp_type == "Task":
        return {
            "startDate": add_workdays(application_date, 1).isoformat(),
            "dueDate": add_workdays(application_date, 5).isoformat(),
        }
    if wp.wp_ref == "WP-10" and wp.wp_type == "Milestone":
        return {
            "date": (application_date + timedelta(days=63)).isoformat(),
            "scheduleManually": True,
        }
    milestone_offsets = {"WP-14": 11, "WP-15": 24, "WP-16": 32}
    if wp.wp_type == "Milestone" and wp.wp_ref in milestone_offsets:
        scenario_date = add_workdays(application_date, 6)
        return {
            "date": add_workdays(scenario_date, milestone_offsets[wp.wp_ref]).isoformat(),
            "scheduleManually": True,
        }
    return {}


def _href_id(item: dict[str, Any], link_key: str) -> int | None:
    links = item.get("_links")
    if not isinstance(links, dict):
        return None
    target = links.get(link_key)
    if not isinstance(target, dict):
        return None
    href = str(target.get("href") or "").rstrip("/")
    tail = href.rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _add_action(
    report: ProvisioningReport,
    entity_type: Literal[
        "user",
        "project",
        "membership",
        "work_package",
        "relation",
        "comment",
        "server_db",
    ],
    identifier: str,
    status: Literal["planned", "created", "skipped", "updated", "failed"],
    detail: str = "",
) -> None:
    report.actions.append(
        ProvisioningAction(
            entity_type=entity_type,
            identifier=identifier,
            status=status,
            detail=detail,
        )
    )
    if status == "created":
        report.created_count += 1
    elif status == "skipped":
        report.skipped_count += 1
    elif status == "updated":
        report.updated_count += 1
    elif status == "failed":
        report.failed_count += 1


def _plan_dry_run(
    users: list[CsvUserSpec],
    projects: list[CsvProjectSpec],
    *,
    sync_server_db: bool,
    report: ProvisioningReport,
    default_application_date: date,
) -> ProvisioningReport:
    users_by_login = {u.login.casefold(): u for u in users}
    for u in users:
        _add_action(report, "user", u.login, "planned", f"{u.display_name} <{u.email}>")
    for proj in projects:
        _add_action(report, "project", proj.project_identifier, "planned", proj.project_name)
        for m in proj.members:
            _add_action(
                report,
                "membership",
                f"{proj.project_identifier}:{m.member_login}",
                "planned",
                f"Rolle={m.role}",
            )
            if sync_server_db:
                user_spec = users_by_login.get(m.member_login.casefold())
                if user_spec is not None:
                    _add_action(
                        report,
                        "server_db",
                        user_spec.display_name,
                        "planned",
                        f"Projekt={proj.project_identifier}",
                    )
        for wp in proj.work_packages:
            detail = _wp_subject(wp)
            if wp.wp_ref == "WP-10" and wp.wp_type == "Milestone":
                deadline = (
                    proj.application_submitted_date or default_application_date
                ) + timedelta(days=63)
                detail = f"{detail} (Abgabe: {deadline.isoformat()})"
            elif wp.wp_ref == "WP-11" and wp.wp_type == "Milestone":
                application_date = proj.application_submitted_date or default_application_date
                detail = f"{detail} (Einreichung: {application_date.isoformat()})"
            elif wp.wp_ref == "WP-12" and wp.wp_type == "Task":
                application_date = proj.application_submitted_date or default_application_date
                wait_start = add_workdays(application_date, 1)
                wait_end = add_workdays(application_date, 5)
                detail = f"{detail} ({wait_start.isoformat()} bis {wait_end.isoformat()})"
            _add_action(
                report,
                "work_package",
                f"{proj.project_identifier}/{wp.wp_ref}",
                "planned",
                detail,
            )
            for dep in wp.depends_on:
                _add_action(
                    report,
                    "relation",
                    f"{proj.project_identifier}/{wp.wp_ref}<-{dep}",
                    "planned",
                    "follows",
                )
            if wp.comment:
                _add_action(
                    report,
                    "comment",
                    f"{proj.project_identifier}/{wp.wp_ref}",
                    "planned",
                    "Kommentar geplant",
                )
    return report


def provision_from_csv(
    *,
    users_csv: Path | None,
    projects_csv: Path | None,
    work_packages_csv: Path | None = None,
    rest_client: OpenProjectRESTClient | None = None,
    dry_run: bool = False,
    sync_server_db: bool = False,
    server_db: ServerDatabase | None = None,
    hours_per_workday: float = DEFAULT_HOURS_PER_WORKDAY,
    scenario_current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
    remaining_workdays: int = DEFAULT_REMAINING_WORKDAYS,
) -> ProvisioningReport:
    """Validate and idempotently provision OpenProject users, projects, memberships, and WPs."""
    report = ProvisioningReport(dry_run=dry_run)
    if remaining_workdays < 1:
        raise ValueError("remaining_workdays must be >= 1.")
    default_application_date = compute_application_date(scenario_current_date)
    users: list[CsvUserSpec] = []
    projects: list[CsvProjectSpec] = []

    if users_csv is not None:
        users, u_errors = parse_users_csv(users_csv)
        report.validation_errors.extend(u_errors)

    known_logins = {u.login.casefold() for u in users} if users_csv is not None else None
    if projects_csv is not None:
        projects, p_errors = parse_projects_csv(
            projects_csv,
            work_packages_csv=work_packages_csv,
            known_user_logins=known_logins,
            hours_per_workday=hours_per_workday,
        )
        report.validation_errors.extend(p_errors)
        for proj in projects:
            if (
                proj.application_submitted_date is not None
                and proj.application_submitted_date != default_application_date
            ):
                report.validation_errors.append(
                    f"Projekt '{proj.project_identifier}': application_submitted_date muss "
                    f"zum globalen Szenariodatum passen ({default_application_date.isoformat()})."
                )

    if sync_server_db and users_csv is None:
        report.validation_errors.append(
            "--sync-server-db erfordert --users-csv (für display_name)."
        )

    if report.validation_errors:
        return report

    if dry_run:
        return _plan_dry_run(
            users,
            projects,
            sync_server_db=sync_server_db,
            report=report,
            default_application_date=default_application_date,
        )

    if rest_client is None:
        raise ValueError("rest_client is required when dry_run=False.")

    users_by_login_spec = {u.login.casefold(): u for u in users}
    existing_users = rest_client.list_users()
    user_id_by_login: dict[str, int] = {}
    user_id_by_email: dict[str, int] = {}
    for eu in existing_users:
        uid = int(eu["id"])
        if eu.get("login"):
            user_id_by_login[str(eu["login"]).casefold()] = uid
        if eu.get("email"):
            user_id_by_email[str(eu["email"]).casefold()] = uid

    for u in users:
        existing_uid = user_id_by_login.get(u.login.casefold()) or user_id_by_email.get(
            u.email.casefold()
        )
        if existing_uid is not None:
            user_id_by_login[u.login.casefold()] = existing_uid
            _add_action(report, "user", u.login, "skipped", f"Existiert (ID {existing_uid})")
            continue
        try:
            created_u = rest_client.create_user(
                login=u.login,
                first_name=u.first_name,
                last_name=u.last_name,
                email=u.email,
                password=u.password,
                admin=u.admin,
                status=u.status,
                language=u.language,
            )
            uid = int(created_u["id"])
            user_id_by_login[u.login.casefold()] = uid
            _add_action(report, "user", u.login, "created", f"ID {uid}")
        except httpx.HTTPStatusError as exc:
            detail = f"HTTP {exc.response.status_code}"
            try:
                error = exc.response.json()
                if isinstance(error, dict):
                    message = error.get("message")
                    if isinstance(message, str):
                        detail += f": {message.replace(u.password, '[redacted]')}"
                    embedded = error.get("_embedded")
                    if isinstance(embedded, dict):
                        details = embedded.get("details")
                        if isinstance(details, dict) and isinstance(details.get("attribute"), str):
                            detail += f" (Feld: {details['attribute']})"
            except ValueError:
                pass
            _add_action(report, "user", u.login, "failed", detail)
        except Exception as exc:
            _add_action(report, "user", u.login, "failed", str(exc))

    if not projects:
        return report

    existing_projects = {
        str(p.get("identifier") or "").strip(): p for p in rest_client.list_projects()
    }
    project_ids: dict[str, int] = {}
    for proj in projects:
        existing_p = existing_projects.get(proj.project_identifier)
        if existing_p is not None:
            proj_id = int(existing_p["id"])
            _add_action(
                report,
                "project",
                proj.project_identifier,
                "skipped",
                f"Existiert (ID {proj_id})",
            )
        else:
            try:
                created_p = rest_client.create_project(
                    name=proj.project_name,
                    identifier=proj.project_identifier,
                    description=proj.project_description,
                )
                proj_id = int(created_p["id"])
                _add_action(report, "project", proj.project_identifier, "created", f"ID {proj_id}")
            except Exception as exc:
                _add_action(report, "project", proj.project_identifier, "failed", str(exc))
                continue
        project_ids[proj.project_identifier] = proj_id

    if not project_ids:
        return report

    try:
        roles_by_name = {
            str(r.get("name") or "").strip().casefold(): int(r["id"])
            for r in rest_client.list_roles()
            if r.get("id") is not None
        }
        statuses_by_name = {
            str(s.get("name") or "").strip().casefold(): str(s["_links"]["self"]["href"])
            for s in rest_client.list_statuses()
            if isinstance(s.get("_links"), dict)
        }
    except httpx.HTTPStatusError as exc:
        report.validation_errors.append(
            f"OpenProject-Lookups für Rollen oder Status fehlgeschlagen: "
            f"HTTP {exc.response.status_code} ({exc.request.url.path})."
        )
        return report

    for proj in projects:
        if proj.project_identifier not in project_ids:
            continue
        proj_id = project_ids[proj.project_identifier]
        application_date = proj.application_submitted_date or default_application_date

        existing_members = {
            principal_id
            for m in rest_client.list_memberships(proj_id)
            if (principal_id := _href_id(m, "principal")) is not None
        }
        for member in proj.members:
            member_uid = user_id_by_login.get(member.member_login.casefold())
            role_id = roles_by_name.get(member.role.casefold())
            m_key = f"{proj.project_identifier}:{member.member_login}"
            if member_uid is None:
                _add_action(report, "membership", m_key, "failed", "Benutzer-ID nicht gefunden")
                continue
            if role_id is None:
                _add_action(
                    report, "membership", m_key, "failed", f"Rolle '{member.role}' unbekannt"
                )
                continue
            if member_uid in existing_members:
                _add_action(report, "membership", m_key, "skipped", "Bereits Mitglied")
            else:
                try:
                    rest_client.create_membership(proj_id, member_uid, [role_id])
                    existing_members.add(member_uid)
                    _add_action(report, "membership", m_key, "created", f"Rolle={member.role}")
                except Exception as exc:
                    _add_action(report, "membership", m_key, "failed", str(exc))

            if sync_server_db and server_db is not None:
                u_spec = users_by_login_spec.get(member.member_login.casefold())
                if u_spec is not None:
                    try:
                        _, sync_status = server_db.upsert_participant(
                            display_name=u_spec.display_name,
                            project_id=proj_id,
                            project_identifier=proj.project_identifier,
                            project_name=proj.project_name,
                        )
                    except DuplicateDisplayNameError as exc:
                        _add_action(report, "server_db", u_spec.display_name, "failed", str(exc))
                    else:
                        report.synced_participants += 1
                        _add_action(
                            report,
                            "server_db",
                            u_spec.display_name,
                            sync_status,
                            f"Projekt #{proj_id} ({proj.project_identifier})",
                        )

        if not proj.work_packages:
            continue

        types_by_name = {
            str(t.get("name") or "").strip().casefold(): str(t["_links"]["self"]["href"])
            for t in rest_client.list_types(proj_id)
            if isinstance(t.get("_links"), dict)
        }
        existing_wps = rest_client.list_work_packages(proj_id)
        wp_id_by_ref: dict[str, int] = {}
        wp_id_by_subject: dict[str, int] = {}
        for ewp in existing_wps:
            ewp_id = int(ewp["id"])
            subj = str(ewp.get("subject") or "")
            wp_id_by_subject[subj] = ewp_id
            wp_id_by_subject[clean_subject(subj)] = ewp_id
            description_field = ewp.get("description")
            description = (
                str(description_field.get("raw") or "")
                if isinstance(description_field, dict)
                else str(description_field or "")
            )
            if ref := extract_ref(subj, description):
                wp_id_by_ref[ref] = ewp_id

        for wp in proj.work_packages:
            subject = _wp_subject(wp)
            wp_key = f"{proj.project_identifier}/{wp.wp_ref}"
            if wp.wp_ref in wp_id_by_ref or subject in wp_id_by_subject:
                wp_id = wp_id_by_ref.get(wp.wp_ref) or wp_id_by_subject[subject]
                wp_id_by_ref[wp.wp_ref] = wp_id
                schedule_fields = _schedule_fields(wp, application_date)
                if schedule_fields:
                    try:
                        current_wp = rest_client.get_work_package(wp_id)
                        if wp.wp_ref in CANONICAL_TASK_REFS:
                            schedule_fields = {
                                key: value
                                for key, value in schedule_fields.items()
                                if not current_wp.get(key)
                            }
                        if all(
                            current_wp.get(key) == value for key, value in schedule_fields.items()
                        ):
                            _add_action(
                                report, "work_package", wp_key, "skipped", "Termine vorhanden"
                            )
                        else:
                            lock_version = current_wp.get("lockVersion")
                            if not isinstance(lock_version, int):
                                raise ValueError(f"WP {wp_id}: lockVersion fehlt")
                            rest_client.update_work_package(
                                wp_id,
                                {"lockVersion": lock_version, **schedule_fields},
                                project_id=proj_id,
                            )
                            _add_action(
                                report,
                                "work_package",
                                wp_key,
                                "updated",
                                f"Termine {schedule_fields}",
                            )
                    except Exception as exc:
                        _add_action(report, "work_package", wp_key, "failed", str(exc))
                else:
                    _add_action(
                        report, "work_package", wp_key, "skipped", f"Existiert (ID {wp_id})"
                    )
                continue

            type_href = types_by_name.get(wp.wp_type.casefold())
            status_href = statuses_by_name.get(wp.wp_status.casefold())
            links: dict[str, Any] = {}
            if type_href:
                links["type"] = {"href": type_href}
            if status_href:
                links["status"] = {"href": status_href}
            payload: dict[str, Any] = {
                "subject": subject,
                "description": {
                    "format": "markdown",
                    "raw": add_ref_marker(wp.wp_description or wp.wp_title, wp.wp_ref),
                },
            }
            if wp.effort_days > 0:
                payload["estimatedTime"] = hours_to_iso8601(wp.effort_days * hours_per_workday)
            payload.update(_schedule_fields(wp, application_date))
            if links:
                payload["_links"] = links

            try:
                created_wp = rest_client.create_work_package(proj_id, payload)
                wp_id = int(created_wp["id"])
                wp_id_by_ref[wp.wp_ref] = wp_id
                _add_action(report, "work_package", wp_key, "created", f"ID {wp_id}")
            except Exception as exc:
                _add_action(report, "work_package", wp_key, "failed", str(exc))

        for wp in proj.work_packages:
            src_wp_id = wp_id_by_ref.get(wp.wp_ref)
            if src_wp_id is None:
                continue
            for dep_ref in wp.depends_on:
                dep_id = wp_id_by_ref.get(dep_ref)
                rel_key = f"{proj.project_identifier}/{wp.wp_ref}<-{dep_ref}"
                if dep_id is None:
                    _add_action(report, "relation", rel_key, "failed", "Ziel-WP nicht erstellt")
                    continue
                try:
                    rest_client.create_relation(src_wp_id, dep_id, "follows", project_id=proj_id)
                    _add_action(report, "relation", rel_key, "created", "follows")
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 422:
                        _add_action(report, "relation", rel_key, "skipped", "Bereits vorhanden")
                    else:
                        _add_action(report, "relation", rel_key, "failed", str(exc))
                except Exception as exc:
                    _add_action(report, "relation", rel_key, "failed", str(exc))

            if wp.comment:
                c_key = f"{proj.project_identifier}/{wp.wp_ref}"
                try:
                    existing_comments = {
                        str((act.get("comment") or {}).get("raw") or "").strip()
                        for act in rest_client.list_comments(src_wp_id)
                    }
                    if wp.comment.strip() in existing_comments:
                        _add_action(report, "comment", c_key, "skipped", "Bereits vorhanden")
                    else:
                        rest_client.create_comment(src_wp_id, wp.comment, project_id=proj_id)
                        _add_action(report, "comment", c_key, "created", "Kommentar gepostet")
                except Exception as exc:
                    _add_action(report, "comment", c_key, "failed", str(exc))

    return report


def seed_project_from_csv(
    rest_client: OpenProjectRESTClient,
    project_id: int | str,
    project_identifier: str,
    *,
    projects_csv: Path,
    work_packages_csv: Path,
    hours_per_workday: float = DEFAULT_HOURS_PER_WORKDAY,
    current_date: date = DEFAULT_SCENARIO_CURRENT_DATE,
    reset_first: bool = True,
) -> SeedResult | None:
    """Restore one project's personalized work packages, relations, and comments from CSV."""
    projects, errors = parse_projects_csv(
        projects_csv,
        work_packages_csv=work_packages_csv,
        hours_per_workday=hours_per_workday,
    )
    if errors:
        return None
    target_ident = project_identifier.strip().casefold()
    proj = next(
        (item for item in projects if item.project_identifier.strip().casefold() == target_ident),
        None,
    )
    if proj is None or not proj.work_packages:
        return None

    deleted_count = 0
    if reset_first:
        deleted_count = reset_project(rest_client, project_id).deleted_work_packages

    statuses_by_name = {
        str(s.get("name") or "").strip().casefold(): str(s["_links"]["self"]["href"])
        for s in rest_client.list_statuses()
        if isinstance(s.get("_links"), dict)
    }
    types_by_name = {
        str(t.get("name") or "").strip().casefold(): str(t["_links"]["self"]["href"])
        for t in rest_client.list_types(project_id)
        if isinstance(t.get("_links"), dict)
    }
    application_date = proj.application_submitted_date or compute_application_date(current_date)

    wp_ids: dict[str, int] = {}
    for wp in proj.work_packages:
        type_href = types_by_name.get(wp.wp_type.casefold())
        status_href = statuses_by_name.get(wp.wp_status.casefold())
        links: dict[str, Any] = {}
        if type_href:
            links["type"] = {"href": type_href}
        if status_href:
            links["status"] = {"href": status_href}
        payload: dict[str, Any] = {
            "subject": _wp_subject(wp),
            "description": {
                "format": "markdown",
                "raw": add_ref_marker(wp.wp_description or wp.wp_title, wp.wp_ref),
            },
        }
        if wp.effort_days > 0:
            payload["estimatedTime"] = hours_to_iso8601(wp.effort_days * hours_per_workday)
        payload.update(_schedule_fields(wp, application_date))
        if links:
            payload["_links"] = links
        created_wp = rest_client.create_work_package(project_id, payload)
        wp_ids[wp.wp_ref] = int(created_wp["id"])

    created_relations = 0
    for wp in proj.work_packages:
        src_wp_id = wp_ids.get(wp.wp_ref)
        if src_wp_id is None:
            continue
        for dep_ref in wp.depends_on:
            dep_id = wp_ids.get(dep_ref)
            if dep_id is None:
                continue
            rest_client.create_relation(src_wp_id, dep_id, "follows", project_id=project_id)
            created_relations += 1

    created_comments = 0
    for wp in proj.work_packages:
        if not wp.comment:
            continue
        src_wp_id = wp_ids.get(wp.wp_ref)
        if src_wp_id is not None:
            rest_client.create_comment(src_wp_id, wp.comment, project_id=project_id)
            created_comments += 1

    return SeedResult(
        project_id=project_id,
        action="stage_1",
        deleted_work_packages=deleted_count,
        created_work_packages=len(wp_ids),
        created_relations=created_relations,
        created_comments=created_comments,
        work_package_ids=wp_ids,
    )
