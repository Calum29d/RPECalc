"""The right date and time, on a Pi that may not know it.

A Pi has no battery-backed clock. It gets the time from the internet when it
starts, so at the gym, on its own Wi-Fi, it carries on from roughly when it was
last switched off. The phone does know the time, so the dashboard sends it over
and sets are dated by that.

This doesn't change the Pi's own clock, which would need root. It notes what the
phone said and counts on from there with the monotonic clock, which never jumps,
so it stays right even if the Pi's clock is corrected later.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

# Anything outside this is a broken clock, not a phone's real time.
EARLIEST = datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
LATEST = datetime(2100, 1, 1, tzinfo=timezone.utc).timestamp()
MAX_UTC_OFFSET_MIN = 14 * 60
# Being this far out is worth redrawing a page for.
NOTICEABLE = timedelta(seconds=60)


class Clock:
    """Local time from the phone once it has been set, from the Pi until then."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._set_to: datetime | None = None
        self._set_at = 0.0   # time.monotonic() when it was set

    def now(self) -> datetime:
        """The current local time (timezone-aware)."""
        with self._lock:
            if self._set_to is None:
                return datetime.now().astimezone()
            return self._set_to + timedelta(seconds=time.monotonic() - self._set_at)

    def set_from_phone(self, epoch_ms: float, utc_offset_min: float) -> bool:
        """Take the phone's time. Returns whether that noticeably changed the time.

        epoch_ms is JavaScript's Date.now(); utc_offset_min is how far the
        phone's time zone is ahead of UTC. Raises ValueError if they make no sense.
        """
        try:
            seconds = float(epoch_ms) / 1000
            offset = float(utc_offset_min)
        except (TypeError, ValueError):
            raise ValueError("not a time") from None
        # Written so that NaN fails too.
        if not (EARLIEST <= seconds <= LATEST and abs(offset) <= MAX_UTC_OFFSET_MIN):
            raise ValueError("not a believable time")

        phone = datetime.fromtimestamp(seconds, timezone(timedelta(minutes=offset)))
        before = self.now()
        with self._lock:
            self._set_to = phone
            self._set_at = time.monotonic()
        # Compare what a clock on the wall would show, so a new time zone counts.
        return abs(phone.replace(tzinfo=None) - before.replace(tzinfo=None)) > NOTICEABLE
