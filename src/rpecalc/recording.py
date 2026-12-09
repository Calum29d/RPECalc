"""The standard data format for IMU recordings.

Every data source in RPECalc (the simulator now, the MPU6050 later) produces
the same thing: a sequence of timestamped six-axis readings plus metadata.
Downstream code (filters, velocity estimation, rep detection, features) only
ever sees this format, so sources can be swapped without changing it.

Conventions (SI units throughout, so physics formulas need no conversions):

    t           seconds since the start of the recording (monotonic clock)
    ax, ay, az  acceleration in m/s^2, in the sensor's own axes, gravity included
    gx, gy, gz  angular velocity in rad/s, in the sensor's own axes

"Gravity included" matters: a stationary sensor reads about 9.81 m/s^2 on
whichever axis points up. Removing gravity is a processing step, not part
of the raw format.

On disk, a recording is a CSV file. Metadata goes in ``# key: value`` comment
lines at the top, so the file stays readable in a text editor or spreadsheet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

import numpy as np

FORMAT_VERSION = 1

COLUMNS: tuple[str, ...] = ("t", "ax", "ay", "az", "gx", "gy", "gz")

# Where the data came from. Simulated data must never be mistaken for real
# measurements, so the source is required and checked against this list.
VALID_SOURCES: frozenset[str] = frozenset({"simulated", "mpu6050"})


class ImuSample(NamedTuple):
    """One reading from the IMU, in the units described in the module docstring."""

    t: float
    ax: float
    ay: float
    az: float
    gx: float
    gy: float
    gz: float


@dataclass
class Recording:
    """A full IMU recording: an (N, 7) array of samples plus metadata.

    Columns follow ``COLUMNS``. Use ``Recording.from_samples`` to build one
    from individual readings, or ``load_recording`` to read one from disk.
    """

    data: np.ndarray
    source: str
    nominal_rate_hz: float
    created_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    notes: str = ""

    def __post_init__(self) -> None:
        self.data = np.asarray(self.data, dtype=np.float64)
        if self.data.ndim != 2 or self.data.shape[1] != len(COLUMNS):
            raise ValueError(
                f"data must have shape (N, {len(COLUMNS)}), got {self.data.shape}"
            )
        if self.source not in VALID_SOURCES:
            raise ValueError(
                f"source must be one of {sorted(VALID_SOURCES)}, got {self.source!r}"
            )
        if self.nominal_rate_hz <= 0:
            raise ValueError("nominal_rate_hz must be positive")
        if not np.all(np.isfinite(self.data)):
            raise ValueError("data contains NaN or infinite values")
        if np.any(np.diff(self.t) <= 0):
            raise ValueError("timestamps must be strictly increasing")
        if "\n" in self.notes:
            raise ValueError("notes must be a single line")

    @classmethod
    def from_samples(
        cls, samples: list[ImuSample], source: str, nominal_rate_hz: float, notes: str = ""
    ) -> Recording:
        """Build a recording from a list of individual readings."""
        data = np.array(samples, dtype=np.float64).reshape(-1, len(COLUMNS))
        return cls(data=data, source=source, nominal_rate_hz=nominal_rate_hz, notes=notes)

    def __len__(self) -> int:
        return self.data.shape[0]

    # Named views onto the columns, e.g. ``rec.t`` or ``rec.accel``.
    @property
    def t(self) -> np.ndarray:
        return self.data[:, 0]

    @property
    def accel(self) -> np.ndarray:
        """(N, 3) acceleration in m/s^2."""
        return self.data[:, 1:4]

    @property
    def gyro(self) -> np.ndarray:
        """(N, 3) angular velocity in rad/s."""
        return self.data[:, 4:7]

    @property
    def is_simulated(self) -> bool:
        return self.source == "simulated"

    @property
    def duration_s(self) -> float:
        return float(self.t[-1] - self.t[0]) if len(self) > 1 else 0.0


def save_recording(recording: Recording, path: str | Path) -> None:
    """Write a recording to a CSV file with a metadata header."""
    header = "\n".join(
        [
            f"format_version: {FORMAT_VERSION}",
            f"source: {recording.source}",
            f"nominal_rate_hz: {recording.nominal_rate_hz}",
            f"created_utc: {recording.created_utc}",
            f"notes: {recording.notes}",
            ",".join(COLUMNS),
        ]
    )
    # %.9g keeps 9 significant figures: plenty for sensor data, compact on disk.
    np.savetxt(path, recording.data, delimiter=",", fmt="%.9g", header=header, comments="# ")


def load_recording(path: str | Path) -> Recording:
    """Read a recording written by ``save_recording``."""
    metadata: dict[str, str] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.startswith("#"):
                break
            key, sep, value = line[1:].strip().partition(": ")
            if sep:
                metadata[key] = value

    version = int(metadata.get("format_version", -1))
    if version != FORMAT_VERSION:
        raise ValueError(f"unsupported format_version {version} in {path}")

    data = np.loadtxt(path, delimiter=",", comments="#", ndmin=2)
    return Recording(
        data=data,
        source=metadata["source"],
        nominal_rate_hz=float(metadata["nominal_rate_hz"]),
        created_utc=metadata["created_utc"],
        notes=metadata.get("notes", ""),
    )
