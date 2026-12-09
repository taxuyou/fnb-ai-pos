"""Duplicate-confirm guard: fingerprint rules, window boundaries, release, capacity.

Pure logic: no database, no network.
"""

from __future__ import annotations

import pytest

from app.workflows.confirm_guard import (
    DEFAULT_MAX_ENTRIES,
    DEFAULT_TTL_SECONDS,
    DuplicateConfirmGuard,
    GuardFull,
    make_confirm_fingerprint,
)
from tests.conftest import FakeClock

FINGERPRINT = make_confirm_fingerprint("S001", [("P002", 10), ("P001", 5)])


@pytest.fixture
def guard(clock: FakeClock) -> DuplicateConfirmGuard:
    return DuplicateConfirmGuard(clock=clock)


# ── fingerprint ──────────────────────────────────────────────────────────


def test_fingerprint_is_store_plus_sorted_product_quantities():
    assert FINGERPRINT == "S001:P001x5,P002x10"


def test_fingerprint_ignores_item_order():
    assert make_confirm_fingerprint("S001", [("P001", 5), ("P002", 10)]) == FINGERPRINT


def test_fingerprint_changes_with_quantity():
    assert make_confirm_fingerprint("S001", [("P001", 6), ("P002", 10)]) != FINGERPRINT


def test_fingerprint_changes_with_store():
    assert make_confirm_fingerprint("S002", [("P001", 5), ("P002", 10)]) != FINGERPRINT


def test_fingerprint_skips_zero_quantity_lines():
    with_zero = make_confirm_fingerprint("S001", [("P001", 5), ("P002", 10), ("P003", 0)])
    assert with_zero == FINGERPRINT


# ── window ───────────────────────────────────────────────────────────────


def test_defaults_are_30_seconds_and_256_entries():
    assert DEFAULT_TTL_SECONDS == 30.0
    assert DEFAULT_MAX_ENTRIES == 256
    guard = DuplicateConfirmGuard()
    assert (guard.ttl_seconds, guard.max_entries) == (30.0, 256)


def test_lookup_alone_records_nothing(guard):
    assert guard.lookup(FINGERPRINT) is None
    assert guard.lookup(FINGERPRINT) is None
    assert len(guard) == 0


def test_reserve_claims_the_fingerprint_once(guard):
    assert guard.reserve(FINGERPRINT) is True
    assert guard.reserve(FINGERPRINT) is False
    assert len(guard) == 1


def test_lookup_reports_remaining_seconds(guard, clock):
    guard.reserve(FINGERPRINT)
    clock.advance(12.5)
    hit = guard.lookup(FINGERPRINT)
    assert hit is not None
    assert hit.remaining_seconds == 17.5


@pytest.mark.parametrize("elapsed", [0.0, 0.001, 15.0, 29.999])
def test_inside_the_window_is_a_duplicate(guard, clock, elapsed):
    guard.reserve(FINGERPRINT)
    guard.commit(FINGERPRINT, "saved")
    clock.advance(elapsed)
    assert guard.lookup(FINGERPRINT) is not None
    assert guard.reserve(FINGERPRINT) is False


@pytest.mark.parametrize("elapsed", [30.0, 30.001, 31.0, 3600.0])
def test_after_the_window_the_plan_is_accepted_again(guard, clock, elapsed):
    guard.reserve(FINGERPRINT)
    guard.commit(FINGERPRINT, "saved")
    clock.advance(elapsed)
    assert guard.lookup(FINGERPRINT) is None
    assert guard.reserve(FINGERPRINT) is True


def test_rejected_retries_do_not_extend_the_window(guard, clock):
    guard.reserve(FINGERPRINT)
    guard.commit(FINGERPRINT, "saved")
    for _ in range(4):
        clock.advance(6.0)
        assert guard.reserve(FINGERPRINT) is False
    clock.advance(6.0)
    assert guard.reserve(FINGERPRINT) is True


def test_a_different_quantity_is_not_a_duplicate(guard):
    guard.reserve(FINGERPRINT)
    other = make_confirm_fingerprint("S001", [("P001", 6), ("P002", 10)])
    assert guard.lookup(other) is None
    assert guard.reserve(other) is True


# ── commit and release ───────────────────────────────────────────────────


def test_reference_is_empty_until_commit(guard):
    guard.reserve(FINGERPRINT)
    assert guard.lookup(FINGERPRINT).reference is None
    guard.commit(FINGERPRINT, "order-1")
    assert guard.lookup(FINGERPRINT).reference == "order-1"


def test_release_lets_the_retry_through(guard):
    guard.reserve(FINGERPRINT)
    guard.release(FINGERPRINT)
    assert guard.lookup(FINGERPRINT) is None
    assert guard.reserve(FINGERPRINT) is True


def test_release_and_commit_of_unknown_fingerprint_are_harmless(guard):
    guard.release("unknown")
    guard.commit("unknown", "order-1")
    assert len(guard) == 0


def test_commit_does_not_restart_the_window(guard, clock):
    guard.reserve(FINGERPRINT)
    clock.advance(20.0)
    guard.commit(FINGERPRINT, "order-1")
    clock.advance(10.001)
    assert guard.lookup(FINGERPRINT) is None


# ── capacity ─────────────────────────────────────────────────────────────


def test_full_guard_refuses_new_plans_and_keeps_all_live_entries(guard):
    for index in range(DEFAULT_MAX_ENTRIES):
        guard.reserve(f"fp-{index}")
        guard.commit(f"fp-{index}", str(index))
    with pytest.raises(GuardFull):
        guard.reserve("new")
    assert len(guard) == DEFAULT_MAX_ENTRIES
    for index in range(DEFAULT_MAX_ENTRIES):
        assert guard.reserve(f"fp-{index}") is False
        assert guard.lookup(f"fp-{index}").reference == str(index)


def test_capacity_reclaims_only_expired_completed_entries(clock):
    guard = DuplicateConfirmGuard(max_entries=3, clock=clock)
    guard.reserve("in-flight")
    guard.reserve("old")
    guard.commit("old", "first-order")
    clock.advance(12)
    guard.reserve("live")
    guard.commit("live", "second-order")
    clock.advance(18)
    assert guard.reserve("new") is True
    assert guard.lookup("old") is None
    assert guard.lookup("live").remaining_seconds == 12
    assert guard.reserve("in-flight") is False
    with pytest.raises(GuardFull):
        guard.reserve("another")
    guard.release("in-flight")
    assert guard.reserve("another") is True


def test_expired_entries_are_removed_on_access(guard, clock):
    guard.reserve("a")
    guard.reserve("b")
    guard.commit("a", "order-a")
    guard.commit("b", "order-b")
    clock.advance(30.001)
    assert guard.lookup("c") is None
    assert len(guard) == 0


@pytest.mark.parametrize("kwargs", [{"ttl_seconds": 0}, {"ttl_seconds": -1}, {"max_entries": 0}])
def test_invalid_configuration_is_rejected(kwargs):
    with pytest.raises(ValueError):
        DuplicateConfirmGuard(**kwargs)
