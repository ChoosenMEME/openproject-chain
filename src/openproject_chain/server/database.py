"""SQLite persistence layer for the central workshop server."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, Field

from openproject_chain.schemas.api import (
    TASK_IDS,
    ClientRunReportRequest,
    CourseProject,
    CourseProjectAccess,
    InstructorDashboardResponse,
    ParticipantMatrixEntry,
    ProjectResetRequestRecord,
    ResetRequestStatus,
    RunStatus,
    TaskId,
)


class DuplicateDisplayNameError(ValueError):
    """Raised when a participant display_name already exists (case-insensitive)."""


class DuplicateProjectAssignmentError(ValueError):
    """Raised when a project is already assigned to another participant."""


class ParticipantRecord(BaseModel):
    """Persisted workshop participant record."""

    id: int
    display_name: str
    openproject_user_id: int | None = None
    openproject_login: str | None = None
    openproject_instance: str | None = None
    access_projects: list[CourseProjectAccess] = Field(default_factory=list)
    project_id: int
    project_identifier: str
    project_name: str
    has_active_session: bool = False
    created_at: str


def _default_project_identifier(project_id: int, raw: str | None) -> str:
    cleaned = (raw or "").strip()
    return cleaned or f"project-{project_id}"


def _default_project_name(project_id: int, raw: str | None) -> str:
    cleaned = (raw or "").strip()
    return cleaned or f"Projekt #{project_id}"


class ServerDatabase:
    """Lazy-initialized SQLite repository for workshop state, participants, and runs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def open_connection(self) -> sqlite3.Connection:
        """Return an initialised connection (foreign keys on); caller must close it."""
        self._ensure_initialized()
        conn = self._connect()
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def check_writable(self) -> None:
        """Verify that the database can be initialized and a write transaction opened."""
        self._ensure_initialized()
        with contextlib.closing(sqlite3.connect(self.db_path, timeout=1)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.rollback()

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS task_states (
                    task_id TEXT PRIMARY KEY,
                    unlocked INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS participants (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    display_name TEXT NOT NULL,
                    display_name_normalized TEXT NOT NULL UNIQUE,
                    session_token_hash TEXT UNIQUE,
                    recovery_token_hash TEXT UNIQUE,
                    project_id INTEGER NOT NULL,
                    project_identifier TEXT NOT NULL,
                    project_name TEXT NOT NULL,
                    project_reserved INTEGER NOT NULL DEFAULT 0,
                    name_claimed INTEGER NOT NULL DEFAULT 0,
                    openproject_user_id INTEGER,
                    openproject_login TEXT,
                    openproject_instance TEXT,
                    access_projects_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS task_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    participant_id INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    is_valid INTEGER,
                    selected_method TEXT,
                    total_effort_days REAL,
                    buffer_days REAL,
                    duration_sec REAL,
                    revision_count INTEGER,
                    summary TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS task_progress (
                    participant_id INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    started_at TEXT,
                    last_run_at TEXT,
                    run_count INTEGER NOT NULL DEFAULT 0,
                    successful_run_count INTEGER NOT NULL DEFAULT 0,
                    completed_at TEXT,
                    last_check_status TEXT,
                    PRIMARY KEY (participant_id, task_id)
                );
                CREATE TABLE IF NOT EXISTS counted_runs (
                    participant_id INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    PRIMARY KEY (participant_id, task_id, run_id)
                );
                CREATE TABLE IF NOT EXISTS task_hints (
                    participant_id INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    hint_number INTEGER NOT NULL CHECK (hint_number BETWEEN 1 AND 3),
                    unlocked_at TEXT NOT NULL,
                    PRIMARY KEY (participant_id, task_id, hint_number)
                );
                CREATE TABLE IF NOT EXISTS task_solutions (
                    participant_id INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    unlocked_at TEXT NOT NULL,
                    PRIMARY KEY (participant_id, task_id)
                );
                CREATE TABLE IF NOT EXISTS polls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    question TEXT NOT NULL,
                    poll_type TEXT NOT NULL CHECK (
                        poll_type IN ('single_choice', 'multiple_choice', 'scale', 'open_text')
                    ),
                    options_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'draft' CHECK (
                        status IN ('draft', 'open', 'closed')
                    ),
                    anonymous INTEGER NOT NULL DEFAULT 0,
                    show_results_to_clients INTEGER NOT NULL DEFAULT 0,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS poll_responses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,
                    participant_id INTEGER NOT NULL,
                    answer_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(poll_id, participant_id)
                );
                CREATE TABLE IF NOT EXISTS project_reset_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    participant_id INTEGER NOT NULL,
                    project_id INTEGER NOT NULL,
                    project_name TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL CHECK (
                        status IN ('requested', 'resetting', 'completed', 'rejected', 'failed')
                    ),
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                """
            )
            columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(participants)")}
            if "name_claimed" not in columns:
                conn.execute(
                    "ALTER TABLE participants ADD COLUMN name_claimed INTEGER NOT NULL DEFAULT 0"
                )
                conn.execute(
                    """
                    UPDATE participants SET name_claimed = 1
                    WHERE session_token_hash IS NOT NULL
                       OR EXISTS (
                         SELECT 1 FROM task_runs WHERE task_runs.participant_id = participants.id
                       )
                       OR EXISTS (
                         SELECT 1 FROM poll_responses
                         WHERE poll_responses.participant_id = participants.id
                       )
                    """
                )
            if "openproject_user_id" not in columns:
                conn.execute("ALTER TABLE participants ADD COLUMN openproject_user_id INTEGER")
            if "openproject_login" not in columns:
                conn.execute("ALTER TABLE participants ADD COLUMN openproject_login TEXT")
            if "openproject_instance" not in columns:
                conn.execute("ALTER TABLE participants ADD COLUMN openproject_instance TEXT")
            if "access_projects_json" not in columns:
                conn.execute(
                    "ALTER TABLE participants ADD COLUMN access_projects_json "
                    "TEXT NOT NULL DEFAULT '[]'"
                )
            if "recovery_token_hash" not in columns:
                conn.execute("ALTER TABLE participants ADD COLUMN recovery_token_hash TEXT")
            if "project_reserved" not in columns:
                conn.execute(
                    "ALTER TABLE participants ADD COLUMN project_reserved "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_participants_recovery_token "
                "ON participants(recovery_token_hash) WHERE recovery_token_hash IS NOT NULL"
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_participants_openproject_identity
                ON participants(openproject_instance, openproject_user_id)
                WHERE openproject_user_id IS NOT NULL
                """
            )
            for task_id in TASK_IDS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO task_states (task_id, unlocked, updated_at)
                    VALUES (?, 0, ?)
                    """,
                    (task_id, now),
                )
        self._initialized = True

    def get_unlocked_tasks(self) -> list[TaskId]:
        """Return unlocked task IDs in canonical order."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute("SELECT task_id FROM task_states WHERE unlocked = 1").fetchall()
        unlocked_set = {str(row["task_id"]) for row in rows}
        return [task_id for task_id in TASK_IDS if task_id in unlocked_set]

    def set_task_unlocked(self, task_id: TaskId, unlocked: bool) -> list[TaskId]:
        """Unlock or lock a task stage and return the updated unlocked list."""
        self._ensure_initialized()
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO task_states (task_id, unlocked, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    unlocked = excluded.unlocked,
                    updated_at = excluded.updated_at
                """,
                (task_id, 1 if unlocked else 0, now),
            )
        return self.get_unlocked_tasks()

    def display_name_exists(self, display_name: str, *, exclude_id: int | None = None) -> bool:
        """Check case-insensitively whether display_name is already registered."""
        self._ensure_initialized()
        normalized = display_name.strip().casefold()
        with contextlib.closing(self._connect()) as conn:
            if exclude_id is None:
                row = conn.execute(
                    "SELECT 1 FROM participants WHERE display_name_normalized = ? LIMIT 1",
                    (normalized,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT 1 FROM participants WHERE display_name_normalized = ? AND id != ? "
                    "LIMIT 1",
                    (normalized, exclude_id),
                ).fetchone()
            return row is not None

    def create_participant(
        self,
        display_name: str,
        project_id: int,
        project_identifier: str | None = None,
        project_name: str | None = None,
        *,
        session_token_hash: str | None = None,
        reserve_project: bool = False,
    ) -> ParticipantRecord:
        """Insert a new participant record, enforcing case-insensitive uniqueness."""
        self._ensure_initialized()
        cleaned = display_name.strip()
        normalized = cleaned.casefold()
        resolved_identifier = _default_project_identifier(project_id, project_identifier)
        resolved_name = _default_project_name(project_id, project_name)
        now = datetime.now(UTC).isoformat()
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                if (
                    project_id > 0
                    and conn.execute(
                        "SELECT 1 FROM participants WHERE project_id = ? LIMIT 1", (project_id,)
                    ).fetchone()
                ):
                    raise DuplicateProjectAssignmentError(
                        f"Projekt #{project_id} ist bereits zugewiesen."
                    )
                cursor = conn.execute(
                    """
                    INSERT INTO participants (
                        display_name,
                        display_name_normalized,
                        session_token_hash,
                        project_id,
                        project_identifier,
                        project_name,
                        project_reserved,
                        name_claimed,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cleaned,
                        normalized,
                        session_token_hash,
                        project_id,
                        resolved_identifier,
                        resolved_name,
                        int(reserve_project),
                        int(session_token_hash is not None),
                        now,
                    ),
                )
                participant_id = int(cursor.lastrowid or 0)
        except sqlite3.IntegrityError as exc:
            raise DuplicateDisplayNameError(
                f"Teilnehmername {cleaned!r} existiert bereits."
            ) from exc

        return ParticipantRecord(
            id=participant_id,
            display_name=cleaned,
            project_id=project_id,
            project_identifier=resolved_identifier,
            project_name=resolved_name,
            has_active_session=session_token_hash is not None,
            created_at=now,
        )

    @staticmethod
    def _row_to_participant(row: sqlite3.Row) -> ParticipantRecord:
        return ParticipantRecord(
            id=int(row["id"]),
            display_name=str(row["display_name"]),
            openproject_user_id=(
                int(row["openproject_user_id"]) if row["openproject_user_id"] is not None else None
            ),
            openproject_login=(
                str(row["openproject_login"]) if row["openproject_login"] is not None else None
            ),
            openproject_instance=(
                str(row["openproject_instance"])
                if row["openproject_instance"] is not None
                else None
            ),
            access_projects=[
                CourseProjectAccess.model_validate(item)
                for item in json.loads(str(row["access_projects_json"]))
            ],
            project_id=int(row["project_id"]),
            project_identifier=str(row["project_identifier"]),
            project_name=str(row["project_name"]),
            has_active_session=row["session_token_hash"] is not None,
            created_at=str(row["created_at"]),
        )

    def get_participant_by_token_hash(self, token_hash: str) -> ParticipantRecord | None:
        """Look up a participant by SHA-256 session token hash."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT id, display_name, session_token_hash, project_id,
                       project_identifier, project_name, created_at,
                       openproject_user_id, openproject_login, openproject_instance,
                       access_projects_json
                FROM participants
                WHERE session_token_hash = ?
                LIMIT 1
                """,
                (token_hash,),
            ).fetchone()
            return self._row_to_participant(row) if row is not None else None

    def get_participant_by_id(self, participant_id: int) -> ParticipantRecord | None:
        """Look up a participant by primary key."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT id, display_name, session_token_hash, project_id,
                       project_identifier, project_name, created_at,
                       openproject_user_id, openproject_login, openproject_instance,
                       access_projects_json
                FROM participants
                WHERE id = ?
                LIMIT 1
                """,
                (participant_id,),
            ).fetchone()
            return self._row_to_participant(row) if row is not None else None

    def get_participant_by_display_name(self, display_name: str) -> ParticipantRecord | None:
        """Look up a participant case-insensitively by display_name."""
        self._ensure_initialized()
        normalized = display_name.strip().casefold()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT id, display_name, session_token_hash, project_id,
                       project_identifier, project_name, created_at,
                       openproject_user_id, openproject_login, openproject_instance,
                       access_projects_json
                FROM participants
                WHERE display_name_normalized = ?
                LIMIT 1
                """,
                (normalized,),
            ).fetchone()
            return self._row_to_participant(row) if row is not None else None

    def list_participants(self) -> list[ParticipantRecord]:
        """List all registered participants ordered by ID."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT id, display_name, session_token_hash, project_id,
                       project_identifier, project_name, created_at,
                       openproject_user_id, openproject_login, openproject_instance,
                       access_projects_json
                FROM participants
                ORDER BY id ASC
                """
            ).fetchall()
        return [self._row_to_participant(row) for row in rows]

    def list_course_projects(self, participant_id: int) -> list[CourseProject]:
        """List project IDs approved on this server, including reservation state."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT project_id, project_identifier, project_name,
                          MAX(CASE WHEN id != ? AND (name_claimed = 1 OR project_reserved = 1)
                                   THEN 1 ELSE 0 END) AS reserved
                   FROM participants WHERE project_id > 0
                   GROUP BY project_id ORDER BY project_name, project_id""",
                (participant_id,),
            ).fetchall()
        return [
            CourseProject(
                project_id=int(row["project_id"]),
                project_identifier=str(row["project_identifier"]),
                project_name=str(row["project_name"]),
            )
            for row in rows
            if not bool(row["reserved"])
        ]

    def assign_course_project(self, participant_id: int, project_id: int) -> ParticipantRecord:
        """Assign only a server-known, unclaimed project without replacing a prior assignment."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT project_id FROM participants WHERE id = ?", (participant_id,)
            ).fetchone()
            if current is None:
                raise ValueError("Teilnehmer nicht gefunden.")
            current_id = int(current["project_id"])
            if current_id > 0 and current_id != project_id:
                raise ValueError("Eine abweichende serverseitige Projektzuordnung besteht bereits.")
            rows = conn.execute(
                """SELECT id, project_identifier, project_name, name_claimed, project_reserved
                   FROM participants WHERE project_id = ? ORDER BY name_claimed DESC, id""",
                (project_id,),
            ).fetchall()
            if not rows:
                raise ValueError("Dieses Projekt ist nicht für das Seminar freigegeben.")
            if any(
                int(row["id"]) != participant_id
                and (bool(row["name_claimed"]) or bool(row["project_reserved"]))
                for row in rows
            ):
                raise ValueError("Dieses Kursprojekt ist bereits einer anderen Person zugewiesen.")
            if current_id == 0:
                project = rows[0]
                conn.execute(
                    """UPDATE participants SET project_id = ?, project_identifier = ?,
                       project_name = ? WHERE id = ?""",
                    (
                        project_id,
                        str(project["project_identifier"]),
                        str(project["project_name"]),
                        participant_id,
                    ),
                )
                conn.execute(
                    "DELETE FROM participants WHERE project_id = ? "
                    "AND id != ? AND name_claimed = 0",
                    (project_id, participant_id),
                )
        updated = self.get_participant_by_id(participant_id)
        assert updated is not None
        return updated

    def update_openproject_identity(
        self,
        participant_id: int,
        user_id: int | None,
        login: str | None,
        instance: str,
        projects: list[CourseProjectAccess] | None = None,
    ) -> ParticipantRecord:
        """Replace or clear a participant's verified OpenProject identity."""
        self._ensure_initialized()
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                cursor = conn.execute(
                    """
                    UPDATE participants
                    SET openproject_user_id = ?, openproject_login = ?,
                        openproject_instance = ?, access_projects_json = ?
                    WHERE id = ?
                    """,
                    (
                        user_id,
                        login,
                        instance if user_id is not None else None,
                        json.dumps([p.model_dump(mode="json") for p in (projects or [])]),
                        participant_id,
                    ),
                )
                if cursor.rowcount == 0:
                    raise ValueError("Teilnehmer nicht gefunden.")
        except sqlite3.IntegrityError as exc:
            raise ValueError("Dieses OpenProject-Konto ist bereits verknüpft.") from exc
        updated = self.get_participant_by_id(participant_id)
        assert updated is not None
        return updated

    def update_participant(
        self,
        participant_id: int,
        *,
        display_name: str | None = None,
        project_id: int | None = None,
        project_identifier: str | None = None,
        project_name: str | None = None,
        reserve_project: bool = False,
    ) -> ParticipantRecord | None:
        """Update a participant's display_name or OpenProject project assignment."""
        existing = self.get_participant_by_id(participant_id)
        if existing is None:
            return None

        new_display_name = (
            display_name.strip() if display_name is not None else existing.display_name
        )
        new_normalized = new_display_name.casefold()
        new_project_id = project_id if project_id is not None else existing.project_id
        new_identifier = (
            _default_project_identifier(new_project_id, project_identifier)
            if project_identifier is not None
            else existing.project_identifier
        )
        new_project_name = (
            _default_project_name(new_project_id, project_name)
            if project_name is not None
            else existing.project_name
        )

        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                if (
                    new_project_id > 0
                    and conn.execute(
                        "SELECT 1 FROM participants WHERE project_id = ? AND id != ? LIMIT 1",
                        (new_project_id, participant_id),
                    ).fetchone()
                ):
                    raise DuplicateProjectAssignmentError(
                        f"Projekt #{new_project_id} ist bereits zugewiesen."
                    )
                conn.execute(
                    """
                    UPDATE participants
                    SET display_name = ?,
                        display_name_normalized = ?,
                        project_id = ?,
                        project_identifier = ?,
                        project_name = ?,
                        project_reserved = CASE WHEN ? THEN 1 ELSE project_reserved END
                    WHERE id = ?
                    """,
                    (
                        new_display_name,
                        new_normalized,
                        new_project_id,
                        new_identifier,
                        new_project_name,
                        int(reserve_project),
                        participant_id,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateDisplayNameError(
                f"Teilnehmername {new_display_name!r} existiert bereits."
            ) from exc

        return self.get_participant_by_id(participant_id)

    def activate_participant_session(
        self,
        participant_id: int,
        session_token_hash: str,
    ) -> ParticipantRecord | None:
        """Bind a new session token hash if no session is currently active."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                """
                UPDATE participants
                SET session_token_hash = ?, name_claimed = 1
                WHERE id = ? AND session_token_hash IS NULL
                """,
                (session_token_hash, participant_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_participant_by_id(participant_id)

    def reset_participant_session(self, participant_id: int) -> bool:
        """Revoke a participant session without allowing a name-based reentry."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                "UPDATE participants SET session_token_hash = NULL, "
                "recovery_token_hash = NULL WHERE id = ?",
                (participant_id,),
            )
            return cursor.rowcount > 0

    def issue_recovery_token(self, participant_id: int, token_hash: str) -> bool:
        """Revoke the old session and bind a single-use recovery code."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                "UPDATE participants SET session_token_hash = NULL, "
                "recovery_token_hash = ?, name_claimed = 1 WHERE id = ?",
                (token_hash, participant_id),
            )
            return cursor.rowcount > 0

    def redeem_recovery_token(
        self, recovery_hash: str, new_session_hash: str
    ) -> ParticipantRecord | None:
        """Exchange a recovery code atomically; concurrent replays cannot succeed."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                """UPDATE participants SET recovery_token_hash = NULL, session_token_hash = ?
                   WHERE recovery_token_hash = ?""",
                (new_session_hash, recovery_hash),
            )
            if cursor.rowcount != 1:
                return None
            row = conn.execute(
                "SELECT id FROM participants WHERE session_token_hash = ?", (new_session_hash,)
            ).fetchone()
        assert row is not None
        return self.get_participant_by_id(int(row["id"]))

    def upsert_participant(
        self,
        display_name: str,
        project_id: int,
        project_identifier: str | None = None,
        project_name: str | None = None,
    ) -> tuple[ParticipantRecord, Literal["created", "updated"]]:
        """Sync project metadata without replacing a participant's chosen name."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT id, name_claimed FROM participants
                   WHERE project_id = ? ORDER BY name_claimed DESC, id LIMIT 1""",
                (project_id,),
            ).fetchone()
        if row is None:
            if self.display_name_exists(display_name):
                raise DuplicateDisplayNameError(
                    f"Der CSV-Name {display_name!r} gehört bereits zu einem anderen Profil."
                )
            return self.create_participant(
                display_name=display_name,
                project_id=project_id,
                project_identifier=project_identifier,
                project_name=project_name,
            ), "created"
        previous = self.get_participant_by_id(int(row["id"]))
        assert previous is not None
        preserved_name = previous.display_name if bool(row["name_claimed"]) else display_name
        updated = self.update_participant(
            previous.id,
            display_name=preserved_name,
            project_id=project_id,
            project_identifier=_default_project_identifier(project_id, project_identifier),
            project_name=_default_project_name(project_id, project_name),
        )
        assert updated is not None
        return updated, "updated"

    def delete_participant(self, participant_id: int) -> bool:
        """Delete a participant and its associated task run metrics."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            for table in (
                "task_progress",
                "counted_runs",
                "task_hints",
                "task_solutions",
                "project_reset_requests",
            ):
                conn.execute(f"DELETE FROM {table} WHERE participant_id = ?", (participant_id,))
            conn.execute(
                "DELETE FROM task_runs WHERE participant_id = ?",
                (participant_id,),
            )
            cursor = conn.execute(
                "DELETE FROM participants WHERE id = ?",
                (participant_id,),
            )
            return cursor.rowcount > 0

    def record_task_run(self, participant_id: int, report: ClientRunReportRequest) -> None:
        """Persist a client-reported workflow run status."""
        self._ensure_initialized()
        now = datetime.now(UTC).isoformat()
        is_valid_int = None if report.is_valid is None else (1 if report.is_valid else 0)
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT OR IGNORE INTO task_progress (participant_id, task_id, started_at)
                   VALUES (?, ?, ?)""",
                (participant_id, report.task_id, now),
            )
            if report.status == "waiting_hitl":
                conn.execute(
                    """UPDATE task_progress SET last_check_status = ?
                       WHERE participant_id = ? AND task_id = ?""",
                    (report.summary or report.status, participant_id, report.task_id),
                )
            elif report.status != "running":
                run_id = report.run_id or f"legacy-{datetime.now(UTC).timestamp()}"
                inserted = conn.execute(
                    """INSERT OR IGNORE INTO counted_runs (participant_id, task_id, run_id)
                       VALUES (?, ?, ?)""",
                    (participant_id, report.task_id, run_id),
                ).rowcount
                if inserted:
                    conn.execute(
                        """UPDATE task_progress SET last_run_at = ?, run_count = run_count + 1,
                           successful_run_count = successful_run_count + ?,
                           completed_at = CASE WHEN ? THEN ? ELSE completed_at END,
                           last_check_status = ? WHERE participant_id = ? AND task_id = ?""",
                        (
                            now,
                            int(report.status == "completed"),
                            int(report.status == "completed"),
                            now,
                            report.summary or report.status,
                            participant_id,
                            report.task_id,
                        ),
                    )
            conn.execute(
                """
                INSERT INTO task_runs (
                    participant_id, task_id, status, is_valid, selected_method,
                    total_effort_days, buffer_days, duration_sec, revision_count,
                    summary, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    participant_id,
                    report.task_id,
                    report.status,
                    is_valid_int,
                    report.selected_method,
                    report.total_effort_days,
                    report.buffer_days,
                    report.duration_sec,
                    report.revision_count,
                    report.summary,
                    now,
                ),
            )

    def unlock_task_help(
        self, participant_id: int, task_id: TaskId, *, hint_number: int | None = None
    ) -> None:
        """Unlock one hint in sequence or the solution; repeat calls are idempotent."""
        self._ensure_initialized()
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._connect()) as conn, conn:
            if hint_number is not None:
                count = conn.execute(
                    "SELECT COUNT(*) FROM task_hints WHERE participant_id = ? AND task_id = ?",
                    (participant_id, task_id),
                ).fetchone()[0]
                if hint_number > count + 1:
                    raise ValueError("Tipps müssen der Reihe nach freigeschaltet werden.")
                conn.execute(
                    """INSERT OR IGNORE INTO task_hints
                       (participant_id, task_id, hint_number, unlocked_at) VALUES (?, ?, ?, ?)""",
                    (participant_id, task_id, hint_number, now),
                )
            else:
                conn.execute(
                    """INSERT OR IGNORE INTO task_solutions
                       (participant_id, task_id, unlocked_at) VALUES (?, ?, ?)""",
                    (participant_id, task_id, now),
                )
            conn.execute(
                """INSERT OR IGNORE INTO task_progress (participant_id, task_id, started_at)
                   VALUES (?, ?, ?)""",
                (participant_id, task_id, now),
            )

    def get_task_help(self, participant_id: int, task_id: TaskId) -> dict[str, Any]:
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            hints = conn.execute(
                """SELECT hint_number, unlocked_at FROM task_hints
                   WHERE participant_id = ? AND task_id = ? ORDER BY hint_number""",
                (participant_id, task_id),
            ).fetchall()
            solution = conn.execute(
                """SELECT unlocked_at FROM task_solutions
                   WHERE participant_id = ? AND task_id = ?""",
                (participant_id, task_id),
            ).fetchone()
        return {
            "hints": [{"number": row[0], "unlocked_at": row[1]} for row in hints],
            "solution_unlocked_at": solution[0] if solution else None,
        }

    def list_learning_progress(self) -> dict[int, dict[str, dict[str, Any]]]:
        """Return per-participant task activity and help timestamps for the instructor."""
        self._ensure_initialized()
        progress: dict[int, dict[str, dict[str, Any]]] = {}
        with contextlib.closing(self._connect()) as conn:
            for row in conn.execute("SELECT * FROM task_progress"):
                progress.setdefault(int(row["participant_id"]), {})[str(row["task_id"])] = {
                    "started_at": row["started_at"],
                    "last_run_at": row["last_run_at"],
                    "run_count": row["run_count"],
                    "successful_run_count": row["successful_run_count"],
                    "completed_at": row["completed_at"],
                    "last_check_status": row["last_check_status"],
                    "hints": [],
                    "solution_unlocked_at": None,
                }
            for row in conn.execute("SELECT * FROM task_hints ORDER BY hint_number"):
                entry = progress.setdefault(int(row["participant_id"]), {}).setdefault(
                    str(row["task_id"]), {"hints": [], "solution_unlocked_at": None}
                )
                entry["hints"].append(
                    {"number": row["hint_number"], "unlocked_at": row["unlocked_at"]}
                )
            for row in conn.execute("SELECT * FROM task_solutions"):
                entry = progress.setdefault(int(row["participant_id"]), {}).setdefault(
                    str(row["task_id"]), {"hints": [], "solution_unlocked_at": None}
                )
                entry["solution_unlocked_at"] = row["unlocked_at"]
        return progress

    def build_dashboard_response(self) -> InstructorDashboardResponse:
        """Assemble the live participant matrix and plenary comparison data."""
        self._ensure_initialized()
        unlocked_tasks = self.get_unlocked_tasks()
        unlocked_set = set(unlocked_tasks)
        participants = self.list_participants()

        with contextlib.closing(self._connect()) as conn:
            run_rows = conn.execute(
                """
                SELECT participant_id, task_id, status, selected_method,
                       total_effort_days, buffer_days
                FROM task_runs
                ORDER BY id ASC
                """
            ).fetchall()

        latest_runs: dict[tuple[int, str], sqlite3.Row] = {}
        plenary_metrics: dict[int, tuple[str | None, float | None, float | None]] = {}
        for row in run_rows:
            pid = int(row["participant_id"])
            tid = str(row["task_id"])
            latest_runs[(pid, tid)] = row
            if tid in {"2B", "2C"} and (
                row["selected_method"] is not None
                or row["total_effort_days"] is not None
                or row["buffer_days"] is not None
            ):
                plenary_metrics[pid] = (
                    row["selected_method"],
                    row["total_effort_days"],
                    row["buffer_days"],
                )

        entries: list[ParticipantMatrixEntry] = []
        for p in participants:
            statuses: dict[TaskId, RunStatus] = {}
            for task_id in TASK_IDS:
                run_row = latest_runs.get((p.id, task_id))
                if run_row is not None:
                    statuses[task_id] = cast(RunStatus, str(run_row["status"]))
                elif task_id in unlocked_set:
                    statuses[task_id] = "ready"
                else:
                    statuses[task_id] = "locked"

            method, effort, buffer_d = plenary_metrics.get(p.id, (None, None, None))
            entries.append(
                ParticipantMatrixEntry(
                    participant_id=p.id,
                    display_name=p.display_name,
                    openproject_login=p.openproject_login,
                    project_id=p.project_id,
                    project_identifier=p.project_identifier,
                    project_name=p.project_name,
                    access_projects=p.access_projects,
                    has_active_session=p.has_active_session,
                    task_statuses=statuses,
                    selected_method=method,
                    total_effort_days=effort,
                    buffer_days=buffer_d,
                )
            )

        return InstructorDashboardResponse(
            unlocked_tasks=unlocked_tasks,
            participants=entries,
        )

    @staticmethod
    def _row_to_reset_request(row: sqlite3.Row) -> ProjectResetRequestRecord:
        return ProjectResetRequestRecord(
            id=int(row["id"]),
            participant_id=int(row["participant_id"]),
            display_name=str(row["display_name"] or ""),
            project_id=int(row["project_id"]),
            project_name=str(row["project_name"] or ""),
            reason=str(row["reason"] or ""),
            status=cast(ResetRequestStatus, str(row["status"])),
            error_message=str(row["error_message"]) if row["error_message"] is not None else None,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            resolved_at=str(row["resolved_at"]) if row["resolved_at"] is not None else None,
        )

    def create_reset_request(
        self,
        participant_id: int,
        project_id: int,
        project_name: str,
        reason: str = "",
    ) -> ProjectResetRequestRecord:
        """Create an OpenProject project reset request, returning any open one idempotently."""
        self._ensure_initialized()
        cleaned_reason = reason.strip()[:200]
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                """
                SELECT r.*, COALESCE(p.display_name, '') AS display_name
                FROM project_reset_requests r
                LEFT JOIN participants p ON p.id = r.participant_id
                WHERE r.participant_id = ? AND r.status IN ('requested', 'resetting')
                ORDER BY r.id DESC LIMIT 1
                """,
                (participant_id,),
            ).fetchone()
            if existing is not None:
                return self._row_to_reset_request(existing)
            cursor = conn.execute(
                """
                INSERT INTO project_reset_requests (
                    participant_id, project_id, project_name, reason,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'requested', ?, ?)
                """,
                (participant_id, project_id, project_name, cleaned_reason, now, now),
            )
            request_id = int(cursor.lastrowid or 0)
        created = self.get_reset_request(request_id)
        assert created is not None
        return created

    def get_reset_request(self, request_id: int) -> ProjectResetRequestRecord | None:
        """Look up a project reset request by ID."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT r.*, COALESCE(p.display_name, '') AS display_name
                FROM project_reset_requests r
                LEFT JOIN participants p ON p.id = r.participant_id
                WHERE r.id = ?
                LIMIT 1
                """,
                (request_id,),
            ).fetchone()
            return self._row_to_reset_request(row) if row is not None else None

    def get_latest_reset_request(self, participant_id: int) -> ProjectResetRequestRecord | None:
        """Return the most recent project reset request for a participant."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT r.*, COALESCE(p.display_name, '') AS display_name
                FROM project_reset_requests r
                LEFT JOIN participants p ON p.id = r.participant_id
                WHERE r.participant_id = ?
                ORDER BY r.id DESC
                LIMIT 1
                """,
                (participant_id,),
            ).fetchone()
            return self._row_to_reset_request(row) if row is not None else None

    def list_reset_requests(self) -> list[ProjectResetRequestRecord]:
        """List all reset requests with open/active requests first, then newest."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT r.*, COALESCE(p.display_name, '') AS display_name
                FROM project_reset_requests r
                LEFT JOIN participants p ON p.id = r.participant_id
                ORDER BY
                    CASE WHEN r.status IN ('requested', 'resetting') THEN 0 ELSE 1 END,
                    r.id DESC
                """
            ).fetchall()
        return [self._row_to_reset_request(row) for row in rows]

    def update_reset_request_status(
        self,
        request_id: int,
        status: ResetRequestStatus,
        *,
        error_message: str | None = None,
    ) -> ProjectResetRequestRecord | None:
        """Update status and resolved timestamp of a project reset request."""
        self._ensure_initialized()
        now = datetime.now(UTC).isoformat()
        resolved_at = now if status in {"completed", "rejected", "failed"} else None
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                """
                UPDATE project_reset_requests
                SET status = ?, error_message = ?, updated_at = ?,
                    resolved_at = COALESCE(?, resolved_at)
                WHERE id = ?
                """,
                (status, error_message, now, resolved_at, request_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_reset_request(request_id)
