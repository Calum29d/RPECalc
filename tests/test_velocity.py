"""Bar velocity from IMU recordings.

No real barbell recordings exist yet, so these tests build *synthetic* sets
from a bar path whose speed is known, convert them into what the MPU6050 would
read (gravity, tilt, gyro bias, scale error, noise), and check that the
algorithm recovers the speeds we put in.
"""

import json

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from rpecalc.recording import Recording
from rpecalc.velocity import analyse_velocity

FS = 100.0
G = 9.80665


def min_jerk(duration: float, distance: float, fs: float = FS) -> np.ndarray:
    """Heights for a smooth move of `distance` metres over `duration` s (starts and ends at rest)."""
    s = np.linspace(0, 1, max(2, round(duration * fs)), endpoint=False)
    return distance * (10 * s**3 - 15 * s**4 + 6 * s**5)


def bar_height(reps: int, depth=0.5, down_s=1.5, up_s=1.0, bottom_pause_s=0.3,
               top_pause_s=0.8, lead_s=1.5, tail_s=1.5, first_move="down") -> np.ndarray:
    """Bar height over time. Each rep goes down then up (squat/bench), or up then down (deadlift)."""
    pieces = [np.zeros(round(lead_s * FS))]
    level = 0.0
    sign = -1 if first_move == "down" else 1
    up_times = list(up_s) if np.ndim(up_s) else [up_s] * reps   # seconds for each rep's lift
    for rep_up_s in up_times:
        for direction, duration in ((sign, down_s if sign < 0 else rep_up_s), (-sign, rep_up_s if sign < 0 else down_s)):
            pieces.append(level + min_jerk(duration, direction * depth))
            level += direction * depth
            pause = bottom_pause_s if level < 1e-9 + (0 if sign < 0 else depth) - 1e-9 else top_pause_s
            pieces.append(np.full(round(pause * FS), level))
    pieces.append(np.full(round(tail_s * FS), level))
    return np.concatenate(pieces)


def to_recording(z: np.ndarray, *, tilt_deg=20.0, sway_deg=4.0, gyro_bias=(0.02, -0.015, 0.01),
                 scale=1.02, accel_noise=0.04, gyro_noise=0.004, seed=1, reps=None) -> Recording:
    """What the sensor would read for a bar moving up and down along `z`, as a Recording."""
    rng = np.random.default_rng(seed)
    n = len(z)
    t = np.arange(n) / FS
    a_world = np.gradient(np.gradient(z, t), t)

    # The sensor is tilted, and rocks slightly while the bar moves.
    moving = np.abs(np.gradient(z, t)) > 1e-3
    envelope = np.convolve(moving.astype(float), np.ones(50) / 50, mode="same")
    angle = np.deg2rad(tilt_deg) + np.deg2rad(sway_deg) * envelope * np.sin(2 * np.pi * 0.7 * t)
    rotvecs = np.column_stack([angle, 0.3 * angle, np.zeros(n)])
    rot = Rotation.from_rotvec(rotvecs)

    specific_force = np.column_stack([np.zeros(n), np.zeros(n), a_world + G])   # world frame
    accel = rot.inv().apply(specific_force) * scale

    # Angular velocity in the sensor's own axes.
    steps = (rot[:-1].inv() * rot[1:]).as_rotvec() * FS
    gyro = np.vstack([steps, steps[-1:]]) + np.array(gyro_bias)

    accel = accel + rng.normal(0, accel_noise, accel.shape)
    gyro = gyro + rng.normal(0, gyro_noise, gyro.shape)
    return Recording(
        data=np.column_stack([t, accel, gyro]), source="simulated",
        nominal_rate_hz=FS, reps=reps,
    )


def true_mean_up_speed(depth=0.5, up_s=1.0) -> float:
    return depth / up_s


def test_squat_style_set_recovers_each_reps_speed():
    rec = to_recording(bar_height(5), reps=5)

    result = analyse_velocity(rec)

    assert len(result.reps) == 5
    for rep in result.reps:
        assert rep.mean_m_s == pytest.approx(0.5, abs=0.05)
        assert rep.rise_m == pytest.approx(0.5, abs=0.05)
    assert result.warnings == []


def test_slower_reps_read_slower():
    fast = analyse_velocity(to_recording(bar_height(1, up_s=0.8), reps=1)).reps[0]
    slow = analyse_velocity(to_recording(bar_height(1, up_s=1.6), reps=1)).reps[0]

    assert fast.mean_m_s == pytest.approx(0.5 / 0.8, abs=0.06)
    assert slow.mean_m_s == pytest.approx(0.5 / 1.6, abs=0.06)
    assert fast.mean_m_s > slow.mean_m_s


def test_speed_loss_across_a_set():
    # Five reps, each taking 0.1 s longer to lift than the last (1.0 s -> 1.4 s).
    up_times = [1.0, 1.1, 1.2, 1.3, 1.4]
    result = analyse_velocity(to_recording(bar_height(5, up_s=up_times), reps=5))

    speeds = [rep.mean_m_s for rep in result.reps]
    assert speeds == sorted(speeds, reverse=True)
    # True loss: 1 - (0.5/1.4)/(0.5/1.0) = 28.6%
    assert result.velocity_loss_pct == pytest.approx(29, abs=6)


def test_touch_and_go_reps_are_still_separated():
    z = bar_height(4, bottom_pause_s=0.0, top_pause_s=0.0)
    result = analyse_velocity(to_recording(z, reps=4))

    assert len(result.reps) == 4
    for rep in result.reps:
        assert rep.mean_m_s == pytest.approx(0.5, abs=0.07)


def test_deadlift_order_up_first():
    z = bar_height(3, first_move="up", up_s=1.2, down_s=1.0)
    result = analyse_velocity(to_recording(z, reps=3))

    assert len(result.reps) == 3
    for rep in result.reps:
        assert rep.mean_m_s == pytest.approx(0.5 / 1.2, abs=0.06)


def test_small_wobbles_are_not_counted_as_reps():
    # A 5 cm bump (unracking) before three real reps. Asking for 5 reps shouldn't turn it into one.
    z = bar_height(3)
    bump = np.concatenate([min_jerk(0.6, 0.05), 0.05 + min_jerk(0.6, -0.05), np.zeros(150)])
    z = np.concatenate([z[:100], bump, z[100:]])
    result = analyse_velocity(to_recording(z, reps=5))

    assert len(result.reps) == 3
    assert any("Found 3 reps, but you entered 5" in w for w in result.warnings)


def test_never_invents_reps():
    result = analyse_velocity(to_recording(bar_height(2), reps=6))
    assert len(result.reps) == 2


def test_extra_movement_is_dropped_by_keeping_the_biggest_reps():
    # The lifter entered 3, but the bar also rises 20 cm at the end (a re-rack shuffle).
    z = bar_height(3, tail_s=0.8)
    z = np.concatenate([z, z[-1] + min_jerk(1.0, 0.2), np.full(150, z[-1] + 0.2)])
    result = analyse_velocity(to_recording(z, reps=3))

    assert len(result.reps) == 3
    assert all(rep.rise_m > 0.4 for rep in result.reps)


def test_more_reps_done_than_entered_are_all_kept_and_flagged():
    # Entered 2, did 3, and the first was a bit shorter (as by hand): it mustn't vanish.
    z = np.concatenate([bar_height(1, depth=0.42, tail_s=0.0), bar_height(2, lead_s=0.0)])
    result = analyse_velocity(to_recording(z, reps=2))

    assert len(result.reps) == 3
    assert any("Found 3 reps, but you entered 2" in w for w in result.warnings)


def test_an_unrack_is_still_dropped_when_the_count_is_right():
    # A 20 cm lift off the rack, then 3 full reps, with 3 entered: the unrack isn't a rep.
    unrack = np.concatenate([np.zeros(150), min_jerk(0.8, 0.2), np.full(120, 0.2)])
    z = np.concatenate([unrack, 0.2 + bar_height(3, lead_s=0.0)])
    result = analyse_velocity(to_recording(z, reps=3))

    assert len(result.reps) == 3
    assert all(rep.rise_m > 0.4 for rep in result.reps)
    assert result.warnings == []


def test_no_still_start_falls_back_with_a_warning():
    # Recording starts mid-movement and the bar is never still beforehand.
    z = bar_height(3, lead_s=0.0)
    result = analyse_velocity(to_recording(z[40:], reps=3))
    assert result.warnings


def test_fully_still_set_finds_no_reps():
    z = np.zeros(400)
    result = analyse_velocity(to_recording(z, reps=5))
    assert result.reps == []
    assert any("No reps found" in w for w in result.warnings)


@pytest.mark.parametrize("gyro_bias", [(-0.090, 0.041, 0.004), (-0.2, 0.1, 0.05)])
def test_a_large_gyro_offset_does_not_hide_still_moments(gyro_bias):
    # The first offset is what the real sensor read at rest on 2026-12-27: right at the
    # limit for "still". The second is worse, but within what the datasheet allows.
    usual = analyse_velocity(to_recording(bar_height(5), reps=5))
    drifted = analyse_velocity(to_recording(bar_height(5), reps=5, gyro_bias=gyro_bias))

    assert drifted.still_periods == usual.still_periods
    assert [rep.mean_m_s for rep in drifted.reps] == pytest.approx(
        [rep.mean_m_s for rep in usual.reps], abs=0.01)
    assert drifted.warnings == []


def test_a_resting_sensor_with_a_large_gyro_offset_is_one_still_period():
    result = analyse_velocity(to_recording(np.zeros(2000), gyro_bias=(-0.090, 0.041, 0.004), reps=3))

    assert len(result.still_periods) == 1
    assert result.reps == []


def test_turning_steadily_is_not_still():
    # A slow, even turn between two rests: steady readings, but not still.
    rec = to_recording(np.zeros(1000), reps=1)
    rec.data[400:600, 4] += 0.3

    result = analyse_velocity(rec)

    (_, first_end), (second_start, _) = result.still_periods
    assert first_end == pytest.approx(4, abs=0.2)
    assert second_start == pytest.approx(6, abs=0.2)


def test_a_too_short_set_is_reported_not_crashed():
    z = np.zeros(50)
    result = analyse_velocity(to_recording(z, reps=1))
    assert result.reps == []
    assert any("too short" in w for w in result.warnings)


def test_shaking_sensor_is_flagged_as_implausible():
    # An unmounted sensor shaken hard: huge accelerations, nothing like a lift.
    rng = np.random.default_rng(3)
    n = 800
    t = np.arange(n) / FS
    shake = np.where((t > 1.5) & (t < 6.5), 1, 0)
    accel = np.column_stack([
        rng.normal(0, 1, n) * 15 * shake, rng.normal(0, 1, n) * 15 * shake,
        G + rng.normal(0, 1, n) * 25 * shake,
    ])
    gyro = np.zeros((n, 3))
    rec = Recording(np.column_stack([t, accel, gyro]), "simulated", FS, reps=3)

    result = analyse_velocity(rec)

    # Whatever it finds, it must never present wild numbers silently.
    assert all(rep.mean_m_s < 2.5 for rep in result.reps) or any("too high" in w for w in result.warnings)


def test_result_is_json_ready():
    result = analyse_velocity(to_recording(bar_height(3), reps=3))
    data = json.loads(json.dumps(result.to_dict()))

    assert len(data["reps"]) == 3
    assert data["reps_entered"] == 3
    assert len(data["trace"]["t"]) == len(data["trace"]["v"]) > 0
    assert set(data["reps"][0]) == {"start_s", "end_s", "mean_m_s", "peak_m_s", "rise_m"}
