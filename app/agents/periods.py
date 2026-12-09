"""Pure calendar-aware period resolver shared by sales handlers.

All relative periods are anchored to the store's latest business date ``D``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

VALID_RELATIVE_PERIODS: frozenset[str] = frozenset(
    {"today", "yesterday", "this_week", "last_week", "this_month", "last_month"}
)


@dataclass(frozen=True)
class DateRange:
    """Inclusive date span ``[start, end]``."""

    start: date
    end: date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def format(self) -> str:
        if self.start == self.end:
            return self.start.isoformat()
        return f"{self.start.isoformat()} ~ {self.end.isoformat()}"

    def as_dict(self) -> dict[str, str]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}


@dataclass(frozen=True)
class ResolvedPeriod:
    """Current query window, comparison window, and Korean labels."""

    key: str | None
    current: DateRange
    previous: DateRange
    label: str
    previous_label: str


def resolve_period(latest: date, relative_period: str | None = None) -> ResolvedPeriod:
    """Resolve ``relative_period`` against anchor date ``latest``.

    ``relative_period=None`` yields the default rolling 7-day window and the
    preceding 7 days. Raises ``ValueError`` for unrecognized non-empty keys.
    """

    if relative_period is None:
        start = latest - timedelta(days=6)
        prev_end = start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=6)
        return ResolvedPeriod(
            key=None,
            current=DateRange(start, latest),
            previous=DateRange(prev_start, prev_end),
            label="최근 7일",
            previous_label="그 전 7일",
        )

    if relative_period == "today":
        prev = latest - timedelta(days=7)
        return ResolvedPeriod(
            key="today",
            current=DateRange(latest, latest),
            previous=DateRange(prev, prev),
            label="최근 영업일",
            previous_label="1주 전 같은 요일",
        )

    if relative_period == "yesterday":
        target = latest - timedelta(days=1)
        prev = target - timedelta(days=7)
        return ResolvedPeriod(
            key="yesterday",
            current=DateRange(target, target),
            previous=DateRange(prev, prev),
            label="전일",
            previous_label="1주 전 같은 요일",
        )

    if relative_period == "this_week":
        monday = latest - timedelta(days=latest.weekday())
        prev_start = monday - timedelta(days=7)
        prev_end = prev_start + timedelta(days=latest.weekday())
        return ResolvedPeriod(
            key="this_week",
            current=DateRange(monday, latest),
            previous=DateRange(prev_start, prev_end),
            label="이번 주",
            previous_label="지난주 같은 기간",
        )

    if relative_period == "last_week":
        this_monday = latest - timedelta(days=latest.weekday())
        start = this_monday - timedelta(days=7)
        end = this_monday - timedelta(days=1)
        return ResolvedPeriod(
            key="last_week",
            current=DateRange(start, end),
            previous=DateRange(start - timedelta(days=7), end - timedelta(days=7)),
            label="지난주",
            previous_label="전전주",
        )

    if relative_period == "this_month":
        start = latest.replace(day=1)
        prev_month_last = start - timedelta(days=1)
        prev_start = prev_month_last.replace(day=1)
        prev_end = prev_start.replace(day=min(latest.day, prev_month_last.day))
        return ResolvedPeriod(
            key="this_month",
            current=DateRange(start, latest),
            previous=DateRange(prev_start, prev_end),
            label="이번 달",
            previous_label="지난달 같은 기간",
        )

    if relative_period == "last_month":
        this_month_first = latest.replace(day=1)
        end = this_month_first - timedelta(days=1)
        start = end.replace(day=1)
        prev_end = start - timedelta(days=1)
        prev_start = prev_end.replace(day=1)
        return ResolvedPeriod(
            key="last_month",
            current=DateRange(start, end),
            previous=DateRange(prev_start, prev_end),
            label="지난달",
            previous_label="그 전달",
        )

    raise ValueError(f"Unsupported relative_period: {relative_period!r}")
