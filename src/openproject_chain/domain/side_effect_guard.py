"""4-level side-effect guard, plan hashing, idempotency markers, and tenant isolation."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from openproject_chain.schemas.planning import ProjectPlan

_MARKER_RE = re.compile(r"\[openproject-chain:ref=(?P<ref>[^;\]]+);hash=(?P<hash>[0-9a-fA-F]+)\]")


class SideEffectBlockedError(RuntimeError):
    """Raised when a write operation violates dry_run or human approval gates."""


class AppliedMutationRecord(BaseModel):
    """Persisted audit record for an applied OpenProject write mutation."""

    idempotency_key: str
    thread_id: str
    plan_hash: str
    action: str
    ref_id: str
    openproject_id: int | None = None
    created_at: str


def compute_plan_hash(plan: ProjectPlan) -> str:
    """Compute a deterministic SHA-256 hex digest for a ProjectPlan."""
    payload = plan.model_dump(mode="json")
    work_packages = sorted(
        payload.get("work_packages", []),
        key=lambda item: str(item.get("ref_id", "")),
    )
    for wp in work_packages:
        wp["depends_on"] = sorted(str(dep) for dep in wp.get("depends_on", []))
    payload["work_packages"] = work_packages
    canonical_json = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def short_plan_hash(plan_hash: str, length: int = 12) -> str:
    """Return a short prefix of a plan hash for anti-duplicate markers."""
    return plan_hash[:length]


def build_idempotency_marker(ref_id: str, plan_hash: str) -> str:
    """Build the anti-duplicate marker embedded in newly created work packages."""
    return f"[openproject-chain:ref={ref_id};hash={short_plan_hash(plan_hash)}]"


def append_marker_to_description(description: str, ref_id: str, plan_hash: str) -> str:
    """Append the anti-duplicate marker idempotently to a work package description."""
    marker = build_idempotency_marker(ref_id, plan_hash)
    if marker in description:
        return description
    cleaned = description.rstrip()
    if not cleaned:
        return marker
    return f"{cleaned}\n\n{marker}"


def extract_marker(description: str) -> tuple[str, str] | None:
    """Extract (ref_id, short_hash) from a work package description if present."""
    match = _MARKER_RE.search(description)
    if match is None:
        return None
    return match.group("ref"), match.group("hash")


def build_idempotency_key(thread_id: str, plan_hash: str, action: str, ref_id: str) -> str:
    """Build a deterministic idempotency key for a single OpenProject mutation."""
    return f"{thread_id}:{plan_hash}:{action}:{ref_id}"


def assert_write_allowed(execution_mode: str, approval_status: str) -> None:
    """Enforce dry_run and human_approval gates before any OpenProject write."""
    if execution_mode != "live_write":
        raise SideEffectBlockedError(
            f"Write blocked: execution_mode is {execution_mode!r} (requires 'live_write')."
        )
    if approval_status != "approve":
        raise SideEffectBlockedError(
            f"Write blocked: approval_status is {approval_status!r} (requires 'approve')."
        )


def assert_project_scope(target_project_id: int | str, assigned_project_id: int | str) -> None:
    """Enforce tenant isolation: block writes outside the participant's assigned project."""
    if str(target_project_id).strip() != str(assigned_project_id).strip():
        raise PermissionError(
            f"Write outside assigned project {assigned_project_id!r} "
            f"(target={target_project_id!r}) is forbidden."
        )


class SideEffectGuard:
    """SQLite-backed audit log preventing duplicate OpenProject mutations."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS applied_mutations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    thread_id TEXT NOT NULL,
                    plan_hash TEXT NOT NULL,
                    action TEXT NOT NULL,
                    ref_id TEXT NOT NULL,
                    openproject_id INTEGER,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_applied_mutations_thread_hash
                ON applied_mutations (thread_id, plan_hash)
                """
            )

    def is_mutation_applied(self, idempotency_key: str) -> bool:
        """Return True if an idempotency_key has already been recorded."""
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM applied_mutations WHERE idempotency_key = ? LIMIT 1",
                (idempotency_key,),
            ).fetchone()
            return row is not None

    def has_applied_plan(self, thread_id: str, plan_hash: str) -> bool:
        """Return True if any mutation for (thread_id, plan_hash) has already been recorded."""
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM applied_mutations WHERE thread_id = ? AND plan_hash = ? LIMIT 1",
                (thread_id, plan_hash),
            ).fetchone()
            return row is not None

    def record_mutation(
        self,
        thread_id: str,
        plan_hash: str,
        action: str,
        ref_id: str,
        openproject_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> bool:
        """Record an applied mutation. Returns False (no-op) if key already exists."""
        key = idempotency_key or build_idempotency_key(thread_id, plan_hash, action, ref_id)
        created_at = datetime.now(UTC).isoformat()
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO applied_mutations (
                    idempotency_key, thread_id, plan_hash, action, ref_id, openproject_id,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (key, thread_id, plan_hash, action, ref_id, openproject_id, created_at),
            )
            return cursor.rowcount > 0

    def list_mutations(self, thread_id: str | None = None) -> list[AppliedMutationRecord]:
        """List recorded mutations, optionally filtered by thread_id."""
        with contextlib.closing(self._connect()) as conn:
            if thread_id is None:
                rows = conn.execute(
                    """
                    SELECT idempotency_key, thread_id, plan_hash, action, ref_id,
                           openproject_id, created_at
                    FROM applied_mutations
                    ORDER BY id ASC
                    """
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT idempotency_key, thread_id, plan_hash, action, ref_id,
                           openproject_id, created_at
                    FROM applied_mutations
                    WHERE thread_id = ?
                    ORDER BY id ASC
                    """,
                    (thread_id,),
                ).fetchall()
        return [
            AppliedMutationRecord(
                idempotency_key=str(row["idempotency_key"]),
                thread_id=str(row["thread_id"]),
                plan_hash=str(row["plan_hash"]),
                action=str(row["action"]),
                ref_id=str(row["ref_id"]),
                openproject_id=row["openproject_id"],
                created_at=str(row["created_at"]),
            )
            for row in rows
        ]
