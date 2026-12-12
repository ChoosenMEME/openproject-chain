"""SQLite persistence layer for the central workshop server."""

from __future__ import annotations

import contextlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from pydantic import BaseModel

from openproject_chain.schemas.api import (
    TASK_IDS,
    ClientRunReportRequest,
    InstructorDashboardResponse,
    ParticipantMatrixEntry,
    RunStatus,
    TaskId,
)


class DuplicateDisplayNameError(ValueError):
    """Raised when a participant display_name already exists (case-insensitive)."""


class ParticipantRecord(BaseModel):
    """Persisted workshop participant record."""

    id: int
    display_name: str
    project_id: int
    project_identifier: str
    project_name: str
    created_at: str


class PoolProjectRecord(BaseModel):
    """Pre-provisioned OpenProject project from the pool."""

    id: int
    project_id: int
    project_identifier: str
    project_name: str
    assigned_participant_id: int | None = None


class ServerDatabase:
    """Lazy-initialized SQLite repository for workshop state, participants, and runs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS task_states (
                    task_id TEXT PRIMARY KEY,
                    unlocked INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS participants (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    display_name TEXT NOT NULL,
                    display_name_normalized TEXT NOT NULL UNIQUE,
                    session_token_hash TEXT NOT NULL UNIQUE,
                    project_id INTEGER NOT NULL,
                    project_identifier TEXT NOT NULL,
                    project_name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS project_pool (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL UNIQUE,
                    project_identifier TEXT NOT NULL,
                    project_name TEXT NOT NULL,
                    assigned_participant_id INTEGER
                );
                CREATE TABLE IF NOT EXISTS reconnect_codes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    participant_id INTEGER NOT NULL,
                    code_hash TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0,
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
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('registration_open', 'true')"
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

    def is_registration_open(self) -> bool:
        """Return True if client self-registration is currently open."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'registration_open'"
            ).fetchone()
            return row is None or str(row["value"]).lower() == "true"

    def set_registration_open(self, is_open: bool) -> bool:
        """Update registration_open setting and return the new value."""
        self._ensure_initialized()
        val = "true" if is_open else "false"
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES ('registration_open', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (val,),
            )
        return is_open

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

    def display_name_exists(self, display_name: str) -> bool:
        """Check case-insensitively whether display_name is already registered."""
        self._ensure_initialized()
        normalized = display_name.strip().casefold()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM participants WHERE display_name_normalized = ? LIMIT 1",
                (normalized,),
            ).fetchone()
            return row is not None

    def create_participant(
        self,
        display_name: str,
        session_token_hash: str,
        project_id: int,
        project_identifier: str,
        project_name: str,
    ) -> ParticipantRecord:
        """Insert a new participant record, enforcing case-insensitive uniqueness."""
        self._ensure_initialized()
        cleaned = display_name.strip()
        normalized = cleaned.casefold()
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
                        project_identifier,
                        project_name,
                        now,
                    ),
                )
                participant_id = int(cursor.lastrowid or 0)
        except sqlite3.IntegrityError as exc:
            raise DuplicateDisplayNameError(
                f"Display name {cleaned!r} is already registered."
            ) from exc

        return ParticipantRecord(
            id=participant_id,
            display_name=cleaned,
            project_id=project_id,
            project_identifier=project_identifier,
            project_name=project_name,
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
            created_at=str(row["created_at"]),
        )

    def get_participant_by_token_hash(self, token_hash: str) -> ParticipantRecord | None:
        """Look up a participant by SHA-256 session token hash."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT id, display_name, project_id, project_identifier, project_name, created_at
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
                SELECT id, display_name, project_id, project_identifier, project_name, created_at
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
                SELECT id, display_name, project_id, project_identifier, project_name, created_at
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
                SELECT id, display_name, project_id, project_identifier, project_name, created_at
                FROM participants
                ORDER BY id ASC
                """
            ).fetchall()
        return [self._row_to_participant(row) for row in rows]

    def delete_participant(self, participant_id: int) -> bool:
        """Delete a participant, release any pool project, and clean up child rows."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE project_pool SET assigned_participant_id = NULL "
                "WHERE assigned_participant_id = ?",
                (participant_id,),
            )
            conn.execute(
                "DELETE FROM reconnect_codes WHERE participant_id = ?",
                (participant_id,),
            )
            conn.execute(
                "DELETE FROM task_runs WHERE participant_id = ?",
                (participant_id,),
            )
            cursor = conn.execute(
                "DELETE FROM participants WHERE id = ?",
                (participant_id,),
            )
            return cursor.rowcount > 0

    def add_pool_project(
        self,
        project_id: int,
        project_identifier: str,
        project_name: str,
    ) -> None:
        """Register a pre-created OpenProject project into the assignment pool."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO project_pool (
                    project_id, project_identifier, project_name, assigned_participant_id
                ) VALUES (?, ?, ?, NULL)
                """,
                (project_id, project_identifier, project_name),
            )

    def claim_pool_project(self) -> PoolProjectRecord | None:
        """Return the next unassigned project from project_pool, if any."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT id, project_id, project_identifier, project_name, assigned_participant_id
                FROM project_pool
                WHERE assigned_participant_id IS NULL
                ORDER BY id ASC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            return PoolProjectRecord(
                id=int(row["id"]),
                project_id=int(row["project_id"]),
                project_identifier=str(row["project_identifier"]),
                project_name=str(row["project_name"]),
                assigned_participant_id=row["assigned_participant_id"],
            )

    def bind_pool_project(self, project_id: int, participant_id: int) -> None:
        """Mark a pool project as assigned to a participant."""
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE project_pool SET assigned_participant_id = ? WHERE project_id = ?",
                (participant_id, project_id),
            )

    def create_reconnect_code(
        self,
        participant_id: int,
        code_hash: str,
        expires_at: datetime,
    ) -> None:
        """Store a hashed 6-digit one-time reconnect code."""
        self._ensure_initialized()
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO reconnect_codes (
                    participant_id, code_hash, expires_at, used, created_at
                ) VALUES (?, ?, ?, 0, ?)
                """,
                (participant_id, code_hash, expires_at.isoformat(), now),
            )

    def redeem_reconnect_code(
        self,
        display_name: str,
        code_hash: str,
        new_session_token_hash: str,
        *,
        now: datetime | None = None,
    ) -> ParticipantRecord | None:
        """Verify and consume a one-time reconnect code, rotating the bearer token hash."""
        self._ensure_initialized()
        participant = self.get_participant_by_display_name(display_name)
        if participant is None:
            return None

        current_time = now or datetime.now(UTC)
        with contextlib.closing(self._connect()) as conn, conn:
            row = conn.execute(
                """
                SELECT id, expires_at
                FROM reconnect_codes
                WHERE participant_id = ? AND code_hash = ? AND used = 0
                ORDER BY id DESC
                LIMIT 1
                """,
                (participant.id, code_hash),
            ).fetchone()
            if row is None:
                return None
            expires_at = datetime.fromisoformat(str(row["expires_at"]))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if current_time > expires_at:
                return None

            conn.execute(
                "UPDATE reconnect_codes SET used = 1 WHERE id = ?",
                (int(row["id"]),),
            )
            conn.execute(
                "UPDATE participants SET session_token_hash = ? WHERE id = ?",
                (new_session_token_hash, participant.id),
            )
        return participant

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
        registration_open = self.is_registration_open()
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
                    task_statuses=statuses,
                    selected_method=method,
                    total_effort_days=effort,
                    buffer_days=buffer_d,
                )
            )

        return InstructorDashboardResponse(
            registration_open=registration_open,
            unlocked_tasks=unlocked_tasks,
            participants=entries,
        )
