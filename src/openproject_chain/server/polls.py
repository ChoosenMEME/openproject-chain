"""SQLite repository, aggregation, export and import for live polls."""

from __future__ import annotations

import contextlib
import csv
import io
import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from openproject_chain.schemas.polls import (
    InvalidAnswerError,
    OptionResult,
    PollCreate,
    PollRecord,
    PollResults,
    PollStatus,
    PollType,
    ScaleConfig,
    TextAnswer,
    validate_answer,
)
from openproject_chain.server.database import ServerDatabase


class PollNotFoundError(LookupError):
    """Raised when a poll id does not exist."""


class PollNotOpenError(RuntimeError):
    """Raised when answering a poll whose status is not 'open'."""


class PollLockedError(RuntimeError):
    """Raised when a structural change is attempted on a poll that already has answers."""


class PollImportError(ValueError):
    """Raised when an import file is malformed."""


def _encode_options(data: PollCreate) -> str:
    if data.poll_type in ("single_choice", "multiple_choice"):
        return json.dumps(data.options, ensure_ascii=False)
    if data.poll_type == "scale":
        return (data.scale or ScaleConfig()).model_dump_json()
    return json.dumps({"max_length": data.max_length})


def _row_to_record(row: sqlite3.Row, answered_count: int) -> PollRecord:
    poll_type: PollType = row["poll_type"]
    parsed: Any = json.loads(row["options_json"])
    options: list[str] = []
    scale: ScaleConfig | None = None
    max_length = 500
    if poll_type in ("single_choice", "multiple_choice"):
        options = [str(item) for item in parsed]
    elif poll_type == "scale":
        scale = ScaleConfig.model_validate(parsed)
    else:
        max_length = int(parsed.get("max_length", 500))
    status: PollStatus = row["status"]
    return PollRecord(
        id=int(row["id"]),
        title=str(row["title"]),
        question=str(row["question"]),
        poll_type=poll_type,
        options=options,
        scale=scale,
        max_length=max_length,
        status=status,
        anonymous=bool(row["anonymous"]),
        show_results_to_clients=bool(row["show_results_to_clients"]),
        sort_order=int(row["sort_order"]),
        created_at=str(row["created_at"]),
        answered_count=answered_count,
    )


_SELECT_POLLS = """
    SELECT p.*, (
        SELECT COUNT(*) FROM poll_responses r
        JOIN participants pt ON pt.id = r.participant_id
        WHERE r.poll_id = p.id
    ) AS answered_count
    FROM polls p
"""


class PollRepository:
    """Persistence and business rules for polls and poll responses."""

    def __init__(self, database: ServerDatabase) -> None:
        self._db = database

    # ---- CRUD -------------------------------------------------------------------------

    def create(self, data: PollCreate) -> PollRecord:
        """Insert a new poll in status 'draft'."""
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._db.open_connection()) as conn, conn:
            sort_order = data.sort_order
            if sort_order is None:
                sort_order = int(
                    conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM polls").fetchone()[0]
                )
            cursor = conn.execute(
                """
                INSERT INTO polls (title, question, poll_type, options_json, status,
                                   anonymous, show_results_to_clients, sort_order, created_at)
                VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?)
                """,
                (
                    data.title,
                    data.question,
                    data.poll_type,
                    _encode_options(data),
                    int(data.anonymous),
                    int(data.show_results_to_clients),
                    sort_order,
                    now,
                ),
            )
            poll_id = int(cursor.lastrowid or 0)
        return self.get(poll_id)

    def get(self, poll_id: int) -> PollRecord:
        """Return a poll or raise PollNotFoundError."""
        with contextlib.closing(self._db.open_connection()) as conn:
            row = conn.execute(_SELECT_POLLS + " WHERE p.id = ?", (poll_id,)).fetchone()
        if row is None:
            raise PollNotFoundError(f"Umfrage {poll_id} nicht gefunden.")
        return _row_to_record(row, int(row["answered_count"]))

    def list_polls(self, statuses: tuple[PollStatus, ...] | None = None) -> list[PollRecord]:
        """Return polls ordered by sort_order, optionally filtered by status."""
        query = _SELECT_POLLS
        params: tuple[str, ...] = ()
        if statuses:
            query += " WHERE p.status IN (" + ",".join("?" for _ in statuses) + ")"
            params = tuple(statuses)
        query += " ORDER BY p.sort_order, p.id"
        with contextlib.closing(self._db.open_connection()) as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_to_record(r, int(r["answered_count"])) for r in rows]

    def update(self, poll_id: int, patch: dict[str, Any]) -> PollRecord:
        """Apply a partial update; type/option changes are blocked once answers exist."""
        current = self.get(poll_id)
        merged = {**current.to_create().model_dump(), **patch}
        new = PollCreate.model_validate(merged)
        structural = ("poll_type", "options", "scale", "max_length")
        old_def = current.to_create()
        if current.answered_count > 0 and any(
            getattr(new, key) != getattr(old_def, key) for key in structural
        ):
            raise PollLockedError(
                "Typ und Antwortoptionen sind gesperrt, solange Antworten vorliegen "
                "(zuerst zurücksetzen)."
            )
        with contextlib.closing(self._db.open_connection()) as conn, conn:
            conn.execute(
                """
                UPDATE polls SET title = ?, question = ?, poll_type = ?, options_json = ?,
                    anonymous = ?, show_results_to_clients = ?, sort_order = ?
                WHERE id = ?
                """,
                (
                    new.title,
                    new.question,
                    new.poll_type,
                    _encode_options(new),
                    int(new.anonymous),
                    int(new.show_results_to_clients),
                    new.sort_order if new.sort_order is not None else current.sort_order,
                    poll_id,
                ),
            )
        return self.get(poll_id)

    def delete(self, poll_id: int) -> None:
        """Delete a poll including its responses."""
        self.get(poll_id)
        with contextlib.closing(self._db.open_connection()) as conn, conn:
            conn.execute("DELETE FROM poll_responses WHERE poll_id = ?", (poll_id,))
            conn.execute("DELETE FROM polls WHERE id = ?", (poll_id,))

    # ---- status -----------------------------------------------------------------------

    def set_status(self, poll_id: int, status: PollStatus) -> PollRecord:
        """Set the poll status (draft/open/closed)."""
        self.get(poll_id)
        with contextlib.closing(self._db.open_connection()) as conn, conn:
            conn.execute("UPDATE polls SET status = ? WHERE id = ?", (status, poll_id))
        return self.get(poll_id)

    def reset(self, poll_id: int) -> PollRecord:
        """Delete all responses and return the poll to 'draft'."""
        self.get(poll_id)
        with contextlib.closing(self._db.open_connection()) as conn, conn:
            conn.execute("DELETE FROM poll_responses WHERE poll_id = ?", (poll_id,))
            conn.execute("UPDATE polls SET status = 'draft' WHERE id = ?", (poll_id,))
        return self.get(poll_id)

    # ---- responses --------------------------------------------------------------------

    def submit_answer(self, poll_id: int, participant_id: int, raw_answer: Any) -> Any:
        """Create or update a participant's answer; only allowed while status == 'open'."""
        poll = self.get(poll_id)
        if poll.status != "open":
            raise PollNotOpenError("Diese Umfrage ist nicht geöffnet.")
        normalised = validate_answer(
            poll.poll_type,
            raw_answer,
            options=poll.options,
            scale=poll.scale,
            max_length=poll.max_length,
        )
        now = datetime.now(UTC).isoformat()
        with contextlib.closing(self._db.open_connection()) as conn, conn:
            conn.execute(
                """
                INSERT INTO poll_responses (poll_id, participant_id, answer_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(poll_id, participant_id) DO UPDATE SET
                    answer_json = excluded.answer_json,
                    updated_at = excluded.updated_at
                """,
                (poll_id, participant_id, json.dumps(normalised, ensure_ascii=False), now),
            )
        return normalised

    def get_answer(self, poll_id: int, participant_id: int) -> Any | None:
        """Return a participant's stored answer or None."""
        with contextlib.closing(self._db.open_connection()) as conn:
            row = conn.execute(
                "SELECT answer_json FROM poll_responses WHERE poll_id = ? AND participant_id = ?",
                (poll_id, participant_id),
            ).fetchone()
        return None if row is None else json.loads(row["answer_json"])

    def participant_count(self) -> int:
        """Number of participants with an active session (the potential audience)."""
        with contextlib.closing(self._db.open_connection()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM participants WHERE session_token_hash IS NOT NULL"
            ).fetchone()
        return int(row[0])

    def _responses(self, poll_id: int) -> list[tuple[str, Any]]:
        with contextlib.closing(self._db.open_connection()) as conn:
            rows = conn.execute(
                """
                SELECT pt.display_name, r.answer_json
                FROM poll_responses r JOIN participants pt ON pt.id = r.participant_id
                WHERE r.poll_id = ? ORDER BY r.updated_at, r.id
                """,
                (poll_id,),
            ).fetchall()
        return [(str(r["display_name"]), json.loads(r["answer_json"])) for r in rows]

    # ---- aggregation ------------------------------------------------------------------

    def aggregate(self, poll_id: int) -> PollResults:
        """Aggregate answers; open-text authors are omitted for anonymous polls."""
        poll = self.get(poll_id)
        responses = self._responses(poll_id)
        total = len(responses)
        pct = (lambda n: round(n * 100 / total, 1)) if total else (lambda _n: 0.0)
        options: list[OptionResult] = []
        average: float | None = None
        texts: list[TextAnswer] = []

        if poll.poll_type in ("single_choice", "multiple_choice"):
            counts = [0] * len(poll.options)
            for _name, answer in responses:
                for idx in answer if isinstance(answer, list) else [answer]:
                    if 0 <= idx < len(counts):
                        counts[idx] += 1
            options = [
                OptionResult(label=label, value=i, count=counts[i], percent=pct(counts[i]))
                for i, label in enumerate(poll.options)
            ]
        elif poll.poll_type == "scale":
            cfg = poll.scale or ScaleConfig()
            by_value = dict.fromkeys(cfg.values, 0)
            for _name, answer in responses:
                if answer in by_value:
                    by_value[answer] += 1
            options = [
                OptionResult(label=str(v), value=v, count=c, percent=pct(c))
                for v, c in by_value.items()
            ]
            if total:
                average = round(sum(v * c for v, c in by_value.items()) / total, 2)
        else:
            texts = [
                TextAnswer(text=str(answer), author=None if poll.anonymous else name)
                for name, answer in responses
            ]

        return PollResults(
            poll_id=poll_id,
            poll_type=poll.poll_type,
            answered_count=total,
            participant_count=max(self.participant_count(), total),
            options=options,
            average=average,
            texts=texts,
        )

    # ---- export / import --------------------------------------------------------------

    def export_json(self, poll_id: int) -> dict[str, Any]:
        """Return poll definition, aggregated results and (pseudonymised) raw responses."""
        poll = self.get(poll_id)
        results = self.aggregate(poll_id)
        rows = [
            {
                "participant": None if poll.anonymous else name,
                "answer": self._readable(poll, answer),
            }
            for name, answer in self._responses(poll_id)
        ]
        return {
            "poll": poll.model_dump(mode="json"),
            "results": results.model_dump(mode="json"),
            "responses": rows,
        }

    def export_csv(self, poll_id: int) -> str:
        """Return CSV (one row per response) with spreadsheet-formula protection."""
        data = self.export_json(poll_id)
        poll = data["poll"]
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["poll_id", "title", "question", "poll_type", "participant", "answer"])
        for row in data["responses"]:
            writer.writerow(
                [
                    _csv_safe(cell)
                    for cell in (
                        poll["id"],
                        poll["title"],
                        poll["question"],
                        poll["poll_type"],
                        row["participant"] or "",
                        row["answer"],
                    )
                ]
            )
        return buffer.getvalue()

    @staticmethod
    def _readable(poll: PollRecord, answer: Any) -> str:
        if poll.poll_type in ("single_choice", "multiple_choice"):
            indexes = answer if isinstance(answer, list) else [answer]
            return "; ".join(poll.options[i] for i in indexes if 0 <= i < len(poll.options))
        return str(answer)

    def import_polls(self, polls: list[PollCreate]) -> list[PollRecord]:
        """Create all polls as drafts (all-or-nothing validation happens before the call)."""
        return [self.create(p) for p in polls]


def _csv_safe(value: Any) -> str:
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def parse_import_payload(raw: bytes | str) -> list[PollCreate]:
    """Parse a JSON import file: either a list of polls or ``{"polls": [...]}``."""
    try:
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
        data = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PollImportError(f"Datei ist kein gültiges JSON: {exc}") from exc
    items = data.get("polls") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise PollImportError('Erwartet wird eine nicht-leere Liste oder {"polls": [...]}.')
    polls: list[PollCreate] = []
    for index, item in enumerate(items, start=1):
        try:
            polls.append(PollCreate.model_validate(item))
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            raise PollImportError(f"Frage {index}: {where or 'Eintrag'} – {first['msg']}") from exc
    return polls


__all__ = [
    "InvalidAnswerError",
    "PollImportError",
    "PollLockedError",
    "PollNotFoundError",
    "PollNotOpenError",
    "PollRepository",
    "parse_import_payload",
]
