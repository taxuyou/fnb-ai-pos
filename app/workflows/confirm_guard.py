"""Duplicate-submit guard for order confirmation.

A confirmed order plan is remembered by fingerprint for a fixed window
(30 seconds by default). A second confirmation of the same plan inside the
window is answered as a duplicate instead of being saved again. This absorbs
double clicks and client retries on the confirm button.

How it is used (see ``OrderApprovalService.confirm``):

1. ``lookup``  - is this plan already in the window? -> answer DUPLICATE.
2. ``reserve`` - claim the fingerprint *before* the write, so two requests
   arriving together cannot both pass.
3. ``commit``  - the write succeeded; attach the order id.
   ``release`` - the write failed; forget the fingerprint so a retry is allowed.

Scope and limits:

* The fingerprint is the store id plus the sorted ``product x quantity`` pairs.
  The same products with a different quantity are a different plan.
* The window starts at ``reserve`` and expires at ``ttl_seconds``. In-flight
  writes keep their reservation until commit or release, even past the TTL.
  When all slots are live, new plans must retry later.
* State lives in process memory: it is not shared between worker processes
  and does not survive a restart. Re-confirming the *same draft* is blocked
  independently by the order status in the database.
* This is a server-side dedup window, not an idempotency-key protocol: the
  caller supplies no key.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from time import monotonic

DEFAULT_TTL_SECONDS = 30.0
DEFAULT_MAX_ENTRIES = 256


class GuardFull(Exception):
    """All slots are occupied by live confirmations."""


def make_confirm_fingerprint(store_id: str, items: Iterable[tuple[str, int]]) -> str:
    """Return ``store:productxqty,...`` for the items with a positive quantity."""

    parts = sorted(
        f"{product_id}x{int(quantity)}" for product_id, quantity in items if quantity > 0
    )
    return f"{store_id}:{','.join(parts)}"


@dataclass(frozen=True)
class GuardHit:
    """A fingerprint found inside the window."""

    fingerprint: str
    remaining_seconds: float
    # Order id of the confirmation that owns the window; None while it is in flight.
    reference: str | None


@dataclass
class _Entry:
    recorded_at: float
    reference: str | None = None


class DuplicateConfirmGuard:
    """Remember recently confirmed fingerprints for a short window."""

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._entries: dict[str, _Entry] = {}

    def lookup(self, fingerprint: str) -> GuardHit | None:
        """Return the live entry for ``fingerprint``, or None if there is none."""

        now = self._clock()
        self._evict(now)
        entry = self._entries.get(fingerprint)
        if entry is None:
            return None
        remaining = max(self.ttl_seconds - (now - entry.recorded_at), 0.0)
        return GuardHit(fingerprint, round(remaining, 3), entry.reference)

    def reserve(self, fingerprint: str) -> bool:
        """Claim ``fingerprint`` now. False if it is already inside the window."""

        now = self._clock()
        self._evict(now)
        if fingerprint in self._entries:
            return False
        if len(self._entries) >= self.max_entries:
            raise GuardFull
        self._entries[fingerprint] = _Entry(recorded_at=now)
        return True

    def commit(self, fingerprint: str, reference: str) -> None:
        """Attach the saved order id to a reserved fingerprint."""

        entry = self._entries.get(fingerprint)
        if entry is not None:
            entry.reference = reference

    def release(self, fingerprint: str) -> None:
        """Forget ``fingerprint`` (the write failed, so a retry must pass)."""

        self._entries.pop(fingerprint, None)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)

    def _evict(self, now: float) -> None:
        """Expire completed entries while keeping all in-flight reservations."""

        expired = [
            key
            for key, entry in self._entries.items()
            if entry.reference is not None and now - entry.recorded_at >= self.ttl_seconds
        ]
        for key in expired:
            del self._entries[key]
