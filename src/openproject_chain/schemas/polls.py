"""Pydantic schemas and answer validation for the live poll module."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

PollType = Literal["single_choice", "multiple_choice", "scale", "open_text"]
PollStatus = Literal["draft", "open", "closed"]

POLL_TYPES: tuple[PollType, ...] = ("single_choice", "multiple_choice", "scale", "open_text")
POLL_TYPE_LABELS: dict[str, str] = {
    "single_choice": "Einfachauswahl",
    "multiple_choice": "Mehrfachauswahl",
    "scale": "Skala",
    "open_text": "Freitext",
}
POLL_STATUS_LABELS: dict[str, str] = {
    "draft": "Entwurf",
    "open": "Offen",
    "closed": "Geschlossen",
}

MIN_CHOICES = 2
MAX_CHOICES = 12
MAX_SCALE_STEPS = 11
DEFAULT_TEXT_LENGTH = 500
MAX_TEXT_LENGTH = 2000


class InvalidAnswerError(ValueError):
    """Raised when a submitted answer does not match the poll definition."""


class ScaleConfig(BaseModel):
    """Integer scale definition (inclusive bounds) with optional end labels."""

    min: int = 1
    max: int = 5
    min_label: str = Field(default="", max_length=60)
    max_label: str = Field(default="", max_length=60)

    @model_validator(mode="after")
    def _check_bounds(self) -> ScaleConfig:
        if self.max <= self.min:
            raise ValueError("Skala: Maximum muss größer als Minimum sein.")
        if self.max - self.min + 1 > MAX_SCALE_STEPS:
            raise ValueError(f"Skala: höchstens {MAX_SCALE_STEPS} Stufen erlaubt.")
        return self

    @property
    def values(self) -> list[int]:
        """Return all selectable scale values in ascending order."""
        return list(range(self.min, self.max + 1))


class PollCreate(BaseModel):
    """Definition of a poll as accepted by create and import."""

    title: str = Field(min_length=1, max_length=120)
    question: str = Field(min_length=1, max_length=500)
    poll_type: PollType
    options: list[str] = Field(default_factory=list)
    scale: ScaleConfig | None = None
    max_length: int = Field(default=DEFAULT_TEXT_LENGTH, ge=1, le=MAX_TEXT_LENGTH)
    anonymous: bool = False
    show_results_to_clients: bool = False
    sort_order: int | None = None

    @field_validator("title", "question")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Feld darf nicht leer sein.")
        return cleaned

    @model_validator(mode="after")
    def _check_type_specific(self) -> PollCreate:
        if self.poll_type in ("single_choice", "multiple_choice"):
            cleaned = [o.strip() for o in self.options if o.strip()]
            if not MIN_CHOICES <= len(cleaned) <= MAX_CHOICES:
                raise ValueError(
                    f"Auswahlfragen benötigen {MIN_CHOICES} bis {MAX_CHOICES} Antwortoptionen."
                )
            if len({o.casefold() for o in cleaned}) != len(cleaned):
                raise ValueError("Antwortoptionen müssen eindeutig sein.")
            if any(len(o) > 200 for o in cleaned):
                raise ValueError("Antwortoptionen dürfen höchstens 200 Zeichen lang sein.")
            self.options = cleaned
            self.scale = None
        elif self.poll_type == "scale":
            self.options = []
            self.scale = self.scale or ScaleConfig()
        else:
            self.options = []
            self.scale = None
        return self


class PollRecord(BaseModel):
    """Persisted poll as returned to the instructor (and embedded for clients)."""

    id: int
    title: str
    question: str
    poll_type: PollType
    options: list[str] = Field(default_factory=list)
    scale: ScaleConfig | None = None
    max_length: int = DEFAULT_TEXT_LENGTH
    status: PollStatus
    anonymous: bool
    show_results_to_clients: bool
    sort_order: int
    created_at: str
    answered_count: int = 0

    def to_create(self) -> PollCreate:
        """Return an editable definition (used for PATCH merging)."""
        return PollCreate(
            title=self.title,
            question=self.question,
            poll_type=self.poll_type,
            options=list(self.options),
            scale=self.scale,
            max_length=self.max_length,
            anonymous=self.anonymous,
            show_results_to_clients=self.show_results_to_clients,
            sort_order=self.sort_order,
        )


class PollUpdate(BaseModel):
    """Partial update payload for PATCH."""

    title: str | None = None
    question: str | None = None
    poll_type: PollType | None = None
    options: list[str] | None = None
    scale: ScaleConfig | None = None
    max_length: int | None = None
    anonymous: bool | None = None
    show_results_to_clients: bool | None = None
    sort_order: int | None = None


class PollAnswerRequest(BaseModel):
    """Client answer payload; shape depends on the poll type."""

    answer: Any


class PollImportRequest(BaseModel):
    """Bulk import payload."""

    polls: list[PollCreate]


class OptionResult(BaseModel):
    """Aggregated votes for one option / scale value."""

    label: str
    value: int
    count: int
    percent: float


class TextAnswer(BaseModel):
    """One open-text answer; ``author`` is None for anonymous polls."""

    text: str
    author: str | None = None


class PollResults(BaseModel):
    """Aggregated poll results."""

    poll_id: int
    poll_type: PollType
    answered_count: int
    participant_count: int
    options: list[OptionResult] = Field(default_factory=list)
    average: float | None = None
    texts: list[TextAnswer] = Field(default_factory=list)


class ClientPollOut(PollRecord):
    """Poll as seen by a participant, including own answer and released results."""

    my_answer: Any | None = None
    answered: bool = False
    results: PollResults | None = None


def validate_answer(
    poll_type: PollType,
    raw: Any,
    *,
    options: list[str],
    scale: ScaleConfig | None,
    max_length: int,
) -> int | list[int] | str:
    """Validate and normalise a raw answer.

    single_choice -> option index, multiple_choice -> sorted unique indexes,
    scale -> integer value, open_text -> trimmed text.
    """
    if poll_type == "single_choice":
        index = _as_int(raw)
        if not 0 <= index < len(options):
            raise InvalidAnswerError("Ungültige Antwortoption.")
        return index
    if poll_type == "multiple_choice":
        if not isinstance(raw, list) or not raw:
            raise InvalidAnswerError("Bitte mindestens eine Option auswählen.")
        indexes = sorted({_as_int(item) for item in raw})
        if len(indexes) != len(raw):
            raise InvalidAnswerError("Optionen dürfen nicht doppelt ausgewählt werden.")
        if indexes[0] < 0 or indexes[-1] >= len(options):
            raise InvalidAnswerError("Ungültige Antwortoption.")
        return indexes
    if poll_type == "scale":
        value = _as_int(raw)
        cfg = scale or ScaleConfig()
        if not cfg.min <= value <= cfg.max:
            raise InvalidAnswerError(f"Wert muss zwischen {cfg.min} und {cfg.max} liegen.")
        return value
    if not isinstance(raw, str):
        raise InvalidAnswerError("Freitext muss ein Text sein.")
    text = raw.strip()
    if not text:
        raise InvalidAnswerError("Bitte eine Antwort eingeben.")
    if len(text) > max_length:
        raise InvalidAnswerError(f"Antwort darf höchstens {max_length} Zeichen lang sein.")
    return text


def _as_int(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise InvalidAnswerError("Antwort hat ein ungültiges Format.")
    return raw
