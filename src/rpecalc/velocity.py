"""Bar velocity for each rep of a set, from a raw IMU recording.

The MPU6050 measures *specific force*: whatever the bar is doing, it also
reads about 9.8 m/s^2 "up" because of gravity. To get the bar's real
acceleration we have to take gravity out, then integrate twice. The steps:

1. Smooth. A zero-phase low-pass filter (10 Hz) removes sensor noise without
   shifting anything in time.
2. Find the still moments. When the bar is still (racked, resting on the floor,
   locked out) the accelerometer reads only gravity and the gyro reads only its
   own bias. These moments are how we calibrate, and we know the speed is 0.
3. Remove gravity. In a still moment the average accelerometer reading *is*
   gravity: its direction is "up" in the sensor's own axes and its size is g as
   this particular sensor measures it. Between two still moments the sensor
   may tilt, so we rotate "up" forward using the gyro (minus its bias) and
   take vertical acceleration = reading . up - g.
4. Integrate. Acceleration -> velocity -> height, starting from speed 0. The bar
   is also still at the end of the movement, so any speed left over there is
   drift, and is removed with a straight-line correction.
5. Split into reps. Each upward stretch of the velocity is a candidate rep.
   Tiny ones (unracking, wobbles) are dropped, and because the lifter entered
   how many reps they did, only that many of the biggest are kept.
6. Per rep, bar speed = mean concentric velocity: height gained / time taken.

Nothing here is machine learning, and nothing is tuned to real lifts yet: the
thresholds are sensible starting values, to be checked against real
recordings once the sensor is mounted on a bar.

Check a saved set from the command line (from the project folder):

    PYTHONPATH=src python -m rpecalc.velocity data/sets/squat/2026-12-12_16-48-33.csv
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field

import numpy as np
from scipy.integrate import cumulative_trapezoid
from scipy.ndimage import uniform_filter1d
from scipy.signal import butter, filtfilt

from rpecalc.recording import Recording, load_recording

# --- Tunable values ---------------------------------------------------------------

CUTOFF_HZ = 10.0           # low-pass filter: real lifts have no content above this
STILL_WINDOW_S = 0.2       # how long the sensor must be quiet to count as still
MIN_STILL_S = 0.2
STILL_ACCEL_STD = 0.15     # m/s^2: accel jitter allowed while "still"
STILL_GYRO = 0.10          # rad/s: rotation allowed while "still", after removing gyro bias
STEADY_GYRO_STD = 0.02     # rad/s: gyro jitter allowed when working out its bias
MAX_GYRO_BIAS = 0.35       # rad/s: the datasheet's limit; a bigger reading is real rotation
RELAX_STEPS = (1.0, 2.0, 4.0)   # loosen the two thresholds above if too few stills are found
MIN_RISE_M = 0.10          # an upward stretch shorter than this isn't a rep
# More reps found than entered? An extra at least this fraction of a typical
# rep's height is a real rep (the count was wrong), not an unrack or re-rack.
REAL_REP_FRACTION = 0.7
MERGE_GAP_S = 0.15         # upward stretches this close, with no real dip, are one rep
TRIM_FRACTION = 0.01       # a rep starts/ends when speed passes 1% of its peak...
MAX_EDGE_EXTENSION_S = 0.25
MIN_MOVING_M_S = 0.03      # ...and at least 3 cm/s, above the leftover drift between reps
IMPLAUSIBLE_SPEED_M_S = 2.5
IMPLAUSIBLE_RISE_M = 1.5
TRACE_RATE_HZ = 20         # the graph needs far fewer points than the sensor makes

MIN_SET_S = 1.0


# --- Result types -------------------------------------------------------------------

@dataclass
class Rep:
    start_s: float     # when the lift (upward) phase began, seconds into the set
    end_s: float
    mean_m_s: float    # mean concentric velocity: rise / duration
    peak_m_s: float
    rise_m: float

    def to_dict(self) -> dict:
        return {
            "start_s": round(self.start_s, 2),
            "end_s": round(self.end_s, 2),
            "mean_m_s": round(self.mean_m_s, 3),
            "peak_m_s": round(self.peak_m_s, 3),
            "rise_m": round(self.rise_m, 3),
        }


@dataclass
class VelocityResult:
    reps: list[Rep] = field(default_factory=list)
    reps_entered: int | None = None
    trace_t: list[float] = field(default_factory=list)
    trace_v: list[float] = field(default_factory=list)
    still_periods: list[tuple[float, float]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def velocity_loss_pct(self) -> int | None:
        """How much slower the last rep was than the first, in percent."""
        if len(self.reps) < 2 or self.reps[0].mean_m_s <= 0:
            return None
        return round(100 * (1 - self.reps[-1].mean_m_s / self.reps[0].mean_m_s))

    def to_dict(self) -> dict:
        return {
            "reps": [rep.to_dict() for rep in self.reps],
            "reps_entered": self.reps_entered,
            "velocity_loss_pct": self.velocity_loss_pct,
            "trace": {"t": self.trace_t, "v": self.trace_v},
            "warnings": self.warnings,
        }


# --- Helpers --------------------------------------------------------------------------

def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """(start, end) index pairs of each stretch of True in mask; end is exclusive."""
    padded = np.concatenate(([False], mask, [False])).astype(np.int8)
    edges = np.flatnonzero(np.diff(padded))
    return list(zip(edges[::2], edges[1::2]))


def _gyro_bias(accel_std: np.ndarray, gyr_mean: np.ndarray, gyr_std: np.ndarray) -> np.ndarray:
    """What the gyro reads when it isn't turning, estimated before the still moments are known.

    A resting gyro doesn't read zero, and the offset drifts from day to day. But
    at rest its readings are *steady*, whatever the offset, so take the typical
    reading over the steady moments. Zero if there are none.
    """
    steady = (
        (accel_std < STILL_ACCEL_STD)
        & (gyr_std < STEADY_GYRO_STD)
        & (np.linalg.norm(gyr_mean, axis=1) < MAX_GYRO_BIAS)
    )
    return np.median(gyr_mean[steady], axis=0) if steady.any() else np.zeros(3)


def _rolling_mean_std(x: np.ndarray, window: int) -> tuple[np.ndarray, np.ndarray]:
    """Moving average of each axis, and the jitter around it with the axes combined."""
    mean = uniform_filter1d(x, window, axis=0, mode="nearest")
    mean_sq = uniform_filter1d(x**2, window, axis=0, mode="nearest")
    return mean, np.sqrt(np.clip(mean_sq - mean**2, 0, None).sum(axis=1))


def _find_still(acc: np.ndarray, gyr: np.ndarray, fs: float) -> list[tuple[int, int]]:
    """Index ranges where the sensor is still, loosening the thresholds if too few are found."""
    window = max(3, int(STILL_WINDOW_S * fs))
    _, accel_std = _rolling_mean_std(acc, window)
    gyr_mean, gyr_std = _rolling_mean_std(gyr, window)
    rotation = np.linalg.norm(gyr_mean - _gyro_bias(accel_std, gyr_mean, gyr_std), axis=1)
    min_len = int(MIN_STILL_S * fs)

    found: list[tuple[int, int]] = []
    for factor in RELAX_STEPS:
        mask = (accel_std < STILL_ACCEL_STD * factor) & (rotation < STILL_GYRO * factor)
        found = [(a, b) for a, b in _runs(mask) if b - a >= min_len]
        if len(found) >= 2:
            break
    return found


def _vertical_acceleration(
    acc: np.ndarray, gyr: np.ndarray, dt: float,
    up: np.ndarray, g: float, bias_start: np.ndarray, bias_end: np.ndarray,
) -> np.ndarray:
    """Acceleration along the true vertical, gravity removed, for one movement.

    ``up`` is the unit vector pointing up in the sensor's axes at the first
    sample. It is rotated sample by sample with the gyro, so the answer stays
    right if the sensor tilts during the lift.
    """
    n = len(acc)
    out = np.empty(n)
    ux, uy, uz = (float(c) for c in up)
    a_list = acc.tolist()
    w_list = gyr.tolist()
    b0 = bias_start.tolist()
    b1 = bias_end.tolist()
    last = max(n - 1, 1)

    for i in range(n):
        ax, ay, az = a_list[i]
        out[i] = ax * ux + ay * uy + az * uz - g

        # Gyro bias drifts a little, so blend from the start still's bias to the end's.
        f = i / last
        wx = w_list[i][0] - (b0[0] + f * (b1[0] - b0[0]))
        wy = w_list[i][1] - (b0[1] + f * (b1[1] - b0[1]))
        wz = w_list[i][2] - (b0[2] + f * (b1[2] - b0[2]))
        rate = math.sqrt(wx * wx + wy * wy + wz * wz)
        theta = rate * dt
        if theta < 1e-12:
            continue
        # The sensor turns by +w, so a world-fixed direction turns by -w in sensor axes.
        kx, ky, kz = -wx / rate, -wy / rate, -wz / rate
        c, s = math.cos(theta), math.sin(theta)
        dot = kx * ux + ky * uy + kz * uz
        cx, cy, cz = ky * uz - kz * uy, kz * ux - kx * uz, kx * uy - ky * ux
        ux, uy, uz = (
            ux * c + cx * s + kx * dot * (1 - c),
            uy * c + cy * s + ky * dot * (1 - c),
            uz * c + cz * s + kz * dot * (1 - c),
        )
    return out


def _integrate_segment(
    acc: np.ndarray, gyr: np.ndarray, fs: float, up: np.ndarray, g: float,
    bias_start: np.ndarray, bias_end: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Velocity and height (both starting at 0) across one movement between two stills."""
    dt = 1.0 / fs
    a_vert = _vertical_acceleration(acc, gyr, dt, up, g, bias_start, bias_end)
    t = np.arange(len(a_vert)) * dt
    v = cumulative_trapezoid(a_vert, t, initial=0.0)
    # The bar is still again at the end, so leftover speed is drift: remove it as a ramp.
    if len(v) > 1 and t[-1] > 0:
        v = v - v[-1] * (t / t[-1])
    z = cumulative_trapezoid(v, t, initial=0.0)
    return v, z


def _upward_stretches(v: np.ndarray, z: np.ndarray, fs: float) -> list[tuple[int, int]]:
    """Index ranges (inclusive) where the bar is rising, trimmed to where it's really moving."""
    stretches = _runs(v > 0)
    merged: list[list[int]] = []
    for a, b in stretches:
        if merged and a - merged[-1][1] <= MERGE_GAP_S * fs and v[merged[-1][1]:a].min() > -0.03:
            merged[-1][1] = b
        else:
            merged.append([a, b])

    trimmed = []
    for a, b in merged:
        peak = v[a:b].max()
        moving = np.flatnonzero(v[a:b] > max(MIN_MOVING_M_S, TRIM_FRACTION * peak))
        if len(moving) < 2:
            continue
        trimmed.append((a + int(moving[0]), a + int(moving[-1])))
    return trimmed


def _edge_extension_s(v: np.ndarray, edge: int, outward: int, fs: float) -> float:
    """Time between where speed passes the moving threshold and where it would reach zero.

    The rep is cut where speed first exceeds a small threshold (drift would
    otherwise stretch it). The bar really started a little earlier, so follow
    the speed's slope back down to zero, but never by more than a quarter second.
    """
    inner = edge - outward * 2
    if not 0 <= inner < len(v):
        return 0.0
    slope = (v[inner] - v[edge]) * fs / 2     # speed gained per second, moving into the rep
    if slope <= 1e-6:
        return 0.0
    return min(MAX_EDGE_EXTENSION_S, float(v[edge]) / slope)


# --- The main entry point --------------------------------------------------------------

def analyse_velocity(recording: Recording, reps_entered: int | None = None) -> VelocityResult:
    """Bar speed for each rep of a recorded set.

    ``reps_entered`` defaults to the reps saved with the recording. It decides
    how many reps to look for; it never makes up reps that weren't found.
    """
    if reps_entered is None:
        reps_entered = recording.reps
    result = VelocityResult(reps_entered=reps_entered)

    if len(recording) < 2 or recording.duration_s < MIN_SET_S:
        result.warnings.append("The set is too short to measure.")
        return result

    # Put the readings on an even time grid, so filtering and integrating are exact.
    t = recording.t
    fs = 1.0 / float(np.median(np.diff(t)))
    n = int((t[-1] - t[0]) * fs) + 1
    t_even = t[0] + np.arange(n) / fs
    acc = np.column_stack([np.interp(t_even, t, recording.accel[:, j]) for j in range(3)])
    gyr = np.column_stack([np.interp(t_even, t, recording.gyro[:, j]) for j in range(3)])

    b, a = butter(4, min(CUTOFF_HZ, 0.4 * fs / 2), fs=fs)
    acc = filtfilt(b, a, acc, axis=0)
    gyr = filtfilt(b, a, gyr, axis=0)

    stills = _find_still(acc, gyr, fs)
    result.still_periods = [(round(float(s) / fs, 2), round(float(e) / fs, 2)) for s, e in stills]

    # Movements to integrate: from the end of one still to the start of the next.
    # Each is (first index, last index, still before it or None, still after it or None).
    movements: list[tuple[int, int, tuple[int, int], tuple[int, int] | None]] = []
    for before, after in zip(stills, stills[1:]):
        if after[0] - before[1] >= 5:
            movements.append((before[1], after[0], before, after))

    if not movements:
        if stills and stills[0][0] < n / 2 and n - stills[0][1] >= 5:
            movements.append((stills[0][1], n - 1, stills[0], None))
            result.warnings.append(
                "The bar wasn't still at the end of the set, so the last speeds are less certain."
            )
        elif stills and stills[0][1] - stills[0][0] >= n - 5:
            pass   # still the whole time: nothing moved, so "No reps found" below says it
        else:
            whole = (0, n)
            movements.append((0, n - 1, whole, None))
            result.warnings.append(
                "The bar wasn't still before the set started, so gravity was estimated from the "
                "whole set. Speeds are rough. Is the sensor fixed to the bar?"
            )

    v_full = np.zeros(n)
    z_full = np.zeros(n)
    z_offset = 0.0
    for first, last, before, after in movements:
        still_acc = acc[before[0]:before[1]]
        mean_acc = still_acc.mean(axis=0)
        g = float(np.linalg.norm(mean_acc))
        if g < 1e-6:
            continue
        bias_start = gyr[before[0]:before[1]].mean(axis=0)
        bias_end = gyr[after[0]:after[1]].mean(axis=0) if after else bias_start
        v, z = _integrate_segment(
            acc[first:last + 1], gyr[first:last + 1], fs, mean_acc / g, g, bias_start, bias_end,
        )
        v_full[first:last + 1] = v
        z_full[first:last + 1] = z + z_offset
        z_offset += z[-1]
        z_full[last + 1:] = z_offset

    # Rep candidates from every movement, in time order.
    candidates: list[Rep] = []
    for first, last, _, _ in movements:
        seg_v = v_full[first:last + 1]
        seg_z = z_full[first:last + 1]
        for a_i, b_i in _upward_stretches(seg_v, seg_z, fs):
            rise = float(seg_z[b_i] - seg_z[a_i])
            lead = _edge_extension_s(seg_v, a_i, -1, fs)
            trail = _edge_extension_s(seg_v, b_i, 1, fs)
            duration = (b_i - a_i) / fs + lead + trail
            if rise < MIN_RISE_M or duration <= 0:
                continue
            candidates.append(Rep(
                start_s=float((first + a_i) / fs - lead), end_s=float((first + b_i) / fs + trail),
                mean_m_s=rise / duration, peak_m_s=float(seg_v[a_i:b_i + 1].max()),
                rise_m=rise,
            ))

    if reps_entered is not None and len(candidates) > reps_entered:
        # Keep the biggest movements as the reps. Smaller extras are usually
        # the unrack or re-rack and are dropped, but one as big as a typical rep
        # means the lifter did more reps than they entered: keep it and say so,
        # rather than silently hiding a rep that clearly happened.
        by_rise = sorted(candidates, key=lambda r: r.rise_m, reverse=True)
        kept = by_rise[:reps_entered]
        typical = float(np.median([r.rise_m for r in kept]))
        kept += [r for r in by_rise[reps_entered:] if r.rise_m >= REAL_REP_FRACTION * typical]
        candidates = sorted(kept, key=lambda r: r.start_s)
    result.reps = candidates

    if not candidates:
        result.warnings.append("No reps found. Was the sensor moving with the bar?")
    elif reps_entered is not None and len(candidates) != reps_entered:
        result.warnings.append(f"Found {len(candidates)} reps, but you entered {reps_entered}.")
    if any(r.mean_m_s > IMPLAUSIBLE_SPEED_M_S or r.rise_m > IMPLAUSIBLE_RISE_M for r in candidates):
        result.warnings.append(
            "These speeds look too high to be real. The sensor probably moved on its own "
            "rather than with the bar."
        )

    step = max(1, round(fs / TRACE_RATE_HZ))
    result.trace_t = [round(float(x), 2) for x in (t_even - t_even[0])[::step]]
    result.trace_v = [round(float(x), 3) for x in v_full[::step]]
    return result


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m rpecalc.velocity <recording.csv>")
        return 2
    recording = load_recording(argv[1])
    result = analyse_velocity(recording)
    print(f"{argv[1]}: {len(recording)} samples, {recording.duration_s:.1f} s, "
          f"{result.reps_entered} reps entered")
    print("still periods (s):", result.still_periods or "none")
    for i, rep in enumerate(result.reps, 1):
        print(f"  rep {i}: {rep.mean_m_s:.2f} m/s mean, {rep.peak_m_s:.2f} m/s peak, "
              f"{rep.rise_m * 100:.0f} cm, {rep.start_s:.1f}-{rep.end_s:.1f} s")
    if result.velocity_loss_pct is not None:
        print(f"velocity loss: {result.velocity_loss_pct}%")
    for warning in result.warnings:
        print("warning:", warning)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
