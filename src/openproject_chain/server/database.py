"""SQLite persistence layer for the central workshop server."""

from __future__ import annotations

import contextlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel

from openproject_chain.schemas.api import (
    TASK_IDS,
    AvailableProject,
    ClientRunReportRequest,
    InstructorDashboardResponse,
    ParticipantMatrixEntry,
    RunStatus,
    TaskId,
)


class DuplicateDisplayNameError(ValueError):
    """Raised when a participant display_name already exists (case-insensitive)."""


class ProjectUnavailableError(ValueError):
    """Raised when a prepared project has already been claimed or does not exist."""


class ParticipantRecord(BaseModel):
    """Persisted workshop participant record."""

    id: int
    display_name: str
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
                    project_id INTEGER NOT NULL,
                    project_identifier TEXT NOT NULL,
                    project_name TEXT NOT NULL,
                    name_claimed INTEGER NOT NULL DEFAULT 0,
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

    def list_available_projects(self) -> list[AvailableProject]:
        """List projects with an unclaimed participant slot."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT p.project_id, p.project_identifier, p.project_name
                FROM participants AS p
                WHERE p.name_claimed = 0 AND p.session_token_hash IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM participants AS claimed
                    WHERE claimed.project_id = p.project_id AND claimed.name_claimed = 1
                  )
                GROUP BY p.project_id
                ORDER BY p.project_name, p.project_id
                """
            ).fetchall()
        return [AvailableProject.model_validate(dict(row)) for row in rows]

    def claim_project(
        self, project_id: int, display_name: str, session_token_hash: str
    ) -> ParticipantRecord:
        """Atomically bind a chosen name and first session to a prepared project."""
        self._ensure_initialized()
        cleaned = display_name.strip()
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    """
                    SELECT id FROM participants AS p
                    WHERE p.project_id = ? AND p.name_claimed = 0
                      AND p.session_token_hash IS NULL
                      AND NOT EXISTS (
                        SELECT 1 FROM participants AS claimed
                        WHERE claimed.project_id = p.project_id AND claimed.name_claimed = 1
                      )
                    ORDER BY id LIMIT 1
                    """,
                    (project_id,),
                ).fetchone()
                if row is None:
                    raise ProjectUnavailableError("Projekt ist nicht mehr verfügbar.")
                conn.execute(
                    """
                    UPDATE participants
                    SET display_name = ?, display_name_normalized = ?,
                        session_token_hash = ?, name_claimed = 1
                    WHERE id = ?
                    """,
                    (cleaned, cleaned.casefold(), session_token_hash, int(row["id"])),
                )
                participant_id = int(row["id"])
        except sqlite3.IntegrityError as exc:
            raise DuplicateDisplayNameError(
                f"Teilnehmername {cleaned!r} existiert bereits."
            ) from exc
        claimed = self.get_participant_by_id(participant_id)
        assert claimed is not None
        return claimed

    def create_participant(
        self,
        display_name: str,
        project_id: int,
        project_identifier: str | None = None,
        project_name: str | None = None,
        *,
        session_token_hash: str | None = None,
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
                cursor = conn.execute(
                    """
                    INSERT INTO participants (
                        display_name,
                        display_name_normalized,
                        session_token_hash,
                        project_id,
                        project_identifier,
                        project_name,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cleaned,
                        normalized,
                        session_token_hash,
                        project_id,
                        resolved_identifier,
                        resolved_name,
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
                       project_identifier, project_name, created_at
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
                       project_identifier, project_name, created_at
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
                       project_identifier, project_name, created_at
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
                       project_identifier, project_name, created_at
                FROM participants
                ORDER BY id ASC
                """
            ).fetchall()
        return [self._row_to_participant(row) for row in rows]

    def update_participant(
        self,
        participant_id: int,
        *,
        display_name: str | None = None,
        project_id: int | None = None,
        project_identifier: str | None = None,
        project_name: str | None = None,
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
                conn.execute(
                    """
                    UPDATE participants
                    SET display_name = ?,
                        display_name_normalized = ?,
                        project_id = ?,
                        project_identifier = ?,
                        project_name = ?
                    WHERE id = ?
                    """,
                    (
                        new_display_name,
                        new_normalized,
                        new_project_id,
                        new_identifier,
                        new_project_name,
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
        """Clear active session token hash so the participant can log in on a new device."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                "UPDATE participants SET session_token_hash = NULL WHERE id = ?",
                (participant_id,),
            )
            return cursor.rowcount > 0

    def upsert_participant(
        self,
        display_name: str,
        project_id: int,
        project_identifier: str | None = None,
        project_name: str | None = None,
    ) -> tuple[ParticipantRecord, Literal["created", "updated"]]:
        """Sync project metadata without replacing a participant's chosen name."""
        existing = self.get_participant_by_display_name(display_name)
        if existing is None:
            self._ensure_initialized()
            with contextlib.closing(self._connect()) as conn:
                row = conn.execute(
                    """
                    SELECT id, name_claimed FROM participants
                    WHERE project_id = ? ORDER BY name_claimed DESC, id LIMIT 1
                    """,
                    (project_id,),
                ).fetchone()
            if row is not None:
                previous = self.get_participant_by_id(int(row["id"]))
                assert previous is not None
                preserved_name = (
                    previous.display_name if bool(row["name_claimed"]) else display_name
                )
                updated = self.update_participant(
                    int(row["id"]),
                    display_name=preserved_name,
                    project_id=project_id,
                    project_identifier=_default_project_identifier(project_id, project_identifier),
                    project_name=_default_project_name(project_id, project_name),
                )
                assert updated is not None
                return updated, "updated"
            created = self.create_participant(
                display_name=display_name,
                project_id=project_id,
                project_identifier=project_identifier,
                project_name=project_name,
            )
            return created, "created"

        updated = self.update_participant(
            existing.id,
            display_name=display_name,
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
                    project_id=p.project_id,
                    project_identifier=p.project_identifier,
                    project_name=p.project_name,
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
