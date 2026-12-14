"""Unit tests for workday calendar arithmetic and ISO-8601 duration converters."""

from __future__ import annotations

from datetime import date

import pytest

from openproject_chain.domain.calendar_utils import (
    add_workdays,
    compute_application_date,
    compute_deadline_date,
    compute_project_start_date,
    days_to_hours,
    hours_to_days,
    hours_to_iso8601,
    is_workday,
    iso8601_to_hours,
    next_workday,
    workdays_between,
)


def test_workday_and_next_workday() -> None:
    assert is_workday(date(2026, 11, 2)) is True  # Monday
    assert is_workday(date(2026, 11, 6)) is True  # Friday
    assert is_workday(date(2026, 11, 7)) is False  # Saturday
    assert is_workday(date(2026, 11, 8)) is False  # Sunday

    assert next_workday(date(2026, 11, 2)) == date(2026, 11, 2)
    assert next_workday(date(2026, 11, 7)) == date(2026, 11, 9)
    assert next_workday(date(2026, 11, 8)) == date(2026, 11, 9)


def test_add_workdays_and_deadline_date() -> None:
    start = date(2026, 11, 2)  # Monday
    assert add_workdays(start, 0) == date(2026, 11, 2)
    assert add_workdays(start, 4) == date(2026, 11, 6)  # Friday
    assert add_workdays(start, 5) == date(2026, 11, 9)  # Next Monday
    assert add_workdays(start, 29) == date(2026, 12, 11)  # 30th workday inclusive
    assert add_workdays(date(2026, 11, 9), -1) == date(2026, 11, 6)

    scenario_today = date(2026, 12, 15)
    assert compute_project_start_date(scenario_today) == date(2026, 11, 24)
    assert compute_application_date(scenario_today) == date(2026, 12, 7)
    assert compute_deadline_date(scenario_today) == date(2027, 2, 8)
    assert compute_deadline_date(scenario_today, 20) == date(2027, 2, 8)
    assert workdays_between(start, date(2026, 12, 11)) == 29
    assert workdays_between(date(2026, 12, 11), start) == -29
    assert workdays_between(start, start) == 0

    with pytest.raises(ValueError):
        compute_deadline_date(scenario_today, 0)


@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (0.0, "PT0H"),
        (8.0, "PT8H"),
        (40.0, "PT40H"),
        (1.5, "PT1H30M"),
        (0.25, "PT15M"),
    ],
)
def test_hours_to_iso8601(hours: float, expected: str) -> None:
    assert hours_to_iso8601(hours) == expected


def test_hours_to_iso8601_negative_raises() -> None:
    with pytest.raises(ValueError):
        hours_to_iso8601(-0.5)


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        (None, 0.0),
        ("", 0.0),
        ("PT0H", 0.0),
        ("PT8H", 8.0),
        ("PT1H30M", 1.5),
        ("PT45M", 0.75),
        ("P2D", 48.0),
        ("P1DT4H", 28.0),
        ("P1DT8H", 32.0),
        ("P1DT16H", 40.0),
        ("PT1800S", 0.5),
    ],
)
def test_iso8601_to_hours(duration: str | None, expected: float) -> None:
    assert iso8601_to_hours(duration) == expected


@pytest.mark.parametrize("bad_duration", ["8H", "P", "PT", "-PT2H", "invalid"])
def test_iso8601_to_hours_invalid_raises(bad_duration: str) -> None:
    with pytest.raises(ValueError):
        iso8601_to_hours(bad_duration)


def test_iso8601_invalid_workday_hours_raises() -> None:
    with pytest.raises(ValueError):
        iso8601_to_hours("PT8H", hours_per_workday=0)


def test_days_hours_conversions() -> None:
    assert days_to_hours(5.0) == 40.0
    assert hours_to_days(40.0) == 5.0

    with pytest.raises(ValueError):
        days_to_hours(-1.0)
    with pytest.raises(ValueError):
        days_to_hours(1.0, hours_per_workday=0.0)
    with pytest.raises(ValueError):
        hours_to_days(-1.0)
    with pytest.raises(ValueError):
        hours_to_days(8.0, hours_per_workday=0.0)
