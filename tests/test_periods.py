"""Unit tests for the shared calendar-aware period resolver."""

from __future__ import annotations

from datetime import date

import pytest

from app.agents.periods import VALID_RELATIVE_PERIODS, resolve_period


def test_default_period_is_rolling_seven_days():
    resolved = resolve_period(date(2025, 3, 11), None)
    assert resolved.key is None
    assert (resolved.current.start, resolved.current.end) == (date(2025, 3, 5), date(2025, 3, 11))
    assert (resolved.previous.start, resolved.previous.end) == (
        date(2025, 2, 26),
        date(2025, 3, 4),
    )
    assert resolved.current.days == 7
    assert resolved.previous.days == 7
    assert resolved.current.format() == "2025-03-05 ~ 2025-03-11"
    assert resolved.label == "최근 7일"


@pytest.mark.parametrize(
    ("key", "cur_start", "cur_end", "prev_start", "prev_end"),
    [
        ("today", date(2025, 3, 11), date(2025, 3, 11), date(2025, 3, 4), date(2025, 3, 4)),
        ("yesterday", date(2025, 3, 10), date(2025, 3, 10), date(2025, 3, 3), date(2025, 3, 3)),
        ("this_week", date(2025, 3, 10), date(2025, 3, 11), date(2025, 3, 3), date(2025, 3, 4)),
        ("last_week", date(2025, 3, 3), date(2025, 3, 9), date(2025, 2, 24), date(2025, 3, 2)),
        ("this_month", date(2025, 3, 1), date(2025, 3, 11), date(2025, 2, 1), date(2025, 2, 11)),
        ("last_month", date(2025, 2, 1), date(2025, 2, 28), date(2025, 1, 1), date(2025, 1, 31)),
    ],
)
def test_all_six_relative_periods_on_midweek_date(key, cur_start, cur_end, prev_start, prev_end):
    assert key in VALID_RELATIVE_PERIODS
    resolved = resolve_period(date(2025, 3, 11), key)  # Tuesday
    assert resolved.key == key
    assert (resolved.current.start, resolved.current.end) == (cur_start, cur_end)
    assert (resolved.previous.start, resolved.previous.end) == (prev_start, prev_end)
    assert resolved.label
    assert resolved.previous_label


def test_monday_anchor_boundaries():
    monday = date(2025, 3, 10)  # Monday
    this_week = resolve_period(monday, "this_week")
    assert (this_week.current.start, this_week.current.end) == (monday, monday)
    assert (this_week.previous.start, this_week.previous.end) == (
        date(2025, 3, 3),
        date(2025, 3, 3),
    )

    last_week = resolve_period(monday, "last_week")
    assert (last_week.current.start, last_week.current.end) == (
        date(2025, 3, 3),
        date(2025, 3, 9),
    )
    assert (last_week.previous.start, last_week.previous.end) == (
        date(2025, 2, 24),
        date(2025, 3, 2),
    )


def test_sunday_anchor_this_week_covers_full_seven_days():
    sunday = date(2025, 3, 9)  # Sunday
    this_week = resolve_period(sunday, "this_week")
    assert (this_week.current.start, this_week.current.end) == (
        date(2025, 3, 3),
        date(2025, 3, 9),
    )
    assert (this_week.previous.start, this_week.previous.end) == (
        date(2025, 2, 24),
        date(2025, 3, 2),
    )


@pytest.mark.parametrize(
    ("anchor", "prev_end"),
    [
        (date(2025, 3, 31), date(2025, 2, 28)),  # non-leap Feb clamped to 28
        (date(2024, 3, 31), date(2024, 2, 29)),  # leap Feb clamped to 29
        (date(2025, 5, 31), date(2025, 4, 30)),  # 30-day April clamped to 30
    ],
)
def test_this_month_clamps_previous_month_when_shorter(anchor, prev_end):
    resolved = resolve_period(anchor, "this_month")
    assert resolved.current.start == anchor.replace(day=1)
    assert resolved.current.end == anchor
    assert resolved.previous.start == prev_end.replace(day=1)
    assert resolved.previous.end == prev_end


def test_year_boundary_for_month_periods():
    jan = date(2025, 1, 15)
    this_month = resolve_period(jan, "this_month")
    assert (this_month.current.start, this_month.current.end) == (
        date(2025, 1, 1),
        date(2025, 1, 15),
    )
    assert (this_month.previous.start, this_month.previous.end) == (
        date(2024, 12, 1),
        date(2024, 12, 15),
    )

    last_month = resolve_period(jan, "last_month")
    assert (last_month.current.start, last_month.current.end) == (
        date(2024, 12, 1),
        date(2024, 12, 31),
    )
    assert (last_month.previous.start, last_month.previous.end) == (
        date(2024, 11, 1),
        date(2024, 11, 30),
    )

    feb_first = date(2025, 2, 1)
    feb_last = resolve_period(feb_first, "last_month")
    assert (feb_last.current.start, feb_last.current.end) == (date(2025, 1, 1), date(2025, 1, 31))
    assert (feb_last.previous.start, feb_last.previous.end) == (
        date(2024, 12, 1),
        date(2024, 12, 31),
    )


def test_unknown_relative_period_raises_value_error():
    with pytest.raises(ValueError, match="Unsupported relative_period"):
        resolve_period(date(2025, 3, 11), "next_year")


def test_single_day_range_formats_without_tilde_and_multi_day_keeps_tilde():
    today = resolve_period(date(2025, 3, 11), "today")
    assert today.current.format() == "2025-03-11"
    assert today.previous.format() == "2025-03-04"

    monday_week = resolve_period(date(2025, 3, 10), "this_week")
    assert monday_week.current.format() == "2025-03-10"
    assert monday_week.previous.format() == "2025-03-03"

    last_week = resolve_period(date(2025, 3, 11), "last_week")
    assert last_week.current.format() == "2025-03-03 ~ 2025-03-09"
