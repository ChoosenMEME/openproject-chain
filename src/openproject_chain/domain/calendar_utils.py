"""Workday calendar arithmetic and ISO-8601 duration converters."""

from __future__ import annotations

import re
from datetime import date, timedelta

_ISO8601_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<minutes>\d+(?:\.\d+)?)M)?"
    r"(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$"
)


def is_workday(day: date) -> bool:
    """Return True if day is Monday through Friday."""
    return day.weekday() < 5


def next_workday(day: date) -> date:
    """Return day itself if it is a workday, otherwise the following Monday."""
    current = day
    while not is_workday(current):
        current += timedelta(days=1)
    return current


def add_workdays(start: date, workdays: int) -> date:
    """Advance (or rewind) by a number of Monday-Friday workdays."""
    if workdays == 0:
        return next_workday(start)

    step = 1 if workdays > 0 else -1
    remaining = abs(workdays)
    current = next_workday(start) if workdays > 0 else start
    while remaining > 0:
        current += timedelta(days=step)
        if is_workday(current):
            remaining -= 1
    return current


def workdays_between(start: date, end: date) -> int:
    """Return signed workday step count between start and end."""
    if start == end:
        return 0
    step = 1 if end > start else -1
    current = start
    count = 0
    while current != end:
        current += timedelta(days=step)
        if is_workday(current):
            count += step
    return count


def compute_project_start_date(current_date: date) -> date:
    """Find the beginning of the 15 completed workdays before the scenario day."""
    return add_workdays(next_workday(current_date), -15)


def compute_application_date(current_date: date) -> date:
    """Place submission six workdays before the scenario day, ahead of approval week."""
    return add_workdays(next_workday(current_date), -6)


def compute_deadline_date(current_date: date, remaining_workdays: int = 30) -> date:
    """Compute the fixed deadline; the workday budget does not change this date."""
    if remaining_workdays < 1:
        raise ValueError("remaining_workdays must be >= 1.")
    return compute_application_date(current_date) + timedelta(days=63)


def hours_to_iso8601(hours: float) -> str:
    """Convert effort in hours to an ISO-8601 duration string (e.g. PT8H, PT1H30M)."""
    if hours < 0:
        raise ValueError("hours must be non-negative.")
    total_minutes = round(hours * 60)
    if total_minutes == 0:
        return "PT0H"
    whole_hours, rem_minutes = divmod(total_minutes, 60)
    if whole_hours and rem_minutes:
        return f"PT{whole_hours}H{rem_minutes}M"
    if whole_hours:
        return f"PT{whole_hours}H"
    return f"PT{rem_minutes}M"


def iso8601_to_hours(duration: str | None, hours_per_workday: float = 24.0) -> float:
    """Parse an ISO-8601 duration string (PnDTnHnMnS) into hours.

    OpenProject 18 serializes ``estimatedTime`` using 24-hour ISO-8601 calendar days
    (e.g., 40 hours as ``P1DT16H`` and 48 hours as ``P2D``).
    """
    if hours_per_workday <= 0:
        raise ValueError("hours_per_workday must be > 0.")
    if duration is None:
        return 0.0
    cleaned = duration.strip()
    if not cleaned:
        return 0.0

    match = _ISO8601_DURATION_RE.match(cleaned)
    if match is None:
        raise ValueError(f"Invalid ISO-8601 duration: {duration!r}")

    days_str = match.group("days")
    hours_str = match.group("hours")
    minutes_str = match.group("minutes")
    seconds_str = match.group("seconds")
    if not any((days_str, hours_str, minutes_str, seconds_str)):
        raise ValueError(f"Empty ISO-8601 duration: {duration!r}")

    days = int(days_str) if days_str else 0
    hours = float(hours_str) if hours_str else 0.0
    minutes = float(minutes_str) if minutes_str else 0.0
    seconds = float(seconds_str) if seconds_str else 0.0
    return round(days * hours_per_workday + hours + minutes / 60.0 + seconds / 3600.0, 4)


def days_to_hours(days: float, hours_per_workday: float = 8.0) -> float:
    """Convert workday units (AT) to hours."""
    if days < 0:
        raise ValueError("days must be non-negative.")
    if hours_per_workday <= 0:
        raise ValueError("hours_per_workday must be > 0.")
    return round(days * hours_per_workday, 4)


def hours_to_days(hours: float, hours_per_workday: float = 8.0) -> float:
    """Convert hours to workday units (AT)."""
    if hours < 0:
        raise ValueError("hours must be non-negative.")
    if hours_per_workday <= 0:
        raise ValueError("hours_per_workday must be > 0.")
    return round(hours / hours_per_workday, 4)
