"""Record one set: sample the IMU in the background, then save a Recording.

The dashboard calls ``start`` when you tap Record and ``stop`` when you tap
Stop. In between, a background thread reads the sensor at a steady rate, so
tracking carries on even while the phone is busy filming in another app.

The tracker doesn't talk to hardware itself. It's given a ``read_sample``
function that returns one reading in SI units (see ``recording.py``). On the
Pi that reads the MPU6050; in tests it returns made-up data.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from rpecalc.recording import ImuSample, Recording, save_recording

# Returns (ax, ay, az, gx, gy, gz) in m/s^2 and rad/s. May raise OSError.
ReadSample = Callable[[], tuple[float, float, float, float, float, float]]

DEFAULT_RATE_HZ = 100.0
# Safety net: if Stop is never pressed (phone died, page closed), the set is
# saved and tracking ends on its own after this long.
DEFAULT_MAX_DURATION_S = 300.0
# Stop if the sensor fails this many reads in a row (about 0.5 s at 100 Hz):
# a loose wire, not a one-off glitch.
MAX_CONSECUTIVE_ERRORS = 50
# If the loop falls more than this many samples behind (the Pi was busy),
# skip the missed ones instead of reading them all in a rush.
MAX_CATCH_UP_PERIODS = 5


class TrackerBusy(Exception):
    """Raised when starting while a set is already being tracked."""


class TrackerIdle(Exception):
    """Raised when stopping while nothing is being tracked."""


@dataclass
class SetResult:
    """What happened to a finished set."""

    lift: str
    weight_kg: float | None
    reps: int | None
    path: Path | None        # None if nothing was saved
    samples: int
    duration_s: float
    stopped_by: str          # "user", "time limit" or "sensor error"
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "lift": self.lift,
            "weight_kg": self.weight_kg,
            "reps": self.reps,
            "file": self.path.name if self.path else None,
            "samples": self.samples,
            "duration_s": round(self.duration_s, 2),
            "stopped_by": self.stopped_by,
            "error": self.error,
        }


class Tracker:
    """Tracks one set at a time. Safe to call from several web requests at once."""

    def __init__(
        self,
        read_sample: ReadSample,
        save_dir: str | Path,
        source: str,
        rate_hz: float = DEFAULT_RATE_HZ,
        max_duration_s: float = DEFAULT_MAX_DURATION_S,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self.read_sample = read_sample
        self.save_dir = Path(save_dir)
        self.source = source
        self.rate_hz = rate_hz
        self.max_duration_s = max_duration_s
        self.now = now   # local time with its time zone; see clock.py

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._lift: str | None = None
        self._weight_kg: float | None = None
        self._reps: int | None = None
        self._started_at: float | None = None
        self._samples: list[ImuSample] = []
        self._stopped_by = "user"
        self._error: str | None = None
        self.last_result: SetResult | None = None

    # --- Public API --------------------------------------------------------

    @property
    def is_tracking(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, lift: str, weight_kg: float | None = None, reps: int | None = None) -> None:
        """Begin tracking a set. Returns straight away; sampling runs in the background.

        weight_kg and reps are what the lifter entered; they're saved with the set.
        """
        with self._lock:
            if self.is_tracking:
                raise TrackerBusy(f"already tracking a {self._lift} set")
            self._lift = lift
            self._weight_kg = weight_kg
            self._reps = reps
            self._samples = []
            self._stopped_by = "user"
            self._error = None
            self._stop_event.clear()
            self._started_wall = self.now()       # for the file name
            self._started_at = time.perf_counter()  # for timestamps: precise, never jumps
            self._thread = threading.Thread(target=self._run, name="tracker", daemon=True)
            self._thread.start()

    def stop(self) -> SetResult:
        """Stop tracking, save the set, and say what was saved."""
        with self._lock:
            if not self.is_tracking:
                raise TrackerIdle("not tracking a set")
            self._stop_event.set()
            thread = self._thread
        thread.join()
        return self.last_result

    def status(self) -> dict:
        """A snapshot for the dashboard."""
        if self.is_tracking:
            return {
                "tracking": True,
                "lift": self._lift,
                "weight_kg": self._weight_kg,
                "reps": self._reps,
                "elapsed_s": round(time.perf_counter() - self._started_at, 1),
                "samples": len(self._samples),
            }
        return {
            "tracking": False,
            "last_set": self.last_result.to_dict() if self.last_result else None,
        }

    # --- Background thread -----------------------------------------------

    def _run(self) -> None:
        period = 1.0 / self.rate_hz
        start = self._started_at
        next_tick = start
        consecutive_errors = 0

        while not self._stop_event.is_set():
            now = time.perf_counter()
            if now - start >= self.max_duration_s:
                self._stopped_by = "time limit"
                break

            try:
                reading = self.read_sample()
            except OSError as err:
                consecutive_errors += 1
                if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                    self._stopped_by = "sensor error"
                    self._error = f"Lost contact with the sensor: {err}"
                    break
            else:
                consecutive_errors = 0
                t = time.perf_counter() - start
                # Timestamps must strictly increase; skip a reading if the
                # clock somehow hasn't moved since the last one.
                if not self._samples or t > self._samples[-1].t:
                    self._samples.append(ImuSample(t, *reading))

            # Schedule against a fixed timeline rather than sleeping a fixed
            # amount, so small delays don't add up into a slower rate.
            # Slightly late wake-ups (common: Windows sleeps in ~15 ms steps)
            # are made up on the next tick, keeping the average rate right.
            # Only after a real stall do we give up on the missed ticks, rather
            # than reading in a burst.
            next_tick += period
            delay = next_tick - time.perf_counter()
            if delay > 0:
                self._stop_event.wait(delay)
            elif -delay > MAX_CATCH_UP_PERIODS * period:
                next_tick = time.perf_counter()

        self.last_result = self._save()

    def _save(self) -> SetResult:
        samples = self._samples
        duration = samples[-1].t - samples[0].t if len(samples) > 1 else 0.0

        if len(samples) < 2:
            return SetResult(
                lift=self._lift, weight_kg=self._weight_kg, reps=self._reps,
                path=None, samples=len(samples), duration_s=duration,
                stopped_by=self._stopped_by,
                error=self._error or "Not enough sensor data to save.",
            )

        recording = Recording.from_samples(
            samples, source=self.source, nominal_rate_hz=self.rate_hz,
            lift=self._lift, weight_kg=self._weight_kg, reps=self._reps,
        )
        recording.created_utc = self.now().astimezone(timezone.utc).isoformat(timespec="seconds")
        folder = self.save_dir / self._lift
        folder.mkdir(parents=True, exist_ok=True)
        # Named after the local time the set started, so it's easy to match to
        # a video by eye. Never overwrite: add -2, -3... if the name is taken.
        stem = self._started_wall.strftime("%Y-%m-%d_%H-%M-%S")
        path = folder / f"{stem}.csv"
        n = 2
        while path.exists():
            path = folder / f"{stem}-{n}.csv"
            n += 1
        save_recording(recording, path)

        return SetResult(
            lift=self._lift, weight_kg=self._weight_kg, reps=self._reps,
            path=path, samples=len(samples), duration_s=duration,
            stopped_by=self._stopped_by, error=self._error,
        )
